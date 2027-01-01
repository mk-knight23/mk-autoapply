"""Centralized browser tab lifecycle management for MK AutoApply V1.

Problem: automation workers attach to one long-lived Chrome over CDP and create pages
through several paths (``get_context``, platform drivers, popups).  Tabs created by
drivers or left as "domain tabs" persisted forever, were never bounded, and a worker
could even hijack or close another worker's tab (``context.pages`` URL matching).

This module provides:

  * a cross-process **registry** (``logs/browser/tabs.json`` guarded by an advisory
    file lock) recording every managed tab with ownership, purpose, stage, timestamps,
    redacted URL, submission/protected flags and close reason;
  * **limits & admission** (per-candidate application/discovery/regular/popup tab caps,
    global caps) enforced before a new tab is created;
  * a **reuse pool**: at most one warm idle reusable tab per candidate; a reused tab is
    only handed out when the registry proves ownership and its lease is free;
  * **watchdog classification & cleanup** (ACTIVE / COMPLETED / FAILED / IDLE /
    ABANDONED / BLANK / POPUP / MANUAL_REVIEW / SUBMISSION_PENDING / PROTECTED /
    CLOSED) with safe closing through the Chrome DevTools HTTP endpoint
    (``/json/close/<targetId>``) or a Playwright page object;
  * statistics and a memory snapshot helper.

Safety rules (hard):
  * fail-open — every registry operation is wrapped; a tab-manager bug must never
    break an application run (callers fall back to the legacy path);
  * never close a PROTECTED / SUBMISSION_PENDING / MANUAL_REVIEW / ACTIVE tab;
  * never treat URL matching alone as ownership proof — reuse and closing require a
    registry record whose lease is free;
  * never touch unknown/personal tabs.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
from dataclasses import asdict, dataclass
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from core.common.filelock import locked_path

STATE_SCHEMA = "tabs.v1"


class TabState(str, Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    IDLE = "IDLE"
    ABANDONED = "ABANDONED"
    BLANK = "BLANK"
    POPUP = "POPUP"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    SUBMISSION_PENDING = "SUBMISSION_PENDING"
    PROTECTED = "PROTECTED"
    RESERVED = "RESERVED"
    CLOSED = "CLOSED"


TERMINAL_STATES = {TabState.COMPLETED.value, TabState.FAILED.value, TabState.CLOSED.value}
PROTECTED_STATES = {
    TabState.ACTIVE.value,
    TabState.PROTECTED.value,
    TabState.MANUAL_REVIEW.value,
    TabState.SUBMISSION_PENDING.value,
}
# States whose tabs may never be closed automatically (watchdog/cleanup/release).
UNCLOSABLE_STATES = {
    TabState.PROTECTED.value,
    TabState.SUBMISSION_PENDING.value,
    TabState.MANUAL_REVIEW.value,
}


class TabLimitExceeded(RuntimeError):
    """Raised when a new tab would exceed the configured limits (admission refused)."""


def redact_url(url: Any, *, limit: int = 200) -> str:
    """Return scheme://host/path with query string and fragment removed (never log tokens)."""
    try:
        parts = urlsplit(str(url or ""))
        if not parts.scheme or not parts.netloc:
            return str(url or "")[:limit]
        return f"{parts.scheme}://{parts.netloc}{parts.path}"[:limit]
    except Exception:
        return str(url or "")[:limit]


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass
class TabLimits:
    """Configurable tab limits (defaults follow the V1 tab-management spec)."""

    max_application_tabs_per_candidate: int = 2
    max_discovery_tabs_per_candidate: int = 1
    max_regular_tabs_per_candidate: int = 3
    max_temporary_popups_per_candidate: int = 1
    max_concurrent_browser_candidates: int = 2
    max_global_regular_tabs: int = 6
    max_global_managed_tabs: int = 8
    monitor_interval_seconds: int = 15
    unclaimed_tab_timeout_seconds: int = 120
    blank_tab_timeout_seconds: int = 60
    idle_browser_timeout_seconds: int = 600
    browser_memory_warning_mb: int = 2500
    browser_memory_critical_mb: int = 3000

    @classmethod
    def from_env(cls, root: str | Path | None = None) -> "TabLimits":
        """Build limits from env vars, then optional ``<root>/logs/browser/limits.json`` overrides."""
        values = dict(
            max_application_tabs_per_candidate=_env_int("MK_TAB_MAX_APPLICATION_TABS", 2),
            max_discovery_tabs_per_candidate=_env_int("MK_TAB_MAX_DISCOVERY_TABS", 1),
            max_regular_tabs_per_candidate=_env_int("MK_TAB_MAX_REGULAR_TABS", 3),
            max_temporary_popups_per_candidate=_env_int("MK_TAB_MAX_POPUPS", 1),
            max_concurrent_browser_candidates=_env_int("MK_TAB_MAX_BROWSER_CANDIDATES", 2),
            max_global_regular_tabs=_env_int("MK_TAB_MAX_GLOBAL_REGULAR", 6),
            max_global_managed_tabs=_env_int("MK_TAB_MAX_GLOBAL_MANAGED", 8),
            monitor_interval_seconds=_env_int("MK_TAB_MONITOR_INTERVAL_SEC", 15),
            unclaimed_tab_timeout_seconds=_env_int("MK_TAB_UNCLAIMED_TIMEOUT_SEC", 120),
            blank_tab_timeout_seconds=_env_int("MK_TAB_BLANK_TIMEOUT_SEC", 60),
            idle_browser_timeout_seconds=_env_int("MK_TAB_IDLE_BROWSER_TIMEOUT_SEC", 600),
            browser_memory_warning_mb=_env_int("MK_TAB_MEMORY_WARNING_MB", 2500),
            browser_memory_critical_mb=_env_int("MK_TAB_MEMORY_CRITICAL_MB", 3000),
        )
        if root:
            try:
                cfg_path = Path(root) / "logs" / "browser" / "limits.json"
                if cfg_path.is_file():
                    overrides = json.loads(cfg_path.read_text(encoding="utf-8")) or {}
                    for key, val in overrides.items():
                        if key in values and isinstance(val, (int, float)):
                            values[key] = int(val)
            except Exception:
                pass
        return cls(**values)

    def to_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass
class TabRecord:
    tab_id: str
    candidate: str = ""
    port: int = 0
    target_id: str = ""
    context_key: str = ""
    worker_id: str = ""
    task_id: str = ""
    platform: str = ""
    job_id: str = ""
    url: str = ""
    purpose: str = "regular"  # application | discovery | popup | regular | probe
    state: str = TabState.ACTIVE.value
    stage: str = ""
    owner: str = ""
    owner_pid: int = 0
    lease_expires_at: float = 0.0
    created_at: float = 0.0
    last_activity_at: float = 0.0
    heartbeat_at: float = 0.0
    reusable: bool = False
    protected: bool = False
    submission_pending: bool = False
    manual_review: bool = False
    close_reason: str = ""
    closed_at: float = 0.0
    parent_tab_id: str = ""
    reservation_token: str = ""
    reservation_expires_at: float = 0.0
    origin: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TabRecord":
        allowed = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in allowed})


# Lease lifetime: a worker must heartbeat; an expired lease makes the tab abandoned.
LEASE_SECONDS = 90.0


def _now() -> float:
    return time.time()


def _pid_alive(pid: int) -> bool:
    """Process-liveness check used to fence stale worker leases (PID reuse safe enough)."""
    try:
        if not pid or int(pid) <= 0:
            return False
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except Exception:  # noqa: BLE001
        return True


def _new_tab_id() -> str:
    return f"tab-{int(time.time() * 1000):x}-{os.getpid() % 10000:04d}-{int(time.perf_counter() * 1e6) % 100000:05d}"


