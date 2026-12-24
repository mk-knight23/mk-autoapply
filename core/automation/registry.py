"""Automation engine registry with read-only availability probes.

Probes never launch a browser, never open a tab and never modify configuration: they only
inspect installed packages, executables and (for a running CDP endpoint) one local HTTP
``/json/version`` request with a short timeout.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import shutil
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from core.automation.capabilities import ENGINE_CATALOG

ProbeResult = tuple[bool, str]


def _pkg_installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _pkg_version(dist: str) -> str:
    try:
        return importlib.metadata.version(dist)
    except Exception:
        return ""


def probe_playwright_native() -> ProbeResult:
    if not _pkg_installed("playwright"):
        return False, "playwright_not_installed"
    return True, f"playwright {_pkg_version('playwright')}".strip()


def probe_playwright_cdp(port: int | None = None, timeout: float = 0.6) -> ProbeResult:
    if not _pkg_installed("playwright"):
        return False, "playwright_not_installed"
    resolved = int(port if port is not None else os.environ.get("MK_CDP_PORT", "9222"))
    url = f"http://127.0.0.1:{resolved}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - local loopback only
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        browser = str(payload.get("Browser") or "chrome")
        return True, f"cdp:{resolved} {browser}"
    except Exception:
        return False, f"cdp_not_running:{resolved}"


def probe_selenium() -> ProbeResult:
    if not _pkg_installed("selenium"):
        return False, "selenium_not_installed"
    return True, f"selenium {_pkg_version('selenium')}".strip()


def probe_agent_browser() -> ProbeResult:
    exe = shutil.which("agent-browser") or shutil.which("agent_browser")
    if not exe:
        return False, "cli_not_found"
    return True, exe


def probe_browser_skill() -> ProbeResult:
    exe = os.environ.get("MK_BROWSERSKILL_BIN") or shutil.which("browserskill") or shutil.which("browser-skill")
    if not exe:
        return False, "cli_not_found"
    return True, exe


BENCHMARK_REQUIRED_ENGINES: frozenset[str] = frozenset({"lightpanda", "obscura", "moli"})


def _probe_engine_binary(name: str) -> ProbeResult:
    try:
        from core.automation.engines.process_manager import resolve_engine_binary

        path = resolve_engine_binary(name)
    except Exception:
        path = None
    if path is None:
        return False, "binary_not_installed"
    return True, str(path)


def probe_lightpanda() -> ProbeResult:
    return _probe_engine_binary("lightpanda")


def probe_obscura() -> ProbeResult:
    return _probe_engine_binary("obscura")


def probe_moli() -> ProbeResult:
    return _probe_engine_binary("moli")


def engine_qualification(name: str) -> ProbeResult:
    """Routing gate for benchmark-required engines.

    An engine is routable only when explicitly enabled (``MK_ENABLE_<NAME>=1``) or recorded
    as ``promoted`` in the qualification file (``MK_ENGINE_QUALIFICATION`` or
    ``~/.mk-autoapply-eval/state/qualification.json``). Default state is ``benchmark_required``
    — installed does not mean routed.
    """
    env = os.environ.get(f"MK_ENABLE_{name.upper()}", "").strip().lower()
    if env in {"1", "true", "yes", "on"}:
        return True, "enabled_by_env"
    qual_path = os.environ.get("MK_ENGINE_QUALIFICATION") or str(
        Path.home() / ".mk-autoapply-eval" / "state" / "qualification.json"
    )
    try:
        data = json.loads(Path(qual_path).read_text(encoding="utf-8"))
        entry = data.get(name) or {}
        if isinstance(entry, dict) and entry.get("status") == "promoted":
            version = entry.get("version", "")
            return True, f"promoted:{version}".rstrip(":")
    except Exception:
        pass
    return False, "benchmark_required"


DEFAULT_PROBES: dict[str, Callable[[], ProbeResult]] = {
    "playwright_native": probe_playwright_native,
    "playwright_cdp": probe_playwright_cdp,
    "selenium": probe_selenium,
    "agent_browser": probe_agent_browser,
    "browser_skill": probe_browser_skill,
    "lightpanda": probe_lightpanda,
    "obscura": probe_obscura,
    "moli": probe_moli,
}


@dataclass
class EngineStatus:
    name: str
    installed: bool
    available: bool
    reason: str = ""
    capabilities: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "installed": self.installed,
            "available": self.available,
            "reason": self.reason,
            "capabilities": self.capabilities,
        }


class EngineRegistry:
    """Status of every automation engine; probes are injectable for tests."""

    def __init__(self, probes: dict[str, Callable[[], ProbeResult]] | None = None,
                 provider_registry: Any | None = None,
                 enabled_fn: Callable[[str], ProbeResult] | None = None):
        self._probes = dict(DEFAULT_PROBES if probes is None else probes)
        self._provider_registry = provider_registry
        self._enabled_fn = enabled_fn or engine_qualification
        self._cache: dict[str, EngineStatus] = {}

    def status(self, name: str) -> EngineStatus:
        caps = ENGINE_CATALOG.get(name)
        if caps is None:
            return EngineStatus(name=name, installed=False, available=False, reason="unknown_engine")
        if name in self._cache:
            return self._cache[name]
        if caps.kind in {"api", "http", "html", "external"} and self._provider_registry is not None:
            try:
                ok, reason = self._provider_registry.is_available(name)
            except Exception:
                ok, reason = False, "provider_error"
            status = EngineStatus(name=name, installed=True, available=ok, reason=reason, capabilities=caps.to_dict())
            self._cache[name] = status
            return status
        probe = self._probes.get(name)
        if probe is None:
            if name == "human_review":
                status = EngineStatus(name=name, installed=True, available=True, reason="always_available", capabilities=caps.to_dict())
            elif name in {"official_api", "verified_driver"}:
                status = EngineStatus(name=name, installed=True, available=True, reason="platform_specific", capabilities=caps.to_dict())
            else:
                status = EngineStatus(name=name, installed=False, available=False, reason="no_probe", capabilities=caps.to_dict())
            self._cache[name] = status
            return status
        try:
            ok, reason = probe()
        except Exception as exc:  # noqa: BLE001 - probes must never crash the router
            ok, reason = False, f"probe_error: {exc}"
        if ok and name in BENCHMARK_REQUIRED_ENGINES:
            try:
                allowed, why = self._enabled_fn(name)
            except Exception as exc:  # noqa: BLE001
                allowed, why = False, f"enabled_check_error: {exc}"
            if not allowed:
                status = EngineStatus(name=name, installed=True, available=False, reason=why, capabilities=caps.to_dict())
                self._cache[name] = status
                return status
            reason = f"{reason} ({why})"
        status = EngineStatus(name=name, installed=bool(ok), available=bool(ok), reason=reason, capabilities=caps.to_dict())
        self._cache[name] = status
        return status

    def statuses(self) -> dict[str, EngineStatus]:
        names = sorted(set(ENGINE_CATALOG) | set(self._probes))
        return {name: self.status(name) for name in names}

    def is_available(self, name: str) -> bool:
        return self.status(name).available

    def describe_all(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self.statuses().values()]

    def clear_cache(self) -> None:
        self._cache.clear()
