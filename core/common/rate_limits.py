"""Cross-platform rate-limit / account-cap guard with persistent exponential cooldowns.

Long-run ledger analysis (85,769 rows, Dec 2026) shows the same platform-limit events
recurring and being retried as ordinary failures:

* ``wellfound`` — ``GraphQL errors during CreateJobApplication: Sorry, you've reached
  the maximum number of active applications.`` (1,143 failed + 46 skipped rows). The
  account is capped (~272 active applications); retrying produced a failure loop
  instead of backing off until the cap clears.
* ``ats`` / ``ziprecruiter`` / ``glassdoor`` / ``simplyhired`` — ``429``, ``rate
  limit``, Cloudflare challenge pages (``challenge``, ``too many requests``).
* ``wellfound`` — ``GraphQL HTTP 403 ... security check``.

Before this module only Indeed had a cooldown (``scripts/run.py::_run_in``).  This
module centralises that behaviour for **every** platform:

* ``classify_limit_reason(text)`` maps a recorded reason to a limit kind;
* ``observe_result(platform, status, reason)`` (called from ``log_application``) records
  an event and sets/extends a persistent per-platform cooldown with capped exponential
  backoff (state file: ``logs/platform_limits.json`` or ``$MK_LIMITS_STATE``);
* ``active_cooldown(platform)`` / ``filter_platforms(platforms)`` let a runner skip a
  platform until the cooldown expires — the supervisor's worker simply exits fast with
  no browser work while the cooldown is active;
* ``backoff_delay(attempt)`` provides jittered exponential backoff for retry loops.

Design follows the api-rate-limit-handler skill: respect upstream hints where present,
cap the backoff, add full jitter, never retry a terminal 4xx, and bound the total wait.
"""

from __future__ import annotations

import json
import os
import sys
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

#: Default state file (relative to the runtime root, i.e. the cwd of scripts/run.py).
DEFAULT_STATE_PATH = "logs/platform_limits.json"
ENV_STATE_PATH = "MK_LIMITS_STATE"

#: kind -> (pattern, base cooldown seconds, cap seconds, trigger threshold within window)
#: A cooldown is triggered immediately for rate_limited / account_cap /
#: security_challenge; per-job "captcha" reports only escalate after ``threshold``
#: events inside ``window`` seconds (a single captcha listing is not a platform block).
RULES: tuple[tuple[str, re.Pattern[str], float, float, int, float], ...] = (
    (
        "account_cap",
        re.compile(
            r"maximum number of active applications|active[_ -]?app(?:lication)?[_ -]?(?:cap|limit)"
            r"|account[_ -]?(?:cap|limit)|application cap reached",
            re.I,
        ),
        6 * 3600,
        24 * 3600,
        1,
        0.0,
    ),
    (
        "rate_limited",
        re.compile(
            r"too many requests|\brate[-_ ]?limit(?:ed|ing)?\b|you have been rate limited"
            r"|http[ :]*429\b|\b429 too many|slow down|try again later|quota exceeded",
            re.I,
        ),
        10 * 60,
        6 * 3600,
        1,
        0.0,
    ),
    (
        "security_challenge",
        re.compile(
            r"security check|verify (?:that )?you are (?:a )?human|unusual activity"
            r"|challenge required|cloudflare|just a moment",
            re.I,
        ),
        30 * 60,
        4 * 3600,
        1,
        0.0,
    ),
    (
        "captcha",
        re.compile(r"captcha|are you a robot|recaptcha|hcaptcha", re.I),
        10 * 60,
        2 * 3600,
        3,
        15 * 60,
    ),
)

#: Two events for the same platform inside this window are treated as one burst and do
#: not escalate the backoff (the same outage is usually reported by every remaining job).
BURST_WINDOW_SEC = 60.0

#: Attempts older than this decay back to attempt 1 (a clean run resets history).
ATTEMPT_DECAY_SEC = 12 * 3600

#: Statuses whose reasons are inspected.  ``submitted`` clears any cooldown.
OBSERVED_STATUSES = {"failed", "blocked", "skipped"}

_ALL_KINDS = {r[0]: r for r in RULES}
# Precedence when several kinds match the same reason (most severe first).
_KIND_ORDER = ("account_cap", "rate_limited", "security_challenge", "captcha")