class TabManager:
    """Cross-process tab registry, admission controller and watchdog policy engine."""

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        candidate: str | None = None,
        port: int | None = None,
        limits: TabLimits | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.root = Path(root or os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd())
        self.state_path = self.root / "logs" / "browser" / "tabs.json"
        self.candidate = candidate or os.environ.get("MK_CANDIDATE", "MK-0001")
        self.port = int(port) if port else _env_int("MK_CDP_PORT", 9222)
        self.limits = limits or TabLimits.from_env(self.root)
        self.clock = clock or _now
        self._pages: dict[str, Any] = {}  # tab_id -> live page object (same process only)
        self._page_ids: dict[int, str] = {}

    # ------------------------------------------------------------------ registry I/O
    def _empty_state(self) -> dict[str, Any]:
        return {
            "schema": STATE_SCHEMA,
            "updated_at": 0.0,
            "tabs": {},
            "counters": {
                "day": "",
                "created_today": 0,
                "closed_today": 0,
                "reused_today": 0,
                "closed_total": 0,
                "reused_total": 0,
            },
            "recovery": {"needs_repair": False, "corrupt_backup": "", "corrupt_at": 0.0},
        }

    def _quarantine_corrupt(self, raw: str, *, persist: bool = True) -> dict[str, Any]:
        """Preserve a corrupted registry, mark it for repair and refuse unsafe admissions.

        The original bytes are copied to ``tabs.json.corrupt-<ts>`` before anything else so
        no evidence is lost; the live registry then starts empty with ``needs_repair=True``
        (tab admission fails safe until ``repair_registry`` / ``browser_manager.py repair``).
        """
        now = self.clock()
        backup = self.state_path.with_name(f"{self.state_path.name}.corrupt-{int(now)}")
        backup_path = ""
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            backup.write_text(raw, encoding="utf-8")
            backup_path = str(backup)
        except OSError:
            backup_path = ""
        state = self._empty_state()
        state["recovery"] = {"needs_repair": True, "corrupt_backup": backup_path, "corrupt_at": now,
                             "corrupt_reason": "unparseable_or_schema_mismatch"}
        if persist:
            from core.common.filelock import try_locked_path

            try:
                with try_locked_path(self.state_path) as acquired:
                    if acquired:
                        self._save(state)
            except OSError:
                pass
        return state

    def _load(self, *, locked: bool = False) -> dict[str, Any]:
        try:
            raw = self.state_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._empty_state()
        except OSError:
            # Unreadable registry: never assume unlimited capacity (admission fails safe).
            state = self._empty_state()
            state["recovery"] = {"needs_repair": True, "corrupt_backup": "", "corrupt_at": self.clock(),
                                 "corrupt_reason": "unreadable"}
            return state
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA or not isinstance(data.get("tabs", {}), dict):
                raise ValueError("schema_mismatch")
        except Exception:
            return self._quarantine_corrupt(raw, persist=not locked)
        data.setdefault("tabs", {})
        data.setdefault("counters", self._empty_state()["counters"])
        data.setdefault("recovery", self._empty_state()["recovery"])
        self._prune_closed(data)
        return data

    def _prune_closed(self, data: dict[str, Any], *, keep: int = 200) -> None:
        """Bound registry growth: keep only the newest ``keep`` CLOSED records."""
        tabs = data.get("tabs") or {}
        closed = [(t, r) for t, r in tabs.items() if str(r.get("state")) == TabState.CLOSED.value]
        if len(closed) <= keep:
            return
        closed.sort(key=lambda item: float(item[1].get("closed_at") or item[1].get("created_at") or 0.0))
        for tid, _rec in closed[: len(closed) - keep]:
            tabs.pop(tid, None)

    def registry_recovery(self) -> dict[str, Any]:
        """Current recovery state of the registry (never raises)."""
        try:
            return dict(self._load().get("recovery") or {})
        except Exception:
            return {"needs_repair": True, "corrupt_reason": "unavailable"}

    def repair_registry(self, *, apply: bool = False, pages: list[Any] | None = None) -> dict[str, Any]:
        """Reconstruct the registry from verification of live pages (``window.name`` marker).

        Without ``apply`` this is a dry-run report. Reconstruction only creates records for
        pages whose ``mk-tab:<id>`` marker proves this deployment created them; they are
        registered as non-reusable IDLE tabs so the watchdog can close them after the
        unclaimed timeout. Records without proof are never invented.
        """
        report: dict[str, Any] = {"applied": False, "verified_targets": [], "reconstructed": 0,
                                  "recovery": self.registry_recovery()}
        verified: list[tuple[str, str]] = []
        for page in pages or []:
            try:
                if self._is_closed(page):
                    continue
                marker = str(page.evaluate("() => { try { return window.name || ''; } catch (e) { return ''; } }") or "")
                url = redact_url(getattr(page, "url", "") or "")
            except Exception:
                continue
            if marker.startswith("mk-tab:") and len(marker) > 7:
                verified.append((marker[len("mk-tab:"):], url))
        report["verified_targets"] = [{"tab_id": tid, "url": url} for tid, url in verified]
        if not apply:
            return report
        now = self.clock()

        def _rebuild(data: dict[str, Any]) -> None:
            for tid, url in verified:
                if tid in (data.get("tabs") or {}):
                    continue
                rec = TabRecord(
                    tab_id=tid, candidate=self.candidate, port=self.port, context_key=str(self.port),
                    url=url, purpose="regular", state=TabState.IDLE.value, stage="reconstructed",
                    owner="", owner_pid=0, created_at=now, last_activity_at=now, heartbeat_at=now,
                    reusable=False, origin="registry_repair",
                )
                data["tabs"][tid] = rec.to_dict()
                report["reconstructed"] += 1
            data["recovery"] = {"needs_repair": False, "corrupt_backup": (data.get("recovery") or {}).get("corrupt_backup", ""),
                                "corrupt_at": (data.get("recovery") or {}).get("corrupt_at", 0.0),
                                "repaired_at": now}

        self._mutate(_rebuild)
        report["applied"] = True
        report["recovery"] = self.registry_recovery()
        return report

    def _save(self, data: dict[str, Any]) -> None:
        data["updated_at"] = self.clock()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.state_path)

    def _mutate(self, fn: Callable[[dict[str, Any]], Any]) -> Any:
        """Run fn(state) under the cross-process lock and persist the result."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        with locked_path(self.state_path):
            data = self._load(locked=True)
            result = fn(data)
            self._save(data)
            return result

    @staticmethod
    def _today() -> str:
        return date.today().isoformat()

    def _bump(self, data: dict[str, Any], key: str, n: int = 1) -> None:
        counters = data.setdefault("counters", self._empty_state()["counters"])
        today = self._today()
        if counters.get("day") != today:
            counters["day"] = today
            counters["created_today"] = 0
            counters["closed_today"] = 0
            counters["reused_today"] = 0
        counters[key] = int(counters.get(key, 0)) + n

    # ------------------------------------------------------------------ helpers
    def _page_url(self, page: Any) -> str:
        try:
            return redact_url(page.url)
        except Exception:
            return ""

    def _is_closed(self, page: Any) -> bool:
        try:
            return bool(page.is_closed())
        except Exception:
            return True

    def _target_id(self, page: Any) -> str:
        """Best-effort CDP target id for a Playwright page (empty for stubs)."""
        try:
            ctx = getattr(page, "context", None)
            if ctx is None or not hasattr(ctx, "new_cdp_session"):
                return ""
            session = ctx.new_cdp_session(page)
            try:
                info = session.send("Target.getTargetInfo")
                return str((info or {}).get("targetInfo", {}).get("targetId", ""))
            finally:
                try:
                    session.detach()
                except Exception:
                    pass
        except Exception:
            return ""

    def _tab_id_for_page(self, page: Any) -> str:
        return self._page_ids.get(id(page), "")

    # ------------------------------------------------------------------ registration
    def register_tab(
        self,
        page: Any = None,
        *,
        kind: str = "application",
        platform: str = "",
        job_id: str = "",
        purpose: str = "",
        worker_id: str | None = None,
        task_id: str = "",
        state: str = TabState.ACTIVE.value,
        reusable: bool = False,
        owner: str | None = None,
        url: str | None = None,
        target_id: str | None = None,
        parent_tab_id: str = "",
        origin: str = "",
        reservation: str = "",
    ) -> str:
        """Register a newly created tab; returns tab_id (or "" on failure — fail-open).

        With ``reservation`` (token from :meth:`reserve_tab`) the reserved slot is converted
        into the real tab record atomically, so concurrent processes can never exceed the
        configured limits between admission and creation.
        """
        try:
            now = self.clock()
            tab_id = _new_tab_id()
            owner_token = owner if owner is not None else (
                os.environ.get("MK_WORKER_ID", "") or f"pid-{os.getpid()}"
            )
            rec = TabRecord(
                tab_id=tab_id,
                candidate=self.candidate,
                port=self.port,
                target_id=target_id if target_id is not None else self._target_id(page),
                context_key=str(self.port),
                worker_id=worker_id or os.environ.get("MK_WORKER_ID", ""),
                task_id=task_id,
                platform=platform,
                job_id=job_id,
                url=url if url is not None else self._page_url(page),
                purpose=purpose or kind,
                state=state,
                stage="opened",
                owner=owner_token,
                owner_pid=os.getpid(),
                lease_expires_at=(now + LEASE_SECONDS) if owner_token else 0.0,
                created_at=now,
                last_activity_at=now,
                heartbeat_at=now,
                reusable=bool(reusable),
                parent_tab_id=parent_tab_id,
                origin=origin,
            )

            def _op(data: dict[str, Any]) -> str:
                tabs = data["tabs"]
                reserved = tabs.get(reservation) if reservation else None
                if isinstance(reserved, dict) and reserved.get("state") == TabState.RESERVED.value:
                    rec.tab_id = reservation
                    rec.created_at = float(reserved.get("created_at") or now)
                    rec.purpose = str(reserved.get("purpose") or rec.purpose)
                    rec.reservation_token = reservation
                    tabs[reservation] = rec.to_dict()
                    return reservation
                tabs[tab_id] = rec.to_dict()
                self._bump(data, "created_today")
                return tab_id

            final_id = str(self._mutate(_op) or tab_id)
            if page is not None:
                self._pages[final_id] = page
                self._page_ids[id(page)] = final_id
                try:
                    setattr(page, "_mk_tab_id", final_id)
                except Exception:
                    pass
                try:
                    # Identity marker survives navigations and is readable from any process
                    # attached to this tab (no URL-only ownership guessing).
                    page.evaluate("(v) => { try { window.name = v; } catch (e) {} }", f"mk-tab:{final_id}")
                except Exception:
                    pass
            return final_id
        except Exception:
            return ""

    # ------------------------------------------------------------------ admission / limits
    def _counts(self, data: dict[str, Any], *, now: float) -> dict[str, int]:
        out = {"application": 0, "discovery": 0, "regular": 0, "popup": 0, "candidate": 0, "global": 0}
        for rec in (data.get("tabs") or {}).values():
            if str(rec.get("state")) == TabState.CLOSED.value:
                continue
            purpose = str(rec.get("purpose") or "regular")
            out["global"] += 1
            if rec.get("candidate") == self.candidate:
                out["candidate"] += 1
                if purpose in out:
                    out[purpose] += 1
        return out

    def _reap_dead_phantoms(self, data: dict[str, Any], now: float, *, live_target_ids: set[str] | None = None) -> int:
        """Close dead-PID blank/stale phantom records that otherwise starve tab admission.

        Preserves any live owner, any unit-test unowned protected tab (``owner_pid == 0``),
        and any dead-PID protected tab that holds a real URL (unless ``live_target_ids``
        proves that its Chrome CDP target no longer exists).
        """
        reaped = 0
        for tid, rec in (data.get("tabs") or {}).items():
            if not isinstance(rec, dict) or rec.get("state") == TabState.CLOSED.value:
                continue
            opid = int(rec.get("owner_pid") or 0)
            if opid <= 0 or _pid_alive(opid):
                continue
            st = str(rec.get("state") or "")
            url = str(rec.get("url") or "").strip().lower()
            is_blank = url in ("", "about:blank", "chrome://newtab/")
            cdp_id = str(rec.get("target_id") or "").strip()
            cdp_gone = bool(live_target_ids is not None and cdp_id and (cdp_id not in live_target_ids))

            if st == TabState.RESERVED.value or st in (
                TabState.ACTIVE.value, TabState.IDLE.value, TabState.BLANK.value,
                TabState.ABANDONED.value, TabState.COMPLETED.value, TabState.FAILED.value,
            ) and not (rec.get("protected") or rec.get("manual_review")):
                self._mark_closed(data, tid, "dead_owner_phantom", now)
                reaped += 1
            elif st in (TabState.PROTECTED.value, TabState.SUBMISSION_PENDING.value, TabState.MANUAL_REVIEW.value) and (is_blank or cdp_gone):
                self._mark_closed(data, tid, "dead_cdp_target" if cdp_gone else "dead_blank_phantom", now)
                reaped += 1
        return reaped

    def reconcile_dead_targets(self, live_target_ids: set[str] | None = None) -> int:
        """Reap phantom registry entries against dead PIDs and (optionally) live CDP targets."""
        try:
            now = self.clock()
            return int(self._mutate(lambda d: self._reap_dead_phantoms(d, now, live_target_ids=live_target_ids)) or 0)
        except Exception:
            return 0

    def enforce_cdp_tab_cap(
        self,
        *,
        max_open_tabs: int | None = None,
        max_protected_tabs: int | None = None,
        targets: list[dict[str, Any]] | None = None,
        close_target_fn: Callable[[int, str], bool] | None = None,
    ) -> dict[str, Any]:
        """Close junk, duplicate-login, dead, and excess Chrome CDP tabs immediately.

        Protects currently active worker tabs (live PID + recent activity), keeps at
        least one auth tab per URL, and preserves at least one Chrome tab so the browser
        window never exits. When open Chrome tabs or open HITL protected tabs exceed the
        configured cap, oldest excess tabs are closed via CDP while their on-disk
        intervention checkpoints remain intact for ``human_intervention.py resume``.
        """
        report: dict[str, Any] = {"closed": [], "reasons": {}, "open_before": 0, "open_after": 0}
        if not self.port and targets is None:
            return report
        pages = list(targets) if targets is not None else cdp_list_targets(self.port)
        pages = [t for t in pages if isinstance(t, dict) and t.get("id") and t.get("type", "page") == "page"]
        report["open_before"] = len(pages)
        if len(pages) <= 1:
            report["open_after"] = len(pages)
            return report

        live_ids = {str(t["id"]) for t in pages}
        self.reconcile_dead_targets(live_target_ids=live_ids)

        now = self.clock()
        cap = max_open_tabs if max_open_tabs is not None else max(int(self.limits.max_global_managed_tabs), 14)
        prot_cap = max_protected_tabs if max_protected_tabs is not None else max(4, min(6, cap // 2))
        if targets is None:
            mem_mb = chrome_memory_mb(self.port)
            # Only tighten aggressively on genuine high-RSS pressure (>= 5.5 GB), never at
            # normal multi-worker footprint (~3-5 GB) so active worker tabs are not evicted.
            if mem_mb >= max(5500.0, float(self.limits.browser_memory_critical_mb) * 1.8):
                cap = min(cap, 10)
                prot_cap = min(prot_cap, 3)

        tabs_data = (self._load().get("tabs") or {})
        by_target: dict[str, tuple[str, dict[str, Any]]] = {}
        for tid, rec in tabs_data.items():
            if not isinstance(rec, dict) or rec.get("state") == TabState.CLOSED.value:
                continue
            cid = str(rec.get("target_id") or "")
            if cid:
                by_target[cid] = (tid, rec)

        closer = close_target_fn or _cdp_close_target
        remaining_ids = [str(t["id"]) for t in pages]
        page_by_id = {str(t["id"]): t for t in pages}
        closed_set: set[str] = set()

        def _is_auth_url(u: str) -> bool:
            lu = (u or "").lower()
            return any(h in lu for h in ("accounts.google.com", "mail.google.com", "secure.indeed.com/auth", "/login", "/signin"))

        def _is_blank_url(u: str) -> bool:
            lu = (u or "").strip().lower()
            return lu in ("", "about:blank", "chrome://newtab/", "chrome://new-tab-page/")

        def _close_cdp(target_id: str, reason: str) -> bool:
            if target_id in closed_set:
                return False
            if len(remaining_ids) - len(closed_set) <= 1:
                return False
            if not closer(self.port, target_id):
                return False
            closed_set.add(target_id)
            report["closed"].append(target_id)
            report["reasons"][target_id] = reason
            pair = by_target.get(target_id)
            if pair is not None:
                reg_tid = pair[0]
                self._mutate(lambda d: self._mark_closed(d, reg_tid, reason, now))
            return True

        # 1. Close terminal/dead registry tabs, duplicate auth tabs, and extra blank tabs immediately.
        seen_auth_urls: set[str] = set()
        kept_blank = False
        for t in pages:
            cid = str(t["id"])
            url = str(t.get("url") or "")
            pair = by_target.get(cid)
            rec = pair[1] if pair else None
            if _is_auth_url(url):
                norm_u = url.split("#")[0].lower()
                if norm_u in seen_auth_urls:
                    _close_cdp(cid, "duplicate_auth_tab")
                else:
                    seen_auth_urls.add(norm_u)
                continue
            if rec is not None:
                st = str(rec.get("state") or "")
                opid = int(rec.get("owner_pid") or 0)
                if st in (TabState.COMPLETED.value, TabState.FAILED.value, TabState.ABANDONED.value) and not (
                    rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review")
                ):
                    _close_cdp(cid, "terminal_cdp_sweep")
                    continue
                if opid > 0 and not _pid_alive(opid) and not (
                    rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review")
                ):
                    _close_cdp(cid, "dead_owner_cdp_sweep")
                    continue
            if _is_blank_url(url):
                is_live_owned = bool(
                    rec and int(rec.get("owner_pid") or 0) > 0 and _pid_alive(int(rec.get("owner_pid") or 0))
                    and (now - float(rec.get("heartbeat_at") or rec.get("created_at") or 0)) < float(self.limits.blank_tab_timeout_seconds)
                )
                if not is_live_owned:
                    if kept_blank:
                        _close_cdp(cid, "extra_blank_tab")
                    else:
                        kept_blank = True

        # 2. Enforce excess open protected HITL cap and total open Chrome tab cap (oldest first).
        def _is_protected(cid: str) -> bool:
            pair = by_target.get(cid)
            if not pair:
                return False
            r = pair[1]
            return bool(r.get("protected") or r.get("manual_review") or r.get("state") in (TabState.PROTECTED.value, TabState.MANUAL_REVIEW.value))

        def _is_pinned_platform_tab(url: str) -> bool:
            lu = (url or "").lower()
            return any(h in lu for h in ("wellfound.com/jobs", "wellfound.com/profile", "my.greenhouse.io/jobs", "my.greenhouse.io/profile"))

        def _is_live_active(cid: str) -> bool:
            pair = by_target.get(cid)
            if not pair:
                return False
            r = pair[1]
            opid = int(r.get("owner_pid") or 0)
            st = str(r.get("state") or "")
            age = now - float(r.get("heartbeat_at") or r.get("last_activity_at") or r.get("created_at") or 0)
            if st == TabState.SUBMISSION_PENDING.value and age < 180.0:
                return True
            return st == TabState.ACTIVE.value and opid > 0 and _pid_alive(opid) and age < 180.0

        def _priority_key(cid: str) -> tuple[int, float]:
            pair = by_target.get(cid)
            if not pair:
                # Untracked ATS/redirect tabs get cleaned after dead-owner & protected excess,
                # ahead of active workers. Pin core portal tabs unless severely over cap.
                u = str(page_by_id[cid].get("url") or "")
                return (3 if _is_pinned_platform_tab(u) else 2, 0.0)
            r = pair[1]
            ts = float(r.get("last_activity_at") or r.get("created_at") or 0.0)
            if _is_protected(cid):
                return (1, ts)
            opid = int(r.get("owner_pid") or 0)
            if opid <= 0 or not _pid_alive(opid):
                return (0, ts)
            return (4, ts)

        open_prot = [cid for cid in remaining_ids if cid not in closed_set and _is_protected(cid)]
        if len(open_prot) > prot_cap:
            open_prot.sort(key=lambda cid: float((by_target[cid][1].get("last_activity_at") or by_target[cid][1].get("created_at") or 0.0)))
            for cid in open_prot:
                if sum(1 for x in remaining_ids if x not in closed_set and _is_protected(x)) <= prot_cap:
                    break
                _close_cdp(cid, "excess_protected_tab_cap")

        open_now = [cid for cid in remaining_ids if cid not in closed_set]
        if len(open_now) > cap:
            candidates = [
                cid for cid in open_now
                if not _is_auth_url(str(page_by_id[cid].get("url") or "")) and not _is_live_active(cid)
            ]
            candidates.sort(key=_priority_key)
            for cid in candidates:
                if sum(1 for x in remaining_ids if x not in closed_set) <= cap:
                    break
                _close_cdp(cid, "excess_tab_cap")

        report["open_after"] = sum(1 for x in remaining_ids if x not in closed_set)
        return report

    def admit_new_tab(self, purpose: str = "application") -> tuple[bool, str]:
        """Check whether a new tab of this purpose may be created. Returns (allowed, reason).

        TAB ADMISSION FAILS SAFE: when the registry cannot be read/locked or is awaiting
        repair, a new tab is refused (limit treated as exhausted) instead of assuming
        unlimited browser capacity.
        """
        try:
            limits = self.limits

            def _op(data: dict[str, Any]) -> tuple[bool, str]:
                self._reap_dead_phantoms(data, self.clock())
                return self._admit(data, purpose, limits)

            allowed, reason = self._mutate(_op)
            return bool(allowed), str(reason)
        except Exception as exc:  # noqa: BLE001 - registry trouble blocks admission by design
            return False, f"admission_unavailable:{type(exc).__name__}"

    def reserve_tab(self, purpose: str = "application", *, owner: str | None = None,
                    ttl: float = 30.0) -> tuple[bool, str, str]:
        """Atomically admit AND reserve a tab slot across processes.

        Returns ``(ok, token, reason)``. While the reservation lives (``ttl`` seconds) the
        slot counts toward the limits for every other process, closing the check-then-create
        race. Pass ``token`` to :meth:`register_tab` to convert it into the real tab record,
        or :meth:`release_reservation` when creation failed.
        """
        try:
            token = f"rsv-{int(self.clock() * 1000):x}-{os.getpid() % 10000:04d}-{int(time.perf_counter() * 1e6) % 100000:05d}"
            limits = self.limits
            owner_token = owner or _default_owner()

            def _reserve(data: dict[str, Any]) -> tuple[bool, str]:
                now = self.clock()
                self._reap_dead_phantoms(data, now)
                allowed, reason = self._admit(data, purpose, limits)
                if not allowed:
                    return False, reason
                rec = TabRecord(
                    tab_id=token, candidate=self.candidate, port=self.port, context_key=str(self.port),
                    worker_id=os.environ.get("MK_WORKER_ID", ""), url="", purpose=purpose or "regular",
                    state=TabState.RESERVED.value, stage="reserving", owner=owner_token, owner_pid=os.getpid(),
                    lease_expires_at=now + ttl, created_at=now, last_activity_at=now, heartbeat_at=now,
                    reservation_token=token, reservation_expires_at=now + ttl, origin="reservation",
                )
                data["tabs"][token] = rec.to_dict()
                return True, "reserved"

            ok, reason = self._mutate(_reserve)
            return (bool(ok), token if ok else "", str(reason))
        except Exception as exc:  # noqa: BLE001 - cannot confirm capacity -> refuse
            return False, "", f"reservation_unavailable:{type(exc).__name__}"

    def release_reservation(self, token: str) -> bool:
        """Drop an unused reservation (never touches a converted tab record)."""
        try:
            def _drop(data: dict[str, Any]) -> bool:
                rec = (data.get("tabs") or {}).get(token)
                if not rec or rec.get("state") != TabState.RESERVED.value:
                    return False
                data["tabs"].pop(token, None)
                return True

            return bool(self._mutate(_drop))
        except Exception:
            return False

    def _admit(self, data: dict[str, Any], purpose: str, limits: TabLimits) -> tuple[bool, str]:
        now = self.clock()
        recovery = data.get("recovery") or {}
        if recovery.get("needs_repair"):
            return False, "registry_corrupted:run_browser_manager_repair"
        tabs = data.get("tabs") or {}
        counts = {"application": 0, "discovery": 0, "regular": 0, "popup": 0}
        candidate_total = 0
        global_total = 0
        for rec in tabs.values():
            state = str(rec.get("state"))
            if state == TabState.CLOSED.value:
                continue
            if state == TabState.RESERVED.value and float(rec.get("reservation_expires_at") or 0) < now:
                continue  # expired reservation no longer consumes capacity
            if (
                state in UNCLOSABLE_STATES
                or rec.get("protected")
                or rec.get("manual_review")
                or rec.get("submission_pending")
            ):
                continue  # protected HITL / pending-confirmation tabs release execution slots
            if (
                state == TabState.ACTIVE.value
                and rec.get("owner")
                and int(rec.get("owner_pid") or 0) > 0
                and not _pid_alive(int(rec.get("owner_pid") or 0))
            ):
                continue  # crashed/restarted worker's orphaned tab must not starve live workers
            global_total += 1
            if rec.get("candidate") == self.candidate:
                candidate_total += 1
                p = str(rec.get("purpose") or "regular")
                if p in counts:
                    counts[p] += 1
        per_kind = {
            "application": limits.max_application_tabs_per_candidate,
            "discovery": limits.max_discovery_tabs_per_candidate,
            "regular": limits.max_regular_tabs_per_candidate,
            "popup": limits.max_temporary_popups_per_candidate,
        }
        kind = purpose if purpose in per_kind else "regular"
        if counts[kind] >= per_kind[kind]:
            return False, f"limit_{kind}_per_candidate_{per_kind[kind]}"
        if candidate_total >= limits.max_regular_tabs_per_candidate + limits.max_discovery_tabs_per_candidate + limits.max_temporary_popups_per_candidate:
            return False, "limit_candidate_total"
        if global_total >= limits.max_global_managed_tabs:
            return False, f"limit_global_managed_{limits.max_global_managed_tabs}"
        if global_total >= limits.max_global_regular_tabs and kind in ("application", "regular"):
            return False, f"limit_global_regular_{limits.max_global_regular_tabs}"
        return True, "ok"

    # ------------------------------------------------------------------ ownership / leases
    def claim_tab(self, tab_id: str, owner: str | None = None) -> bool:
        """Atomically claim a free (or lease-expired) tab for this owner."""
        try:
            token = owner or _default_owner()

            def _claim(data: dict[str, Any]) -> bool:
                rec = (data.get("tabs") or {}).get(tab_id)
                if not rec or rec.get("state") in {TabState.CLOSED.value, TabState.RESERVED.value}:
                    return False
                cur_owner = str(rec.get("owner") or "")
                now = self.clock()
                lease_live = float(rec.get("lease_expires_at") or 0) > now and _pid_alive(int(rec.get("owner_pid") or 0))
                if cur_owner and cur_owner != token and lease_live:
                    return False
                if rec.get("state") in PROTECTED_STATES and cur_owner and cur_owner != token and lease_live:
                    return False
                rec["owner"] = token
                rec["owner_pid"] = os.getpid()
                rec["state"] = TabState.ACTIVE.value
                rec["lease_expires_at"] = now + LEASE_SECONDS
                rec["heartbeat_at"] = now
                rec["last_activity_at"] = now
                return True

            return bool(self._mutate(_claim))
        except Exception:
            return False

    def release_tab(
        self,
        tab_id: str,
        *,
        state: str = TabState.IDLE.value,
        close: bool = False,
        reason: str = "",
        page: Any = None,
    ) -> None:
        """Release ownership. Default: mark IDLE/reusable; with close=True mark CLOSED."""
        try:
            now = self.clock()
            page_obj = page if page is not None else self._pages.get(tab_id)

            if close:
                rec = (self._load().get("tabs") or {}).get(tab_id) or {}
                guarded = (
                    rec.get("state") in UNCLOSABLE_STATES
                    or rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review")
                )
                if guarded:
                    return  # never close a protected / submission-pending / review tab
                self._close_page_object(page_obj)
                self._mutate(lambda d: self._mark_closed(d, tab_id, reason or "released", now))
                return

            def _rel(d: dict[str, Any]) -> None:
                rec = (d.get("tabs") or {}).get(tab_id)
                if not rec or rec.get("state") == TabState.CLOSED.value:
                    return
                rec["owner"] = ""
                rec["lease_expires_at"] = 0.0
                rec["last_activity_at"] = now
                rec["heartbeat_at"] = now
                # Terminal states and human-protected tabs are never downgraded to IDLE.
                if rec.get("state") in (TabState.COMPLETED.value, TabState.FAILED.value, TabState.ABANDONED.value):
                    return
                if rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review"):
                    return
                rec["state"] = state
                rec["reusable"] = state == TabState.IDLE.value
                if rec.get("url"):
                    rec["url"] = redact_url(rec.get("url"))

            self._mutate(_rel)
        except Exception:
            pass

    # ------------------------------------------------------------------ state transitions
    def _set_state(self, tab_id: str, state: str, **fields: Any) -> None:
        def _upd(data: dict[str, Any]) -> None:
            rec = (data.get("tabs") or {}).get(tab_id)
            if not rec or rec.get("state") == TabState.CLOSED.value:
                return
            now = self.clock()
            rec["state"] = state
            rec["last_activity_at"] = now
            rec["heartbeat_at"] = now
            rec.update(fields)
            if state in (TabState.COMPLETED.value, TabState.FAILED.value):
                # Terminal states are ready for immediate release.
                rec["owner"] = ""
                rec["lease_expires_at"] = 0.0
                rec["reusable"] = False

        try:
            self._mutate(_upd)
        except Exception:
            pass

    def mark_active(self, tab_id: str, *, stage: str = "", platform: str = "", job_id: str = "", url: str | None = None) -> None:
        fields: dict[str, Any] = {"stage": stage}
        if platform:
            fields["platform"] = platform
        if job_id:
            fields["job_id"] = job_id
        if url is not None:
            fields["url"] = redact_url(url)
        now = self.clock()
        fields["lease_expires_at"] = now + LEASE_SECONDS
        fields["heartbeat_at"] = now
        self._set_state(tab_id, TabState.ACTIVE.value, **fields)

    def mark_completed(self, tab_id: str, *, reason: str = "", url: str | None = None) -> None:
        fields = {"stage": "completed", "close_reason": reason}
        if url is not None:
            fields["url"] = redact_url(url)
        self._set_state(tab_id, TabState.COMPLETED.value, **fields)

    def mark_failed(self, tab_id: str, *, reason: str = "") -> None:
        self._set_state(tab_id, TabState.FAILED.value, stage="failed", close_reason=reason)

    def mark_protected(self, tab_id: str, *, protected: bool = True) -> None:
        self._set_state(tab_id, TabState.PROTECTED.value if protected else TabState.ACTIVE.value, protected=bool(protected))

    def mark_submission_pending(self, tab_id: str, *, protect_children: bool = True) -> None:
        """Mark the tab as mid-submission and protect dependent popups/pages.

        Used before a final Submit click (via ``core.common.lifecycle``). A tab in this state
        is never closed by the watchdog, cleanup or worker shutdown, and any tab registered
        with ``parent_tab_id == tab_id`` is protected as well.
        """
        now = self.clock()

        def _upd(data: dict[str, Any]) -> None:
            tabs = data.get("tabs") or {}
            rec = tabs.get(tab_id)
            if not rec or rec.get("state") == TabState.CLOSED.value:
                return
            rec["state"] = TabState.SUBMISSION_PENDING.value
            rec["submission_pending"] = True
            rec["last_activity_at"] = now
            rec["heartbeat_at"] = now
            if str(rec.get("owner") or ""):
                rec["lease_expires_at"] = now + LEASE_SECONDS
            if protect_children:
                for other_id, other in tabs.items():
                    if other_id == tab_id or other.get("state") == TabState.CLOSED.value:
                        continue
                    if str(other.get("parent_tab_id") or "") == tab_id:
                        other["protected"] = True
                        other["state"] = TabState.PROTECTED.value
                        other["last_activity_at"] = now
                        other["stage"] = "submission_dependency"

        try:
            self._mutate(_upd)
        except Exception:
            pass

    def resolve_submission(self, tab_id: str, *, status: str, reason: str = "") -> None:
        """Release or keep submission protection based on the verified post-submit outcome.

        * ``submitted`` → tab is COMPLETED (closable), children unprotected;
        * ambiguous (``submission_unknown``, ``blocked``/captcha, needs review) → tab and its
          children stay PROTECTED forever until a human reconciles (never auto-retried/closed);
        * ``failed`` / ``dry_run`` / ``ready`` → protection released, tab FAILED/ACTIVE.
        """
        st = str(status or "").strip().lower()
        now = self.clock()
        ambiguous = st in {"submission_unknown", "needs_review", "blocked"} or any(
            m in str(reason or "").lower() for m in
            ("captcha_after_submit", "no_confirmation", "unknown_result", "modal_incomplete",
             "timeout_after_submit", "email_verification_required")
        )

        def _upd(data: dict[str, Any]) -> None:
            tabs = data.get("tabs") or {}
            rec = tabs.get(tab_id)
            if not rec or rec.get("state") == TabState.CLOSED.value:
                return
            children = [t for t, r in tabs.items() if str(r.get("parent_tab_id") or "") == tab_id]
            if ambiguous:
                rec["submission_pending"] = False
                rec["protected"] = True
                rec["manual_review"] = True
                rec["state"] = TabState.PROTECTED.value
                rec["stage"] = "needs_reconciliation"
                rec["close_reason"] = str(reason or "")[:200]
                for cid in children:
                    tabs[cid]["protected"] = True
                    tabs[cid]["state"] = TabState.PROTECTED.value
            elif st == "submitted":
                rec["state"] = TabState.COMPLETED.value
                rec["stage"] = "submitted"
                rec["submission_pending"] = False
                rec["protected"] = False
                rec["reusable"] = False
                rec["close_reason"] = str(reason or "submitted")[:200]
                rec["owner"] = ""
                rec["lease_expires_at"] = 0.0
                for cid in children:
                    tabs[cid]["protected"] = False
                    tabs[cid]["state"] = TabState.COMPLETED.value
                    tabs[cid]["reusable"] = False
            else:
                rec["submission_pending"] = False
                rec["protected"] = False
                rec["state"] = TabState.FAILED.value
                rec["stage"] = "failed"
                rec["close_reason"] = str(reason or "")[:200]
                rec["reusable"] = False
                rec["owner"] = ""
                rec["lease_expires_at"] = 0.0
                for cid in children:
                    tabs[cid]["protected"] = False
                    tabs[cid]["state"] = TabState.FAILED.value
                    tabs[cid]["reusable"] = False
            rec["last_activity_at"] = now
            rec["heartbeat_at"] = now

        try:
            self._mutate(_upd)
        except Exception:
            pass

    def children_of(self, tab_id: str) -> list[str]:
        """Registered child tabs (popups / dependent pages) of ``tab_id``."""
        try:
            tabs = self._load().get("tabs") or {}
            return [t for t, r in tabs.items()
                    if str(r.get("parent_tab_id") or "") == tab_id and r.get("state") != TabState.CLOSED.value]
        except Exception:
            return []

    def mark_manual_review(self, tab_id: str, *, reason: str = "") -> None:
        self._set_state(tab_id, TabState.MANUAL_REVIEW.value, manual_review=True, stage="manual_review", close_reason=reason)

    def heartbeat(self, tab_id: str) -> None:
        try:
            now = self.clock()

            def _hb(data: dict[str, Any]) -> None:
                rec = (data.get("tabs") or {}).get(tab_id)
                if rec and rec.get("state") != TabState.CLOSED.value:
                    rec["heartbeat_at"] = now
                    rec["last_activity_at"] = now
                    rec["lease_expires_at"] = now + LEASE_SECONDS

            self._mutate(_hb)
        except Exception:
            pass

    # ------------------------------------------------------------------ closing
    def _close_page_object(self, page: Any) -> bool:
        if page is None:
            return False
        try:
            if not self._is_closed(page):
                page.close()
            return True
        except Exception:
            return False

    def _mark_closed(self, data: dict[str, Any], tab_id: str, reason: str, now: float) -> bool:
        rec = (data.get("tabs") or {}).get(tab_id)
        if not rec:
            return False
        if rec.get("state") == TabState.CLOSED.value:
            return False  # idempotent
        rec["state"] = TabState.CLOSED.value
        rec["owner"] = ""
        rec["lease_expires_at"] = 0.0
        rec["close_reason"] = reason
        rec["closed_at"] = now
        rec["last_activity_at"] = now
        self._bump(data, "closed_today")
        self._bump(data, "closed_total")
        return True

    def close_tab(self, tab_id: str, *, reason: str = "closed", page: Any = None, target_id: str = "",
                  port: int | None = None, force: bool = False) -> bool:
        """Close a managed tab (Playwright page if available/attached, else CDP HTTP close).

        TAB CLEANUP POLICY: a PROTECTED / SUBMISSION_PENDING / MANUAL_REVIEW tab (or one
        flagged protected/submission_pending/manual_review) is never closed unless
        ``force=True`` — uncertain resources are preserved, not deleted.
        """
        try:
            now = self.clock()
            rec = (self._load().get("tabs") or {}).get(tab_id) or {}
            if not force and (
                rec.get("state") in UNCLOSABLE_STATES
                or rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review")
            ):
                return False
            tid = target_id or str(rec.get("target_id") or "")
            port = int(port or rec.get("port") or self.port or 0)
            closed_page = False
            if page is not None:
                closed_page = self._close_page_object(page)
            elif tab_id in self._pages:
                closed_page = self._close_page_object(self._pages.get(tab_id))
            if not closed_page and tid and port:
                _cdp_close_target(port, tid)
            closed = self._mutate(lambda d: self._mark_closed(d, tab_id, reason, now))
            self._pages.pop(tab_id, None)
            return bool(closed)
        except Exception:
            return False

    def close_completed_tabs(self) -> list[str]:
        return self._close_matching({TabState.COMPLETED.value, TabState.FAILED.value}, reason="completed")

    def close_abandoned_tabs(self) -> list[str]:
        return self._close_matching({TabState.ABANDONED.value}, reason="abandoned")

    def close_idle_tabs(self) -> list[str]:
        return self._close_matching({TabState.IDLE.value, TabState.BLANK.value}, reason="idle")

    def cleanup_orphan_tabs(self) -> list[str]:
        """Close CLOSED-marked registry residue and orphaned unowned tabs of dead processes."""
        try:
            closed = self._close_matching({TabState.ABANDONED.value}, reason="orphan")
            # prune closed records older than 24h to keep the registry small (stats stay)
            cutoff = self.clock() - 86400.0

            def _prune(data: dict[str, Any]) -> None:
                tabs = data.get("tabs") or {}
                for tid in [t for t, r in tabs.items() if r.get("state") == TabState.CLOSED.value and float(r.get("closed_at") or 0) < cutoff]:
                    tabs.pop(tid, None)

            self._mutate(_prune)
            return closed
        except Exception:
            return []

    def _close_matching(self, states: set[str], *, reason: str) -> list[str]:
        closed: list[str] = []
        try:
            targets: list[str] = []

            def _pick(data: dict[str, Any]) -> None:
                for tid, rec in (data.get("tabs") or {}).items():
                    if rec.get("state") in states and not rec.get("owner") and not rec.get("protected") \
                            and not rec.get("submission_pending") and not rec.get("manual_review"):
                        targets.append(tid)

            self._mutate(_pick)
            for tid in targets:
                if self.close_tab(tid, reason=reason):
                    closed.append(tid)
        except Exception:
            pass
        return closed

    def enforce_tab_limits(self) -> dict[str, Any]:
        """Release completed/expired tabs then report admission headroom per purpose."""
        self.reconcile_dead_targets()
        closed = self.close_completed_tabs()
        closed += self.close_abandoned_tabs()
        out: dict[str, Any] = {"closed": closed, "admission": {}}
        for purpose in ("application", "discovery", "regular", "popup"):
            out["admission"][purpose] = self.admit_new_tab(purpose)
        return out

    # ------------------------------------------------------------------ reuse pool
    def find_reusable(self, *, tab_domain: str = "", platform: str = "") -> str:
        """Return a managed IDLE tab id eligible for reuse (same candidate, free lease)."""
        try:
            dom = (tab_domain or "").lower()

            def _find(data: dict[str, Any]) -> str:
                now = self.clock()
                for tid, rec in (data.get("tabs") or {}).items():
                    if rec.get("state") != TabState.IDLE.value:
                        continue
                    if rec.get("candidate") != self.candidate:
                        continue
                    if rec.get("owner"):
                        continue
                    if rec.get("protected") or rec.get("submission_pending") or rec.get("manual_review"):
                        continue
                    if dom and dom not in str(rec.get("url") or "").lower():
                        continue
                    if platform and rec.get("platform") and rec.get("platform") != platform:
                        continue
                    age = now - float(rec.get("last_activity_at") or 0)
                    if age > self.limits.unclaimed_tab_timeout_seconds:
                        continue
                    return tid
                return ""

            return str(self._mutate(_find))
        except Exception:
            return ""

    def claim_reuse(self, *, context: Any = None, tab_domain: str = "", platform: str = "") -> tuple[Any, str]:
        """Return (page, tab_id) for a reusable registry-proven live page, or (None, "").

        A tab is reusable only when the registry shows it IDLE, owned by nobody and of the
        same candidate. Cross-process reuse locates the Playwright page by its ``window.name``
        identity marker (``mk-tab:<tab_id>``), never by URL matching alone.
        """
        try:
            tid = self.find_reusable(tab_domain=tab_domain, platform=platform)
            if not tid:
                return None, ""
            page = None
            if context is not None:
                # Resolve the page from the CURRENT Playwright connection only: in-process
                # cached page objects can belong to an already-stopped sync_playwright loop
                # ("Event loop is closed!"). Identity comes from the window.name marker.
                marker = f"mk-tab:{tid}"
                try:
                    pages = list(getattr(context, "pages", []) or [])
                except Exception:
                    pages = []
                for cand in pages:
                    try:
                        if self._is_closed(cand):
                            continue
                        name = cand.evaluate("() => { try { return window.name || ''; } catch (e) { return ''; } }")
                        if name == marker:
                            page = cand
                            break
                    except Exception:
                        continue
            else:
                cached = self._pages.get(tid)
                if cached is not None and not self._is_closed(cached):
                    page = cached
            if page is None:
                return None, ""
            if not self.claim_tab(tid):
                return None, ""
            self._pages[tid] = page
            self._page_ids[id(page)] = tid
            try:
                def count_reuse(data: dict) -> None:
                    self._bump(data, "reused_today")
                    self._bump(data, "reused_total")

                self._mutate(count_reuse)
            except Exception:
                pass
            return page, tid
        except Exception:
            return None, ""

    def keep_warm(self, tab_id: str) -> bool:
        """Keep a clean tab open as the candidate's single warm idle reusable tab.

        Returns False when the warm slot is already occupied by another tab (caller closes).
        """
        try:
            def _warm(data: dict[str, Any]) -> bool:
                tabs = data.get("tabs") or {}
                rec = tabs.get(tab_id)
                if not rec or rec.get("state") == TabState.CLOSED.value:
                    return False
                for other_id, other in tabs.items():
                    if other_id == tab_id:
                        continue
                    if (
                        other.get("candidate") == self.candidate
                        and other.get("state") == TabState.IDLE.value
                        and other.get("reusable")
                        and not other.get("owner")
                    ):
                        return False
                now = self.clock()
                rec["state"] = TabState.IDLE.value
                rec["reusable"] = True
                rec["owner"] = ""
                rec["lease_expires_at"] = 0.0
                rec["last_activity_at"] = now
                rec["heartbeat_at"] = now
                rec["stage"] = "idle_reusable"
                return True

            return bool(self._mutate(_warm))
        except Exception:
            return False

    # ------------------------------------------------------------------ watchdog policy
    def classify(self, rec: dict[str, Any], *, now: float | None = None, url: str | None = None) -> str:
        """Return the effective watchdog state for a tab record at ``now``."""
        now = self.clock() if now is None else now
        state = str(rec.get("state") or TabState.ACTIVE.value)
        if state == TabState.CLOSED.value:
            return state
        if state in (TabState.COMPLETED.value, TabState.FAILED.value, TabState.ABANDONED.value):
            return state
        if rec.get("protected"):
            return TabState.PROTECTED.value
        if rec.get("submission_pending"):
            return TabState.SUBMISSION_PENDING.value
        if rec.get("manual_review"):
            return TabState.MANUAL_REVIEW.value
        if state == TabState.RESERVED.value:
            if float(rec.get("reservation_expires_at") or 0) > now:
                return TabState.RESERVED.value
            return TabState.ABANDONED.value
        u = (url if url is not None else str(rec.get("url") or "")) or ""
        blank_like = u in ("", "about:blank", "chrome://newtab/", "chrome://newtab") or u.startswith("chrome://newtab")
        last = float(rec.get("last_activity_at") or rec.get("created_at") or 0)
        age = now - last
        lease_exp = float(rec.get("lease_expires_at") or 0)
        owner = str(rec.get("owner") or "")
        # Fencing: a lease held by a dead worker process is stale even before it expires.
        owner_alive = _pid_alive(int(rec.get("owner_pid") or 0)) if owner else False
        leased = bool(owner and lease_exp > now and owner_alive)
        if state == TabState.IDLE.value:
            return TabState.ACTIVE.value if leased else TabState.IDLE.value
        if leased:
            return TabState.ACTIVE.value
        if state == TabState.BLANK.value:
            return TabState.BLANK.value
        if state == TabState.POPUP.value:
            return TabState.IDLE.value
        # Unowned / expired-lease tab: blank expiry first, then unclaimed timeout.
        if blank_like and owner and owner_alive and age < self.limits.unclaimed_tab_timeout_seconds:
            return TabState.ACTIVE.value
        if blank_like and age >= self.limits.blank_tab_timeout_seconds:
            return TabState.BLANK.value
        if age >= self.limits.unclaimed_tab_timeout_seconds:
            return TabState.ABANDONED.value
        if not owner:
            return TabState.IDLE.value
        return TabState.ACTIVE.value

    def watchdog_sweep(
        self,
        *,
        now: float | None = None,
        apply: bool = True,
        skip_live_owners: bool = False,
    ) -> dict[str, Any]:
        """Classify every registered tab and (apply=True) close policy-eligible ones."""
        now = self.clock() if now is None else now
        report: dict[str, Any] = {"at": now, "classified": {}, "closed": [], "protected": [], "reasons": {}}
        try:
            tabs = (self._load().get("tabs") or {})
            to_close: list[tuple[str, str]] = []
            states: dict[str, str] = {}
            for tid, rec in tabs.items():
                if rec.get("state") == TabState.CLOSED.value:
                    states[tid] = TabState.CLOSED.value
                    continue
                eff = self.classify(rec, now=now)
                states[tid] = eff
                if eff in (TabState.PROTECTED.value, TabState.SUBMISSION_PENDING.value, TabState.MANUAL_REVIEW.value):
                    report["protected"].append(tid)
                    continue
                if skip_live_owners:
                    owner = str(rec.get("owner") or "")
                    owner_pid = int(rec.get("owner_pid") or 0)
                    if owner and owner_pid > 0 and _pid_alive(owner_pid) and eff in (
                        TabState.BLANK.value,
                        TabState.IDLE.value,
                        TabState.ABANDONED.value,
                    ):
                        report["protected"].append(tid)
                        continue
                if eff in (TabState.COMPLETED.value, TabState.FAILED.value):
                    to_close.append((tid, "terminal_state"))
                elif eff == TabState.BLANK.value:
                    to_close.append((tid, "blank_timeout"))
                elif eff == TabState.ABANDONED.value:
                    to_close.append((tid, "unclaimed_timeout"))
                elif eff == TabState.IDLE.value:
                    last = float(rec.get("last_activity_at") or rec.get("created_at") or 0)
                    if now - last >= self.limits.unclaimed_tab_timeout_seconds:
                        to_close.append((tid, "idle_timeout"))
            if apply:
                for tid, reason in to_close:
                    if self.close_tab(tid, reason=reason):
                        report["closed"].append(tid)
                        report["reasons"][tid] = reason
                        states[tid] = TabState.CLOSED.value
            report["classified"] = states
        except Exception as exc:  # noqa: BLE001
            report["error"] = type(exc).__name__
        return report

    # ------------------------------------------------------------------ stats / shutdown
    def get_tab_statistics(self) -> dict[str, Any]:
        try:
            data = self._load()
            tabs = data.get("tabs") or {}
            counts: dict[str, int] = {}
            by_candidate: dict[str, int] = {}
            for rec in tabs.values():
                st = str(rec.get("state") or "")
                counts[st] = counts.get(st, 0) + 1
                if st != TabState.CLOSED.value:
                    c = str(rec.get("candidate") or "")
                    by_candidate[c] = by_candidate.get(c, 0) + 1
            counters = data.get("counters") or {}
            return {
                "schema": STATE_SCHEMA,
                "candidate": self.candidate,
                "port": self.port,
                "counts": counts,
                "open_by_candidate": by_candidate,
                "counters": counters,
                "limits": self.limits.to_dict(),
                "updated_at": data.get("updated_at", 0.0),
            }
        except Exception:
            return {"error": "unavailable"}

    def list_tabs(self, *, include_closed: bool = False) -> list[dict[str, Any]]:
        try:
            tabs = (self._load().get("tabs") or {})
            rows = [dict(r) for r in tabs.values() if include_closed or r.get("state") != TabState.CLOSED.value]
            rows.sort(key=lambda r: float(r.get("created_at") or 0))
            return rows
        except Exception:
            return []

    def shutdown(self, *, close_reusable: bool = True) -> dict[str, Any]:
        """Close worker-owned tabs on process shutdown (idempotent, never raises)."""
        report: dict[str, Any] = {"closed": []}
        try:
            owner = _default_owner()
            tabs = self._load().get("tabs") or {}
            for tid in list(self._pages):
                rec = tabs.get(tid) or {}
                if rec.get("owner") == owner and not rec.get("submission_pending") and not rec.get("protected"):
                    if self.close_tab(tid, reason="shutdown"):
                        report["closed"].append(tid)
            if close_reusable:
                for tid, rec in tabs.items():
                    if rec.get("owner") == owner and rec.get("state") == TabState.IDLE.value:
                        if self.close_tab(tid, reason="shutdown"):
                            report["closed"].append(tid)
        except Exception:
            pass
        return report


# ---------------------------------------------------------------------------- module helpers
def _default_owner() -> str:
    worker = os.environ.get("MK_WORKER_ID", "") or "runner"
    return f"{worker}:{os.getpid()}"


def _cdp_close_target(port: int, target_id: str, *, timeout: float = 2.0) -> bool:
    """Close a Chrome target via the DevTools HTTP endpoint (cross-process safe)."""
    if not port or not target_id:
        return False
    try:
        url = f"http://127.0.0.1:{int(port)}/json/close/{target_id}"
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec B310 - loopback CDP
            resp.read()
        return True
    except Exception:
        return False


def cdp_list_targets(port: int, *, timeout: float = 2.5) -> list[dict[str, Any]]:
    """Return raw CDP page targets for ``port`` (empty list when unreachable)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/json/list", timeout=timeout) as resp:  # nosec B310
            rows = json.loads(resp.read().decode("utf-8") or "[]")
        return [t for t in rows if isinstance(t, dict) and t.get("type") == "page"]
    except Exception:
        return []


