"""Browser-engine implementations and factory.

Engines are created by name; a missing binary raises ``FileNotFoundError`` and callers treat
that as "engine unavailable" (the application never depends on a lightweight engine).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.automation.engines.base import (
    JOB_CARDS_JS,
    BrowserEngine,
    CapabilityError,
    EngineCapability,
    PageSnapshot,
)
from core.automation.engines.process_manager import (
    BrowserProcessManager,
    ManagedProcess,
    engine_dir,
    resolve_engine_binary,
)

__all__ = [
    "BrowserEngine",
    "CapabilityError",
    "EngineCapability",
    "PageSnapshot",
    "JOB_CARDS_JS",
    "BrowserProcessManager",
    "ManagedProcess",
    "engine_dir",
    "resolve_engine_binary",
    "available_engines",
    "create_engine",
]


def available_engines() -> dict[str, str | None]:
    """Map engine name -> binary path (None when not installed)."""
    out: dict[str, str | None] = {}
    for name in ("lightpanda", "obscura", "moli"):
        path = resolve_engine_binary(name)
        out[name] = str(path) if path else None
    try:
        from core.automation.engines.chrome import find_chrome

        chrome = find_chrome()
        out["chrome_headless"] = str(chrome) if chrome else None
    except Exception:
        out["chrome_headless"] = None
    return out


def create_engine(name: str, **kwargs: Any) -> BrowserEngine:
    """Create an engine instance by name. Raises FileNotFoundError for missing binaries."""
    if name == "lightpanda":
        from core.automation.engines.lightpanda import LightpandaEngine

        return LightpandaEngine(**kwargs)
    if name == "obscura":
        from core.automation.engines.obscura import ObscuraEngine

        return ObscuraEngine(**kwargs)
    if name == "moli":
        from core.automation.engines.moli import MoliEngine

        return MoliEngine(**kwargs)
    if name == "chrome_headless":
        from core.automation.engines.chrome import ChromeHeadlessEngine

        return ChromeHeadlessEngine(**kwargs)
    raise ValueError(f"unknown engine: {name}")
