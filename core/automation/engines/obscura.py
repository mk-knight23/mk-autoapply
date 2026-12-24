"""Obscura engine adapter (lightweight Rust browser engine with native rendering).

Pinned upstream release: h4ckf0r0day/obscura v0.2.9 (aarch64-macos, default render build,
**no stealth transport**), Apache-2.0. Installed under ``~/.mk-autoapply-eval/engines/obscura``.

The stealth build variants are deliberately NOT used: MK AutoApply does not enable
fingerprint manipulation or restriction-evasion features.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.automation.engines.base import EngineCapability
from core.automation.engines.cdp_engine import CdpBrowserEngine
from core.automation.engines.process_manager import BrowserProcessManager, resolve_engine_binary

VERSION = "0.2.9"

OBSCURA_CAPABILITY = EngineCapability(
    engine="obscura",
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
    supports_screenshots=True,
    supports_visual_layout=True,
    supports_file_upload=False,
    supports_dynamic_forms=False,
    supports_authenticated_sessions=False,
    supports_final_submission=False,
    supports_mcp=False,
    discovery_allowed=True,
    application_allowed=False,
    notes="Lightweight discovery + visual inspection candidate; form/upload capabilities unverified",
)


def obscura_args(port: int, profile_dir: str, *, allow_local: bool = False) -> list[str]:
    args = ["serve", "--port", str(port)]
    if allow_local:
        # Required for loopback/LAN fixtures; never enabled for public discovery targets.
        args += ["--allow-private-network"]
    return args


class ObscuraEngine(CdpBrowserEngine):
    def __init__(
        self,
        *,
        binary: str | Path | None = None,
        manager: BrowserProcessManager | None = None,
        run_root: str | Path | None = None,
        allow_local: bool = False,
        **kwargs: Any,
    ):
        resolved = binary or resolve_engine_binary("obscura")
        if resolved is None:
            raise FileNotFoundError(
                "Obscura binary not found; install release v0.2.9 under ~/.mk-autoapply-eval/engines"
            )
        self.allow_local = allow_local
        super().__init__(
            name="obscura",
            capability=OBSCURA_CAPABILITY,
            binary=resolved,
            launch_args=lambda port, profile_dir: obscura_args(port, profile_dir, allow_local=allow_local),
            version=VERSION,
            manager=manager,
            run_root=run_root,
            **kwargs,
        )


def capability_for_tests() -> EngineCapability:
    return OBSCURA_CAPABILITY