def state_path(path: str | Path | None = None) -> Path:
    """Resolve the cooldown state file (explicit path > env var > default)."""
    if path:
        return Path(path)
    env = os.environ.get(ENV_STATE_PATH, "").strip()
    if env:
        return Path(env)
    return Path(DEFAULT_STATE_PATH)


def classify_limit_reason(reason: str | None) -> str | None:
    """Return the limit kind for a failure/skip reason string, or ``None``."""
    text = str(reason or "").strip()
    if not text:
        return None
    for kind in _KIND_ORDER:
        _k, pat, _base, _cap, _thr, _win = _ALL_KINDS[kind]
        if pat.search(text):
            return kind
    return None


def backoff_delay(attempt: int, *, base: float = 2.0, cap: float = 60.0, jitter: float = 0.3) -> float:
    """Capped exponential backoff with jitter (full-jitter style), for retry loops."""
    attempt = max(0, int(attempt))
    ceiling = min(float(cap), float(base) * (2 ** min(attempt, 16)))
    if jitter <= 0:
        return ceiling
    return max(0.0, ceiling * (1.0 - float(jitter)) + random.uniform(0, ceiling * float(jitter)))


def _empty_state() -> dict[str, Any]:
    return {"version": 1, "platforms": {}}


def _load(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if raw.strip() else _empty_state()
        if not isinstance(data, dict):
            return _empty_state()
        data.setdefault("platforms", {})
        if not isinstance(data["platforms"], dict):
            return _empty_state()
        return data
    except Exception:
        return _empty_state()


def _save(path: Path, data: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    except Exception:
        pass


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone().isoformat(timespec="seconds")


def _fmt(sec: float) -> str:
    sec = max(0, int(sec))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
    if sec >= 60:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec}s"


def record_limit(
    platform: str,
    kind: str,
    *,
    path: str | Path | None = None,
    now: float | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Record a limit event for ``platform`` and return the resulting cooldown entry.

    Escalates exponentially per consecutive attempt (``base * 2**(attempts-1)``, capped
    at the kind's cap) and suppresses burst inflation for events inside
    ``BURST_WINDOW_SEC`` of the previous one.
    """
    platform = str(platform or "").strip().lower() or "unknown"
    if kind not in _ALL_KINDS:
        raise ValueError(f"unknown limit kind {kind!r}")
    from core.common.filelock import locked_path

    _k, _pat, base, cap, _thr, _win = _ALL_KINDS[kind]
    now = time.time() if now is None else float(now)
    p = state_path(path)
    with locked_path(p):
        data = _load(p)
        entry = data["platforms"].get(platform) or {}
        last = float(entry.get("updated_at") or 0)
        attempts = int(entry.get("attempts") or 0)

        # Burst suppression: the same outage reported by every queued job counts once.
        # Only applies while a cooldown is actually active — a captcha burst that has not
        # yet crossed its threshold must still be able to start a cooldown.
        if (
            entry.get("kind") == kind
            and last
            and (now - last) < BURST_WINDOW_SEC
            and float(entry.get("until") or 0) > now
        ):
            entry.setdefault("events", []).append(round(now, 1))
            entry["events"] = entry["events"][-20:]
            entry["last_reason"] = (reason or entry.get("last_reason") or "")[:160]
            data["platforms"][platform] = entry
            _save(p, data)
            return dict(entry)

        if last and (now - last) > ATTEMPT_DECAY_SEC:
            attempts = 0
        attempts += 1
        until = now + min(cap, base * (2 ** min(attempts - 1, 8)))
        entry = {
            "kind": kind,
            "attempts": attempts,
            "until": until,
            "updated_at": now,
            "last_reason": (reason or "")[:160],
            "events": [round(now, 1)],
        }
        data["platforms"][platform] = entry
        _save(p, data)
        return dict(entry)


def observe_result(
    platform: str,
    status: str,
    reason: str = "",
    *,
    path: str | Path | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Hook for every recorded application result.

    * ``submitted`` → clears any cooldown for the platform (successful traffic);
    * ``failed`` / ``blocked`` / ``skipped`` with a limit-like reason → records (or
      extends) a cooldown; per-job ``captcha`` needs ``threshold`` events within the
      rule window before cooldown starts.
    Returns the active cooldown entry if one was recorded/extended, else ``None``.
    """
    platform = str(platform or "").strip().lower()
    status = str(status or "").strip().lower()
    if not platform:
        return None
    if status == "submitted":
        clear_limit(platform, path=path)
        return None
    if status not in OBSERVED_STATUSES:
        return None
    kind = classify_limit_reason(reason)
    if not kind:
        return None
    _k, _pat, _base, _cap, threshold, window = _ALL_KINDS[kind]
    now = time.time() if now is None else float(now)
    if threshold > 1:
        p = state_path(path)
        data = _load(p)
        entry = data["platforms"].get(platform) or {}
        events = [float(t) for t in (entry.get("events") or []) if now - float(t) <= window]
        events.append(now)
        if len(events) < threshold or window <= 0:
            entry.update({"kind": kind, "events": events[-20:], "updated_at": now,
                          "last_reason": (reason or "")[:160]})
            entry.setdefault("attempts", 0)
            entry.setdefault("until", 0.0)
            data["platforms"][platform] = entry
            _save(p, data)
            return None
    return record_limit(platform, kind, path=path, now=now, reason=reason)


def active_cooldown(
    platform: str,
    *,
    path: str | Path | None = None,
    now: float | None = None,
) -> dict[str, Any] | None:
    """Return ``{kind, remaining, until, until_iso, attempts, last_reason}`` if active."""
    platform = str(platform or "").strip().lower()
    now = time.time() if now is None else float(now)
    data = _load(state_path(path))
    entry = (data.get("platforms") or {}).get(platform)
    if not entry:
        return None
    until = float(entry.get("until") or 0)
    if until <= now:
        return None
    return {
        "platform": platform,
        "kind": entry.get("kind"),
        "attempts": int(entry.get("attempts") or 0),
        "until": until,
        "until_iso": _iso(until),
        "remaining": until - now,
        "last_reason": entry.get("last_reason", ""),
    }


def clear_limit(platform: str, *, path: str | Path | None = None) -> None:
    platform = str(platform or "").strip().lower()
    p = state_path(path)
    data = _load(p)
    if platform in (data.get("platforms") or {}):
        data["platforms"].pop(platform, None)
        _save(p, data)


def filter_platforms(
    platforms: Iterable[str],
    *,
    path: str | Path | None = None,
    now: float | None = None,
) -> tuple[list[str], dict[str, dict[str, Any]]]:
    """Split ``platforms`` into (allowed, {blocked: cooldown-entry})."""
    allowed: list[str] = []
    blocked: dict[str, dict[str, Any]] = {}
    for name in platforms:
        info = active_cooldown(name, path=path, now=now)
        if info:
            blocked[name] = info
        else:
            allowed.append(name)
    return allowed, blocked


def gate_and_report(platforms: Iterable[str], *, path: str | Path | None = None) -> list[str]:
    """Filter cooled-down platforms and print one line per skipped platform.

    Returns the allowed platform list (empty when every requested platform is cooling).
    """
    allowed, blocked = filter_platforms(platforms, path=path)
    for name, info in blocked.items():
        print(health_line(name, info), "— skipping platform", flush=True)
    if not allowed:
        print("All selected platforms are in cooldown — nothing to run.", flush=True)
    return allowed


def health_line(
    platform: str,
    entry: dict[str, Any],
) -> str:
    """Human-readable line for runner logs."""
    return (
        f"[cooldown] {platform}: {entry.get('kind')} — {_fmt(entry.get('remaining', 0))} "
        f"remaining (until {entry.get('until_iso')}, attempt {entry.get('attempts')})"
    )


def _main(argv: list[str]) -> int:  # pragma: no cover - tiny operator CLI
    import argparse

    ap = argparse.ArgumentParser(description="Show/clear platform cooldowns")
    ap.add_argument("action", nargs="?", default="status", choices=["status", "clear"])
    ap.add_argument("platform", nargs="?")
    args = ap.parse_args(argv)
    if args.action == "clear" and args.platform:
        clear_limit(args.platform)
        print(f"cleared {args.platform}")
        return 0
    data = _load(state_path())
    now = time.time()
    active = 0
    for name, entry in sorted((data.get("platforms") or {}).items()):
        until = float(entry.get("until") or 0)
        rem = until - now
        if rem > 0:
            active += 1
            print(health_line(name, active_cooldown(name) or {}))
        else:
            print(f"{name}: no active cooldown (last kind={entry.get('kind')} attempts={entry.get('attempts')})")
    if not data.get("platforms"):
        print("no limit events recorded")
    return 0 if active >= 0 else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_main(sys.argv[1:]))
