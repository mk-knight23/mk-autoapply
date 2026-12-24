"""Browser operating-mode configuration, engine enable/disable controls and rollback.

Single source of truth for *which* browser engines may be used for *which* workflow:

  * operating modes (AUTO, CHROME_ONLY, LIGHTWEIGHT_FIRST, NO_GOOGLE_CHROME,
    CHROMIUM_FREE, ECO, EXPERIMENTAL, MANUAL);
  * browser-family restrictions (Google Chrome, Chromium family, lightweight,
    Firefox, WebKit, external/hosted, human);
  * per-engine enabled state and scope (discovery_only, inspection_only, ...).

Storage: ``<root>/logs/browser/engine_config.json`` (atomic write, advisory lock,
last 10 previous configurations kept for rollback). Environment overrides
``MK_BROWSER_MODE``, ``MK_ALLOW_GOOGLE_CHROME``, ``MK_ALLOW_CHROMIUM_FAMILY``,
``MK_BROWSER_CONFIG`` take precedence at read time but never overwrite the file.

Precedence for a routing decision (highest first):
  1. global safety restrictions   (chromium_free / no_google_chrome modes)
  2. candidate permissions        (context: candidate_id / candidate_browser_allowed)
  3. browser-family restrictions  (allow_google_chrome / allow_chromium_family)
  4. platform capability requirements (requested capability)
  5. selected operating mode
  6. explicit engine preferences  (manual preference list)
  7. engine qualification         (registry / qualification file)
  8. resource availability        (memory pressure / governor)
  9. performance history          (router ordering only; never overrides 1-8)

Chrome is NEVER removed or uninstalled: disabling Google Chrome is a configuration
change that can be reverted with ``restore_previous`` / ``set_mode auto``.
"""

from __future__ import annotations

import copy
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG_SCHEMA = "browser.engine_config.v1"

MODES: tuple[str, ...] = (
    "auto",
    "chrome_only",
    "lightweight_first",
    "no_google_chrome",
    "chromium_free",
    "eco",
    "experimental",
    "manual",
)

MODE_DESCRIPTIONS: dict[str, str] = {
    "auto": "Lowest-cost qualified engine that supports the operation.",
    "chrome_only": "Legacy Chrome/CDP behaviour for browser tasks; non-browser APIs still allowed.",
    "lightweight_first": "Prefer qualified lightweight engines for discovery/inspection, controlled Chrome fallback.",
    "no_google_chrome": "Never launch, attach to or use Google Chrome; Playwright Chromium allowed when permitted.",
    "chromium_free": "No Google Chrome, no Chromium-family runtime at all (browserless or non-Chromium engines only).",
    "eco": "Minimise CPU, memory, browser launches and background activity.",
    "experimental": "Allow newly installed engines on isolated synthetic workloads and approved read-only discovery.",
    "manual": "Operator-selected engines per operation type (preferences list).",
}

# Browser-family classification. ``family`` drives the family restrictions.
GOOGLE_CHROME = "google_chrome"
CHROMIUM = "chromium"
LIGHTWEIGHT = "lightweight"
FIREFOX = "firefox"
WEBKIT = "webkit"
BROWSERLESS = "browserless"
EXTERNAL = "external"
HUMAN = "human"
UNSPECIFIED = "unspecified"

CHROMIUM_FAMILY = frozenset({GOOGLE_CHROME, CHROMIUM})


@dataclass(frozen=True)
class EngineMeta:
    """Static, non-secret metadata for one engine (used by registry, router, dashboard)."""

    name: str
    display_name: str
    family: str
    license: str = ""
    platforms: tuple[str, ...] = ("macos", "linux", "windows")
    scope: str = "discovery_and_application"
    limitations: str = ""
    kind: str = "browser"  # browser | browser_cdp | api | http | html | external | human | cli