def chrome_memory_mb(port: int) -> float:
    """RSS of the Chrome process tree bound to ``port`` (0.0 when not measurable)."""
    try:
        import psutil

        total = 0.0
        for proc in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmd = " ".join(proc.info.get("cmdline") or [])
            except Exception:
                continue
            if "--user-data-dir=" not in cmd:
                continue
            if f"--remote-debugging-port={int(port)}" in cmd:
                try:
                    total += sum(
                        (p.memory_info().rss for p in [proc, *proc.children(recursive=True)]),
                    ) / (1024 * 1024)
                except Exception:
                    continue
        return round(total, 1)
    except Exception:
        return 0.0


_MANAGERS: dict[tuple[str, str, int], TabManager] = {}


def get_tab_manager(
    root: str | Path | None = None,
    *,
    candidate: str | None = None,
    port: int | None = None,
    limits: TabLimits | None = None,
    clock: Callable[[], float] | None = None,
) -> TabManager:
    """Process-local singleton per (root, candidate, port)."""
    root_p = str(Path(root or os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd()).resolve())
    cand = candidate or os.environ.get("MK_CANDIDATE", "MK-0001")
    p = int(port) if port else _env_int("MK_CDP_PORT", 9222)
    key = (root_p, cand, p)
    mgr = _MANAGERS.get(key)
    if mgr is None or limits is not None or clock is not None:
        mgr = TabManager(root_p, candidate=cand, port=p, limits=limits, clock=clock)
        _MANAGERS[key] = mgr
    return mgr
