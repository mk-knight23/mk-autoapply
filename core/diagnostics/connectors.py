"""Read-only platform connector registry (Agent Reach-inspired modular diagnostics).

Every connector (platform ecosystem) reports: name, status, supported operations, auth
requirement, browser requirement, supported engines, health and limitations — derived from
``core.common.platform_registry.PLATFORMS`` plus the automation/provider registries. No
network calls and no configuration writes happen here.
"""

from __future__ import annotations

from typing import Any

from core import version as version_mod
from core.automation.registry import EngineRegistry
from core.common.platform_registry import CAMPAIGN_DISABLED_PLATFORMS, PLATFORMS, PRIMARY_ECOSYSTEMS
from core.discovery.providers.registry import ProviderRegistry


def _status_health(status: str) -> str:
    if status in {"live_discovery_verified", "implemented"}:
        return "implemented"
    if status in {"discovery_adapter_pending"}:
        return "pending"
    if status in {"externally_blocked", "manual_or_assisted", "directory_only"}:
        return "restricted"
    return "unknown"


def connector_rows(
    *,
    engines: EngineRegistry | None = None,
    providers: ProviderRegistry | None = None,
) -> list[dict[str, Any]]:
    engines = engines or EngineRegistry(provider_registry=providers or ProviderRegistry())
    app_version = str(getattr(version_mod, "VERSION", version_mod.__version__) if hasattr(version_mod, "__version__") else getattr(version_mod, "VERSION", ""))
    rows: list[dict[str, Any]] = []
    for key, meta in sorted(PLATFORMS.items()):
        status = str(meta.get("status") or "unknown")
        cats = list(meta.get("categories") or [])
        auth = str(meta.get("auth") or "")
        discovery = "B" in cats or "C" in cats
        application = "A" in cats or "C" in cats
        rows.append({
            "name": key,
            "display_name": str(meta.get("name") or key),
            "version": app_version,
            "status": status,
            "health": _status_health(status),
            "operations": {"discovery": discovery, "application": application},
            "auth_required": bool(auth and "none" not in auth.lower()),
            "auth_note": auth,
            "browser_required": application and "A" in cats,
            "categories": cats,
            "countries": list(meta.get("countries") or []),
            "adapter": str(meta.get("adapter") or ""),
            "supported_engines": [e for e in ("verified_driver", "playwright_cdp", "playwright_native") if engines.is_available(e)],
            "primary_ecosystem": key in PRIMARY_ECOSYSTEMS or key.startswith(tuple(p.split("_")[0] for p in PRIMARY_ECOSYSTEMS)),
            "campaign_disabled": key in CAMPAIGN_DISABLED_PLATFORMS,
            "limitations": str(meta.get("notes") or ""),
        })
    return rows


def connector_summary(rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = rows if rows is not None else connector_rows()
    by_health: dict[str, int] = {}
    for r in rows:
        by_health[r["health"]] = by_health.get(r["health"], 0) + 1
    return {"total": len(rows), "by_health": by_health, "connectors": rows}