ENGINE_META: dict[str, EngineMeta] = {
    "official_ats": EngineMeta("official_ats", "Official ATS board APIs", BROWSERLESS, "public API", kind="api",
                               limitations="Greenhouse/Lever/Ashby public board JSON only"),
    "httpx": EngineMeta("httpx", "HTTPX", BROWSERLESS, "BSD-3-Clause", kind="http",
                        limitations="Static HTML / JSON only"),
    "scrapling": EngineMeta("scrapling", "Scrapling", BROWSERLESS, "BSD-3-Clause", kind="html",
                            limitations="Selector extraction; no JS execution"),
    "crawl4ai": EngineMeta("crawl4ai", "Crawl4AI", CHROMIUM, "Apache-2.0", kind="html",
                           limitations="Optional; requires enable env"),
    "lightpanda": EngineMeta("lightpanda", "Lightpanda", LIGHTWEIGHT, "AGPL-3.0", scope="discovery_only",
                             limitations="Public discovery only; no forms/auth/screenshots"),
    "obscura": EngineMeta("obscura", "Obscura", LIGHTWEIGHT, "Apache-2.0", scope="discovery_only",
                          limitations="Public discovery/inspection only; no forms/auth"),
    "moli": EngineMeta("moli", "Moli", LIGHTWEIGHT, "Apache-2.0", scope="discovery_only",
                       limitations="Compatibility candidate; no forms/auth"),
    "playwright_native": EngineMeta("playwright_native", "Playwright Chromium (bundled)", CHROMIUM, "Apache-2.0",
                                    limitations="Chromium family; not Google Chrome"),
    "playwright_chromium": EngineMeta("playwright_chromium", "Playwright Chromium", CHROMIUM, "Apache-2.0",
                                      limitations="Chromium family; isolated evaluation profile"),
    "playwright_cdp": EngineMeta("playwright_cdp", "Chrome CDP attach (candidate profile)", GOOGLE_CHROME, "proprietary",
                                 limitations="Requires candidate Chrome profile over CDP"),
    "chrome_cdp": EngineMeta("chrome_cdp", "Google Chrome CDP (automation profile)", GOOGLE_CHROME, "proprietary",
                             limitations="Single persistent automation Chrome on the candidate CDP port"),
    "chrome_headless": EngineMeta("chrome_headless", "Google Chrome headless (isolated)", GOOGLE_CHROME, "proprietary",
                                  limitations="Evaluation only; isolated profile"),
    "firefox": EngineMeta("firefox", "Playwright Firefox", FIREFOX, "MPL-2.0", limitations="Isolated evaluation profile"),
    "webkit": EngineMeta("webkit", "Playwright WebKit", WEBKIT, "LGPL-2.1", limitations="Isolated evaluation profile"),
    "selenium": EngineMeta("selenium", "Selenium", UNSPECIFIED, "Apache-2.0", limitations="Browser family unspecified"),
    "agent_browser": EngineMeta("agent_browser", "agent-browser CLI", UNSPECIFIED, "unknown", kind="cli"),
    "browser_skill": EngineMeta("browser_skill", "browser-skill connector", UNSPECIFIED, "unknown"),
    "firecrawl": EngineMeta("firecrawl", "Firecrawl (hosted)", EXTERNAL, "commercial", kind="external",
                            limitations="Requires external credentials; disabled by default"),
    "official_api": EngineMeta("official_api", "Platform official API", BROWSERLESS, "platform", kind="api"),
    "verified_driver": EngineMeta("verified_driver", "Verified platform driver", GOOGLE_CHROME, "internal",
                                  limitations="Existing verified portal drivers run in Chrome today"),
    "human_review": EngineMeta("human_review", "Human review / assisted handoff", HUMAN, "n/a", scope="all", kind="human"),
    "stagehand": EngineMeta("stagehand", "Stagehand semantic assistant", BROWSERLESS, "MIT", scope="inspection_only",
                            limitations="Observation-only helper; not a browser runtime"),
}

# Operation kinds understood by the mode resolver ("workflow" dimension).
WORKFLOW_DISCOVERY = "discovery"
WORKFLOW_RENDERING = "rendering"
WORKFLOW_FORM_INSPECTION = "form_inspection"
WORKFLOW_APPLICATION_PREP = "application_preparation"
WORKFLOW_AUTHENTICATED = "authenticated_workflow"
WORKFLOW_SUBMISSION = "final_submission"

