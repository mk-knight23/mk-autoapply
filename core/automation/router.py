"""Unified automation router: picks the cheapest reliable engine per task and records why."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.automation.browser_config import (
    WORKFLOW_APPLICATION_PREP,
    WORKFLOW_AUTHENTICATED,
    WORKFLOW_DISCOVERY,
    WORKFLOW_SUBMISSION,
    engine_permitted,
    load_browser_config,
)
from core.automation.capabilities import (
    ENGINE_CATALOG,
    TASK_DISCOVER,
    TASK_PREPARE,
    TASK_SUBMIT,
)
from core.automation.policies import may_fallback
from core.automation.registry import EngineRegistry

DISCOVERY_PRIORITY: tuple[str, ...] = (
    "official_ats",
    "httpx",
    "scrapling",
    "crawl4ai",
    "lightpanda",
    "obscura",
    "moli",
    "firefox",
    "webkit",
    "playwright_native",
    "playwright_cdp",
    "firecrawl",
    "human_review",
)

APPLICATION_PRIORITY: tuple[str, ...] = (
    "official_api",
    "verified_driver",
    "playwright_native",
    "playwright_chromium",
    "playwright_cdp",
    "chrome_cdp",
    "firefox",
    "webkit",
    "selenium",
    "agent_browser",
    "browser_skill",
    "human_review",
)


@dataclass
class RouteDecision:
    task_kind: str
    engine: str
    reason: str
    priority_index: int = 0
    fallbacks_tried: list[str] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    irreversible: bool = False
    mode: str = ""
    workflow: str = ""
    missing_capability: str = ""
    recommended_action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_DEFAULT_CAPABILITY = {
    TASK_DISCOVER: "public_discovery",
    TASK_PREPARE: "application_preparation",
    TASK_SUBMIT: "final_submission",
}


def _host_for(url: str) -> str:
    """Hostname from a URL/domain string without importing urllib at module import cost."""
    text = str(url or "").strip().lower()
    if not text:
        return ""
    if "://" in text:
        text = text.split("://", 1)[1]
    host = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in host:
        host = host.rsplit("@", 1)[1]
    host = host.split(":", 1)[0]
    return host if "." in host else ""


def _workflow_for(task_kind: str, context: dict[str, Any]) -> str:
    explicit = str(context.get("workflow") or "").strip()
    if explicit:
        return explicit
    if task_kind == TASK_DISCOVER:
        return WORKFLOW_DISCOVERY
    if task_kind in (TASK_PREPARE, "apply"):
        return WORKFLOW_AUTHENTICATED if context.get("requires_auth") else WORKFLOW_APPLICATION_PREP
    if task_kind == TASK_SUBMIT:
        return WORKFLOW_SUBMISSION
    return WORKFLOW_DISCOVERY


class AutomationRouter:
    """Deterministic engine selection with persisted reasons and safe fallback."""

    def __init__(
        self,
        engines: EngineRegistry | None = None,
        *,
        decision_log: str | Path | None = None,
        discovery_priority: tuple[str, ...] = DISCOVERY_PRIORITY,
        application_priority: tuple[str, ...] = APPLICATION_PRIORITY,
        browser_config: dict[str, Any] | None = None,
        config_root: str | Path | None = None,
    ):
        self.engines = engines or EngineRegistry()
        self.decision_log = Path(decision_log) if decision_log else None
        self.discovery_priority = tuple(discovery_priority)
        self.application_priority = tuple(application_priority)
        self._browser_config = browser_config
        self._config_root = config_root

    def browser_config(self, context: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self._browser_config if self._browser_config is not None else load_browser_config(self._config_root)
        override = str((context or {}).get("mode") or "").strip().lower()
        if override:
            cfg = dict(cfg)
            cfg["mode"] = override
        return cfg

    def _priority(self, task_kind: str, context: dict[str, Any] | None = None) -> tuple[str, ...]:
        ctx = context or {}
        if task_kind == TASK_DISCOVER:
            base = list(self.discovery_priority)
        elif task_kind in (TASK_PREPARE, TASK_SUBMIT, "apply"):
            base = list(self.application_priority)
        else:
            base = list(self.discovery_priority)
        cfg = self.browser_config(ctx)
        # Manual mode / explicit preferences: operator-selected engines first, remainder in default order.
        prefs = (cfg.get("preferences") or {}).get(_workflow_for(task_kind, ctx)) or []
        if prefs:
            preferred = [e for e in prefs if e in base]
            base = preferred + [e for e in base if e not in preferred]
        # Per-domain preference (P2): hostname (or URL host) specific ordering.
        domain = str(ctx.get("domain") or _host_for(ctx.get("url") or "") or "")
        if domain:
            from core.automation.browser_config import domain_preference_for

            dprefs = domain_preference_for(domain, cfg)
            if dprefs:
                ordered = [e for e in dprefs if e in base]
                if ordered:
                    base = ordered + [e for e in base if e not in ordered]
        # Performance history (P2): reorder only *within* the lightweight tier by measured
        # success rate then median latency. Never crosses cost tiers, never overrides gates.
        if cfg.get("use_performance_history", True):
            base = self._history_order(base)
        return tuple(base)

    def _history_order(self, base: list[str]) -> list[str]:
        try:
            from core.automation import engine_metrics
            from core.automation.browser_config import LIGHTWEIGHT, engine_family

            slots = [i for i, e in enumerate(base) if engine_family(e) == LIGHTWEIGHT]
            if len(slots) < 2:
                return base
            stats = engine_metrics.summarize(self._config_root).get("engines", {})
            if not any(int((stats.get(base[i]) or {}).get("tasks") or 0) > 0 for i in slots):
                return base

            def sort_key(position: int) -> tuple[float, float, int]:
                m = stats.get(base[position]) or {}
                tasks = int(m.get("tasks") or 0)
                if tasks <= 0:
                    return (1, float("inf"), position)
                success_rate = float(m.get("successful") or 0) / tasks
                median = float(m.get("median_latency_ms") or 0.0)
                return (-success_rate, median, position)

            ordered_slots = sorted(slots, key=sort_key)
            out = list(base)
            for slot, source in zip(slots, ordered_slots):
                out[slot] = base[source]
            return out
        except Exception:  # noqa: BLE001 - history is advisory only
            return base

    def _allowed(self, engine: str, task_kind: str, context: dict[str, Any]) -> tuple[bool, str]:
        caps = ENGINE_CATALOG.get(engine)
        if caps is None:
            return False, "unknown_engine"
        if task_kind == TASK_DISCOVER and not caps.discovery:
            return False, "engine_not_discovery_capable"
        if task_kind in (TASK_PREPARE, TASK_SUBMIT, "apply") and not caps.application:
            return False, "engine_not_application_capable"
        if caps.requires_browser and not context.get("browser_allowed", True):
            return False, "browser_not_allowed"
        if caps.requires_external_credentials and not context.get("external_allowed", False):
            return False, "external_provider_not_allowed"
        if context.get("memory_pressure") in {"orange", "red"} and caps.requires_browser:
            return False, f"memory_pressure:{context.get('memory_pressure')}"
        if engine == "official_api" and not context.get("platform_api_available", False):
            return False, "platform_api_unavailable"
        if engine == "verified_driver" and not context.get("platform_driver_available", False):
            return False, "platform_driver_unavailable"
        if engine in {"playwright_cdp", "browser_skill"} and context.get("candidate_id") is None and context.get("require_candidate_owner", True):
            return False, "candidate_ownership_required"
        if engine == "firecrawl" and not context.get("external_allowed", False):
            return False, "external_provider_not_allowed"
        # Candidate permission (precedence 2): a candidate may forbid browser engines entirely.
        if caps.requires_browser and context.get("candidate_browser_allowed") is False:
            return False, "candidate_browser_not_allowed"
        # Operating mode / family restriction / scope (precedence 1, 3, 5, 6, 7).
        cfg = self.browser_config(context)
        workflow = _workflow_for(task_kind, context)
        permitted, why = engine_permitted(engine, cfg, workflow=workflow)
        if not permitted:
            return False, why
        status = self.engines.status(engine)
        if not status.available:
            return False, status.reason
        return True, "available"

    def route(self, task_kind: str, context: dict[str, Any] | None = None) -> RouteDecision:
        ctx = dict(context or {})
        irreversible = bool(ctx.get("irreversible") or ctx.get("after_submit_intent"))
        cfg = self.browser_config(ctx)
        priority = self._priority(task_kind, ctx)
        workflow = _workflow_for(task_kind, ctx)
        if task_kind == TASK_SUBMIT and not ctx.get("live_submission_allowed", False):
            decision = RouteDecision(
                task_kind=task_kind,
                engine="human_review",
                reason="live_submission_not_authorized",
                priority_index=priority.index("human_review") if "human_review" in priority else 0,
                context=ctx,
                irreversible=True,
                mode=str(cfg.get("mode") or ""),
                workflow=workflow,
            )
            self._log(decision)
            return decision
        tried: list[str] = []
        for idx, engine in enumerate(priority):
            ok, reason = self._allowed(engine, task_kind, ctx)
            tried.append(f"{engine}:{'ok' if ok else reason}")
            if ok:
                capability = str(ctx.get("required_capability") or _DEFAULT_CAPABILITY.get(task_kind, task_kind))
                no_engine = engine == "human_review"
                decision = RouteDecision(
                    task_kind=task_kind,
                    engine=engine,
                    reason=("NO_COMPATIBLE_ENGINE: missing_capability=" + capability + "; " if no_engine else "")
                    + "; ".join(tried),
                    priority_index=idx,
                    fallbacks_tried=tried[:-1],
                    context=ctx,
                    irreversible=irreversible,
                    mode=str(cfg.get("mode") or ""),
                    workflow=workflow,
                    missing_capability=capability if no_engine else "",
                    recommended_action=recommend_action(capability, cfg) if no_engine else "",
                )
                self._log(decision)
                return decision
        capability = str(ctx.get("required_capability") or _DEFAULT_CAPABILITY.get(task_kind, task_kind))
        decision = RouteDecision(
            task_kind=task_kind,
            engine="human_review",
            reason="NO_COMPATIBLE_ENGINE: missing_capability=" + capability + "; no_available_engine: " + "; ".join(tried),
            fallbacks_tried=tried,
            context=ctx,
            irreversible=irreversible,
            mode=str(cfg.get("mode") or ""),
            workflow=workflow,
            missing_capability=capability,
            recommended_action=recommend_action(capability, cfg),
        )
        self._log(decision)
        return decision

    def fallback(self, decision: RouteDecision, error_category: str) -> tuple[RouteDecision | None, str]:
        """Next engine after a *safe* failure; refuses restriction-evasion and post-intent switches."""
        allowed, why = may_fallback(error_category, irreversible=decision.irreversible)
        if not allowed:
            return None, why
        priority = self._priority(decision.task_kind, decision.context)
        try:
            start = priority.index(decision.engine) + 1
        except ValueError:
            start = 0
        tried = list(decision.fallbacks_tried) + [decision.engine]
        for engine in priority[start:]:
            ok, reason = self._allowed(engine, decision.task_kind, decision.context)
            tried.append(f"{engine}:{'ok' if ok else reason}")
            if ok:
                new = RouteDecision(
                    task_kind=decision.task_kind,
                    engine=engine,
                    reason=f"fallback_after:{error_category}; " + "; ".join(tried),
                    priority_index=priority.index(engine),
                    fallbacks_tried=tried[:-1],
                    context=decision.context,
                    irreversible=decision.irreversible,
                    mode=decision.mode,
                    workflow=decision.workflow,
                )
                self._log(new)
                return new, "fell_back"
        return None, "no_further_engine"

    def _log(self, decision: RouteDecision) -> None:
        if not self.decision_log:
            return
        try:
            self.decision_log.parent.mkdir(parents=True, exist_ok=True)
            safe = decision.to_dict()
            # never persist personal data from context — keep only decision keys
            safe["context"] = {k: v for k, v in decision.context.items() if k in {
                "candidate_id", "platform", "task", "memory_pressure", "browser_allowed",
                "external_allowed", "platform_driver_available", "platform_api_available",
                "live_submission_allowed", "irreversible", "mode", "workflow",
                "candidate_browser_allowed", "domain",
            }}
            with self.decision_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(safe, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass


def recommend_action(capability: str, cfg: dict[str, Any]) -> str:
    """Operator action for NO_COMPATIBLE_ENGINE (never silent, never fabricated)."""
    mode = str(cfg.get("mode") or "auto")
    if mode in {"chromium_free", "no_google_chrome", "chrome_only"}:
        return (f"switch browser mode from {mode!r} to one that permits a qualified engine for "
                f"{capability}: scripts/ops/browser_modes.py mode auto")
    if not cfg.get("allow_google_chrome", True) or not cfg.get("allow_chromium_family", True):
        return ("a browser family is disabled: scripts/ops/browser_modes.py allow-chrome on / "
                "allow-chromium on, or install a qualified lightweight engine")
    return (f"no qualified engine for {capability}: run scripts/ops/engine_admin.py list and "
            "install/qualify an engine (or switch mode with scripts/ops/browser_modes.py)")
