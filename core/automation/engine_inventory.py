"""Engine inventory: one composed, read-only view of every engine for CLI + dashboard.

Combines the centralized ``EngineRegistry`` (install/probe/qualification), static
``ENGINE_META`` (family/display name/license/limitations), the persisted browser
operating-mode config and measured execution metrics. Nothing here launches a browser.

Privacy: executable paths are reduced to the binary basename; profile directories, CDP
endpoints and candidate data are never included.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.automation import engine_metrics
from core.automation.browser_config import (
    ENGINE_META,
    WORKFLOW_APPLICATION_PREP,
    WORKFLOW_AUTHENTICATED,
    WORKFLOW_DISCOVERY,
    WORKFLOW_FORM_INSPECTION,
    WORKFLOW_RENDERING,
    WORKFLOW_SUBMISSION,
    effective_scope,
    load_browser_config,
    mode_allows_family,
)
from core.automation.registry import (
    BENCHMARK_REQUIRED_ENGINES,
    EngineRegistry,
    qualification_state,
)

_OPERATION_KEYS = (
    WORKFLOW_DISCOVERY,
    WORKFLOW_RENDERING,
    WORKFLOW_FORM_INSPECTION,
    WORKFLOW_APPLICATION_PREP,
    WORKFLOW_AUTHENTICATED,
    WORKFLOW_SUBMISSION,
)

_FULL_BROWSER_ENGINES = {
    "playwright_native", "playwright_chromium", "playwright_cdp", "chrome_cdp",
    "verified_driver", "firefox", "webkit",
}
_BROWSERLESS_DISCOVERY_ONLY = {"official_ats", "httpx", "scrapling", "crawl4ai", "official_api"}
_LIGHTWEIGHT = {"lightpanda", "obscura", "moli"}


def supported_operations(name: str, *, scope: str = "", capabilities: dict[str, Any] | None = None) -> dict[str, bool]:
    """Technical operation capability (qualification is reported separately)."""
    ops = {k: False for k in _OPERATION_KEYS}
    caps = capabilities or {}
    if name == "human_review":
        return {k: True for k in _OPERATION_KEYS}
    if name in _BROWSERLESS_DISCOVERY_ONLY or caps.get("kind") in {"api", "http", "html", "external"}:
        ops[WORKFLOW_DISCOVERY] = True
        return ops
    if name in _LIGHTWEIGHT:
        ops[WORKFLOW_DISCOVERY] = True
        ops[WORKFLOW_RENDERING] = True
        # Application capabilities stay False for lightweight engines by policy.
        return ops
    if name in _FULL_BROWSER_ENGINES or caps.get("application"):
        for key in _OPERATION_KEYS:
            ops[key] = True
        return ops
    if name == "stagehand":
        ops[WORKFLOW_FORM_INSPECTION] = True
        return ops
    return ops


def _executable_basename(name: str) -> str:
    try:
        from core.automation.engines.process_manager import resolve_engine_binary

        path = resolve_engine_binary(name)
        if path is not None:
            return Path(path).name
    except Exception:
        pass
    return ""


def engine_rows(root: str | Path | None = None, *, config: dict[str, Any] | None = None,
                registry: EngineRegistry | None = None, metrics: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    cfg = config if config is not None else load_browser_config(root)
    reg = registry or EngineRegistry(config_root=root, browser_config=cfg)
    statuses = reg.statuses()
    metrics = metrics if metrics is not None else engine_metrics.summarize(root).get("engines", {})
    names = sorted(set(ENGINE_META) | set(statuses))
    rows: list[dict[str, Any]] = []
    for name in names:
        meta = ENGINE_META.get(name)
        st = statuses.get(name)
        installed = bool(st.installed) if st is not None else (name in {"human_review"} or bool(_executable_basename(name)))
        enabled = bool(st.enabled) if st is not None else True
        cfg_entry = (cfg.get("engines") or {}).get(name) or {}
        if isinstance(cfg_entry, dict) and "enabled" in cfg_entry:
            enabled = bool(cfg_entry.get("enabled"))
        qual = st.qualification if (st is not None and st.qualification) else qualification_state(
            name, installed=installed, enabled=enabled)
        caps = (st.capabilities if st is not None else None) or {}
        family = (st.family if st is not None and st.family else (meta.family if meta else "unspecified"))
        family_ok, family_reason = mode_allows_family(family, cfg)
        m = metrics.get(name) or {}
        rows.append({
            "name": name,
            "displayName": meta.display_name if meta else name,
            "family": family,
            "kind": caps.get("kind") or (meta.kind if meta else ""),
            "license": meta.license if meta else "",
            "platforms": list(meta.platforms) if meta else [],
            "installed": installed,
            "enabled": enabled,
            "available": bool(st.available) if st is not None else False,
            "reason": (st.reason if st is not None else "")[:160],
            "qualification": qual,
            "scope": effective_scope(name, cfg) if name in (cfg.get("engines") or {}) or meta else (meta.scope if meta else ""),
            "supportedOperations": supported_operations(name, scope=effective_scope(name, cfg), capabilities=caps),
            "permittedByMode": bool(family_ok),
            "restriction": "" if family_ok else family_reason,
            "executable": _executable_basename(name),
            "limitations": (meta.limitations if meta else "")[:200],
            "tasksProcessed": int(m.get("tasks") or 0),
            "tasksSuccessful": int(m.get("successful") or 0),
            "tasksFailed": int(m.get("failed") or 0),
            "fallbackCount": int(m.get("fallbacks") or 0),
            "medianLatencyMs": float(m.get("median_latency_ms") or 0.0),
            "p95LatencyMs": float(m.get("p95_latency_ms") or 0.0),
            "lastSuccess": str(m.get("last_success") or ""),
            "lastFailure": str(m.get("last_failure") or ""),
            "lastError": str(m.get("last_error") or "")[:160],
        })
    return rows


def benchmark_required_engines() -> list[str]:
    return sorted(BENCHMARK_REQUIRED_ENGINES)


def disabled_reasons(cfg: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, entry in (cfg.get("engines") or {}).items():
        if isinstance(entry, dict) and entry.get("enabled") is False:
            out[name] = "disabled_by_config"
    meta_family = {n: m.family for n, m in ENGINE_META.items()}
    for name, fam in meta_family.items():
        ok, why = mode_allows_family(fam, cfg)
        if not ok:
            out.setdefault(name, why)
    return out