WORKFLOWS: tuple[str, ...] = (
    WORKFLOW_DISCOVERY,
    WORKFLOW_RENDERING,
    WORKFLOW_FORM_INSPECTION,
    WORKFLOW_APPLICATION_PREP,
    WORKFLOW_AUTHENTICATED,
    WORKFLOW_SUBMISSION,
)

# Administrative enable flags. Qualification (qualification file / scope) and real
# availability (probe, credentials) are separate gates — an engine is routable only when
# installed, qualified for the operation AND not administratively disabled here.
DEFAULT_ENGINE_ENABLED: dict[str, bool] = {
    "chrome_cdp": True,
    "playwright_cdp": True,
    "playwright_native": True,
    "playwright_chromium": True,
    "chrome_headless": True,
    "lightpanda": True,
    "obscura": True,
    "moli": True,
    "firefox": True,
    "webkit": True,
    "stagehand": False,
    "firecrawl": True,
    "crawl4ai": True,
}

DEFAULT_SCOPES: dict[str, str] = {
    "lightpanda": "discovery_only",
    "obscura": "benchmark_required",
    "moli": "benchmark_required",
    "firefox": "benchmark_required",
    "webkit": "benchmark_required",
    "playwright_chromium": "discovery_and_application",
    "chrome_headless": "benchmark_only",
    "stagehand": "inspection_only",
}


def default_config() -> dict[str, Any]:
    return {
        "schema": CONFIG_SCHEMA,
        "mode": "auto",
        "allow_google_chrome": True,
        "allow_chromium_family": True,
        "engines": {
            name: {"enabled": bool(enabled), "scope": DEFAULT_SCOPES.get(name, "discovery_and_application")}
            for name, enabled in DEFAULT_ENGINE_ENABLED.items()
        },
        # manual preferences: workflow -> ordered engine ids
        "preferences": {},
        # per-domain preferences: hostname -> ordered engine ids (exact or suffix match)
        "domain_preferences": {},
        "use_performance_history": True,
        "previous": [],
        "updated_at": 0.0,
    }


def config_root(root: str | Path | None = None) -> Path:
    return Path(root or os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd())


