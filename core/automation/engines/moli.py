"""Moli engine adapter (lightweight Rust browser runtime: CDP + WebDriver Classic/BiDi).

Pinned upstream release: lexmount/moli v1.1.35 (aarch64-apple-darwin), Apache-2.0.
Installed under ``~/.mk-autoapply-eval/engines/moli``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.automation.engines.base import EngineCapability
from core.automation.engines.cdp_engine import CdpBrowserEngine
from core.automation.engines.process_manager import BrowserProcessManager, resolve_engine_binary

VERSION = "1.1.35"

MOLI_CAPABILITY = EngineCapability(
    engine="moli",
    version=VERSION,
    supports_javascript=True,
    supports_cdp=True,
    supports_browser_contexts=True,
    supports_persistent_profiles=False,
    supports_cookies=True,
    supports_local_storage=False,
    supports_indexeddb=False,
    supports_iframes=True,
    supports_shadow_dom=False,
    supports_network_events=False,
    supports_parallel_pages=True,
    supports_markdown=False,
    supports_screenshots=False,
    supports_visual_layout=False,
    supports_file_upload=False,
    supports_dynamic_forms=False,
    supports_authenticated_sessions=False,
    supports_final_submission=False,
    supports_mcp=False,
    discovery_allowed=True,
    application_allowed=False,
    notes="Broad web-compatibility candidate (CDP/BiDi); layout/screenshots need MoliEngine(layout=True) (higher cost, unverified) — default launch has no renderer layout",
)


def moli_args(port: int, profile_dir: str, *, layout: bool = False) -> list[str]:
    args = ["serve", "--host", "127.0.0.1", "--port", str(port)]
    if layout:
        args.append("--layout")
    return args


class MoliEngine(CdpBrowserEngine):
    def __init__(
        self,
        *,
        binary: str | Path | None = None,
        manager: BrowserProcessManager | None = None,
        run_root: str | Path | None = None,
        layout: bool = False,
        allow_local: bool = False,
        **kwargs: Any,
    ):
        resolved = binary or resolve_engine_binary("moli")
        if resolved is None:
            raise FileNotFoundError(
                "Moli binary not found; install release v1.1.35 under ~/.mk-autoapply-eval/engines"
            )
        super().__init__(
            name="moli",
            capability=MOLI_CAPABILITY,
            binary=resolved,
            launch_args=lambda port, profile_dir: moli_args(port, profile_dir, layout=layout),
            version=VERSION,
            manager=manager,
            run_root=run_root,
            **kwargs,
        )
        self.allow_local = allow_local


def capability_for_tests() -> EngineCapability:
    return MOLI_CAPABILITY