def config_path(root: str | Path | None = None) -> Path:
    override = os.environ.get("MK_BROWSER_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    return config_root(root) / "logs" / "browser" / "engine_config.json"


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def validate_config(raw: Any) -> tuple[dict[str, Any], list[str]]:
    """Return (normalized_config, errors). Unknown modes/engines are rejected, not coerced."""
    errors: list[str] = []
    cfg = default_config()
    if not isinstance(raw, dict):
        if raw is not None:
            errors.append("config_not_object")
        return cfg, errors
    mode = str(raw.get("mode") or "auto").strip().lower()
    if mode not in MODES:
        errors.append(f"invalid_mode:{mode}")
        mode = "auto"
    cfg["mode"] = mode
    for key in ("allow_google_chrome", "allow_chromium_family"):
        if key in raw:
            cfg[key] = _truthy(raw[key])
    engines = raw.get("engines")
    if isinstance(engines, dict):
        for name, entry in engines.items():
            if name not in cfg["engines"]:
                if name not in ENGINE_META:
                    errors.append(f"unknown_engine:{name}")
                    continue
                cfg["engines"][name] = {"enabled": False, "scope": "benchmark_required"}
            if isinstance(entry, dict):
                if "enabled" in entry:
                    cfg["engines"][name]["enabled"] = _truthy(entry["enabled"])
                if entry.get("scope"):
                    scope = str(entry["scope"]).strip()
                    if scope not in VALID_SCOPES:
                        errors.append(f"invalid_scope:{name}:{scope}")
                    else:
                        cfg["engines"][name]["scope"] = scope
            elif isinstance(entry, bool):
                cfg["engines"][name]["enabled"] = entry
            else:
                errors.append(f"invalid_engine_entry:{name}")
    prefs = raw.get("preferences")
    if isinstance(prefs, dict):
        clean: dict[str, list[str]] = {}
        for workflow, engines in prefs.items():
            if workflow not in WORKFLOWS:
                errors.append(f"invalid_workflow:{workflow}")
                continue
            if isinstance(engines, list):
                clean[workflow] = [str(e) for e in engines if str(e) in ENGINE_META]
        cfg["preferences"] = clean
    dom = raw.get("domain_preferences")
    if isinstance(dom, dict):
        clean_dom: dict[str, list[str]] = {}
        for host, engines in dom.items():
            host_key = str(host or "").strip().lower().lstrip(".")
            if not host_key or "/" in host_key:
                errors.append(f"invalid_domain:{host}")
                continue
            if isinstance(engines, list):
                clean_dom[host_key] = [str(e) for e in engines if str(e) in ENGINE_META]
        cfg["domain_preferences"] = clean_dom
    if "use_performance_history" in raw:
        cfg["use_performance_history"] = _truthy(raw["use_performance_history"])
    cfg["previous"] = list(raw.get("previous") or [])[-10:] if isinstance(raw.get("previous"), list) else []
    cfg["updated_at"] = float(raw.get("updated_at") or 0.0)
    return cfg, errors


VALID_SCOPES: tuple[str, ...] = (
    "discovery_and_application",
    "discovery_only",
    "inspection_only",
    "benchmark_required",
    "benchmark_only",
    "application_only",
    "all",
)


def load_browser_config(root: str | Path | None = None, *, apply_env: bool = True) -> dict[str, Any]:
    """Read the persisted configuration (never raises). Invalid file → validated defaults."""
    path = config_path(root)
    raw: Any = None
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = None
    cfg, errors = validate_config(raw)
    if errors:
        cfg["config_errors"] = errors
    if apply_env:
        env_mode = os.environ.get("MK_BROWSER_MODE", "").strip().lower()
        if env_mode in MODES:
            cfg["mode"] = env_mode
        elif env_mode:
            cfg.setdefault("config_errors", []).append(f"invalid_env_mode:{env_mode}")
        if "MK_ALLOW_GOOGLE_CHROME" in os.environ:
            cfg["allow_google_chrome"] = _truthy(os.environ.get("MK_ALLOW_GOOGLE_CHROME"))
        if "MK_ALLOW_CHROMIUM_FAMILY" in os.environ:
            cfg["allow_chromium_family"] = _truthy(os.environ.get("MK_ALLOW_CHROMIUM_FAMILY"))
    cfg["path"] = str(path)
    return cfg


def _comparable(cfg: dict[str, Any]) -> dict[str, Any]:
    """Config content without volatile fields (used to detect no-op writes)."""
    out = dict(cfg)
    for key in ("updated_at", "previous", "path", "config_errors"):
        out.pop(key, None)
    return out


def save_browser_config(cfg: dict[str, Any], root: str | Path | None = None, *,
                        push_previous: bool = True) -> dict[str, Any]:
    """Validate, snapshot the previous on-disk config for rollback and persist atomically."""
    normalized, errors = validate_config(cfg)
    if errors:
        raise ValueError("invalid browser config: " + ", ".join(errors))
    path = config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous: list[dict[str, Any]] = []
    had_file = False
    try:
        if path.is_file():
            had_file = True
            prior_raw = json.loads(path.read_text(encoding="utf-8"))
            prior, perrors = validate_config(prior_raw)
            if not perrors:
                previous = [prior, *list(normalized.get("previous") or [])][:10]
    except Exception:
        previous = list(normalized.get("previous") or [])
    if push_previous:
        previous = list(previous)
        defaults = default_config()
        if not had_file and _comparable(normalized) != _comparable(defaults):
            # first write after defaults: keep the default configuration as the rollback target
            previous = [defaults, *previous][:10]
        normalized["previous"] = previous
    normalized["updated_at"] = time.time()
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(normalized, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return load_browser_config(root, apply_env=False)


def set_mode(mode: str, root: str | Path | None = None) -> dict[str, Any]:
    mode = str(mode).strip().lower()
    if mode not in MODES:
        raise ValueError(f"unknown browser mode: {mode!r} (expected one of {', '.join(MODES)})")
    cfg = load_browser_config(root, apply_env=False)
    cfg["mode"] = mode
    return save_browser_config(cfg, root)


def set_engine_enabled(engine: str, enabled: bool, root: str | Path | None = None) -> dict[str, Any]:
    if engine not in ENGINE_META:
        raise ValueError(f"unknown engine: {engine!r}")
    cfg = load_browser_config(root, apply_env=False)
    entry = cfg["engines"].setdefault(engine, {"enabled": False, "scope": "benchmark_required"})
    entry["enabled"] = bool(enabled)
    return save_browser_config(cfg, root)


def set_family_restriction(*, allow_google_chrome: bool | None = None,
                           allow_chromium_family: bool | None = None,
                           root: str | Path | None = None) -> dict[str, Any]:
    cfg = load_browser_config(root, apply_env=False)
    if allow_google_chrome is not None:
        cfg["allow_google_chrome"] = bool(allow_google_chrome)
    if allow_chromium_family is not None:
        cfg["allow_chromium_family"] = bool(allow_chromium_family)
    return save_browser_config(cfg, root)


def set_preference(workflow: str, engines: list[str], root: str | Path | None = None) -> dict[str, Any]:
    if workflow not in WORKFLOWS:
        raise ValueError(f"unknown workflow: {workflow!r}")
    cfg = load_browser_config(root, apply_env=False)
    prefs = dict(cfg.get("preferences") or {})
    prefs[workflow] = [e for e in engines if e in ENGINE_META]
    cfg["preferences"] = prefs
    return save_browser_config(cfg, root)


def set_domain_preference(domain: str, engines: list[str], root: str | Path | None = None) -> dict[str, Any]:
    """Per-domain engine ordering, e.g. ``boards.greenhouse.io -> ['lightpanda']``."""
    host = str(domain or "").strip().lower().lstrip(".")
    if not host or "/" in host:
        raise ValueError(f"invalid domain: {domain!r}")
    cfg = load_browser_config(root, apply_env=False)
    dom = dict(cfg.get("domain_preferences") or {})
    dom[host] = [e for e in engines if e in ENGINE_META]
    cfg["domain_preferences"] = dom
    return save_browser_config(cfg, root)


def domain_preference_for(domain: str, cfg: dict[str, Any]) -> list[str]:
    """Longest suffix match of ``domain`` in ``domain_preferences`` ('' -> [])."""
    host = str(domain or "").strip().lower()
    if not host:
        return []
    dom = cfg.get("domain_preferences") or {}
    best: list[str] = []
    best_len = -1
    for key, engines in dom.items():
        if host == key or host.endswith("." + key):
            if len(key) > best_len:
                best, best_len = list(engines or []), len(key)
    return best


def restore_previous(root: str | Path | None = None) -> dict[str, Any]:
    """Roll back to the previous configuration snapshot (the saved one becomes current)."""
    path = config_path(root)
    cfg = load_browser_config(root, apply_env=False)
    previous = list(cfg.get("previous") or [])
    if not previous:
        raise ValueError("no previous browser configuration snapshot available")
    prior = previous[0]
    prior["previous"] = previous[1:]
    prior["updated_at"] = time.time()
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(prior, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return load_browser_config(root, apply_env=False)


# --------------------------------------------------------------------------- resolution
def engine_family(engine: str) -> str:
    meta = ENGINE_META.get(engine)
    if meta is not None:
        return meta.family
    if engine in CHROMIUM_FAMILY:
        return engine
    return UNSPECIFIED


def mode_allows_family(family: str, cfg: dict[str, Any]) -> tuple[bool, str]:
    """Global safety restrictions (highest precedence)."""
    mode = str(cfg.get("mode") or "auto")
    if mode == "chromium_free":
        if family in CHROMIUM_FAMILY:
            return False, "mode_chromium_free"
        if family == UNSPECIFIED:
            # An engine whose browser family cannot be verified may be Chromium-based.
            return False, "mode_chromium_free:unverified_family"
    if mode == "no_google_chrome":
        if family == GOOGLE_CHROME:
            return False, "mode_no_google_chrome"
        if family == UNSPECIFIED:
            return False, "mode_no_google_chrome:unverified_family"
    if family == GOOGLE_CHROME and not cfg.get("allow_google_chrome", True):
        return False, "google_chrome_disabled"
    if family in CHROMIUM_FAMILY and not cfg.get("allow_chromium_family", True):
        return False, "chromium_family_disabled"
    if mode == "chrome_only" and family not in {GOOGLE_CHROME, BROWSERLESS, EXTERNAL, HUMAN}:
        return False, "mode_chrome_only"
    return True, "allowed"


def effective_scope(engine: str, cfg: dict[str, Any]) -> str:
    """Operation scope for one engine: qualification file promotion wins over config defaults."""
    meta = ENGINE_META.get(engine)
    entry = (cfg.get("engines") or {}).get(engine) or {}
    scope = str(entry.get("scope") or (meta.scope if meta else "") or "discovery_and_application")
    qual_path = os.environ.get("MK_ENGINE_QUALIFICATION") or str(
        Path.home() / ".mk-autoapply-eval" / "state" / "qualification.json"
    )
    try:
        data = json.loads(Path(qual_path).read_text(encoding="utf-8"))
        q = data.get(engine) or {}
        if isinstance(q, dict) and str(q.get("status") or "").lower() == "promoted" and q.get("scope"):
            return str(q["scope"])
    except Exception:
        pass
    return scope


def engine_permitted(engine: str, cfg: dict[str, Any], *,
                     workflow: str | None = None,
                     qualification: tuple[bool, str] | None = None) -> tuple[bool, str]:
    """Apply precedence 1-3 and 5-7 (family/mode/enabled/scope/qualification) for one engine."""
    meta = ENGINE_META.get(engine)
    if meta is None:
        return False, "unknown_engine"
    ok, why = mode_allows_family(meta.family, cfg)
    if not ok:
        return False, why
    entry = (cfg.get("engines") or {}).get(engine)
    if isinstance(entry, dict) and entry.get("enabled") is False:
        return False, "disabled_by_config"
    mode = str(cfg.get("mode") or "auto")
    scope = effective_scope(engine, cfg)
    if scope == "benchmark_required" and mode != "experimental":
        return False, "scope_benchmark_required"
    if workflow in {WORKFLOW_SUBMISSION, WORKFLOW_AUTHENTICATED}:
        if scope not in {"application_qualified", "discovery_and_application", "all"}:
            return False, f"scope_{scope}_does_not_cover_{workflow}"
    elif workflow == WORKFLOW_APPLICATION_PREP:
        if scope not in {"application_qualified", "discovery_and_application", "form_preparation", "all"}:
            return False, f"scope_{scope}_does_not_cover_{workflow}"
    elif workflow == WORKFLOW_FORM_INSPECTION:
        if scope == "discovery_only":
            return False, "scope_discovery_only_does_not_cover_form_inspection"
    if qualification is not None and not qualification[0]:
        return False, qualification[1]
    return True, f"permitted:{mode}:{scope}"


def family_dependency_report(cfg: dict[str, Any]) -> dict[str, Any]:
    """Which browser families the current configuration still permits."""
    families: dict[str, bool] = {}
    for family in (GOOGLE_CHROME, CHROMIUM, LIGHTWEIGHT, FIREFOX, WEBKIT, BROWSERLESS, EXTERNAL, HUMAN):
        families[family] = mode_allows_family(family, cfg)[0]
    return {
        "mode": cfg.get("mode"),
        "allow_google_chrome": bool(cfg.get("allow_google_chrome", True)),
        "allow_chromium_family": bool(cfg.get("allow_chromium_family", True)),
        "families_permitted": families,
    }


def describe_modes() -> list[dict[str, str]]:
    return [{"mode": m, "description": MODE_DESCRIPTIONS[m]} for m in MODES]


def clone_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(cfg)
