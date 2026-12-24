"""Lightpanda engine adapter (lightweight Zig headless browser, CDP over Playwright).

Pinned upstream release: lightpanda-io/browser v1.0.10 (aarch64-macos), AGPL-3.0.
Installed under ``~/.mk-autoapply-eval/engines/lightpanda-1.0.10`` (outside both repos).

Scope (policy): public discovery only. Application capabilities stay ``False`` until they are
verified against real forms with synthetic candidate data — CDP compatibility alone never
enables submission.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from core.automation.engines.base import EngineCapability
from core.automation.engines.cdp_engine import CdpBrowserEngine
from core.automation.engines.process_manager import BrowserProcessManager, resolve_engine_binary

VERSION = "1.0.10"

LIGHTPANDA_CAPABILITY = EngineCapability(
    engine="lightpanda",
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
    notes="Public/JS job discovery candidate; rendering, auth and form capabilities unverified",
)


def lightpanda_args(port: int, profile_dir: str) -> list[str]:
    # profile_dir is unused: Lightpanda serves public/anonymous contexts only here.
    return ["serve", "--host", "127.0.0.1", "--port", str(port)]


class LightpandaEngine(CdpBrowserEngine):
    def __init__(
        self,
        *,
        binary: str | Path | None = None,
        manager: BrowserProcessManager | None = None,
        run_root: str | Path | None = None,
        allow_local: bool = False,
        **kwargs: Any,
    ):
        resolved = binary or resolve_engine_binary("lightpanda")
        if resolved is None:
            raise FileNotFoundError(
                "Lightpanda binary not found; install release v1.0.10 under ~/.mk-autoapply-eval/engines"
            )
        super().__init__(
            name="lightpanda",
            capability=LIGHTPANDA_CAPABILITY,
            binary=resolved,
            launch_args=lightpanda_args,
            version=VERSION,
            manager=manager,
            run_root=run_root,
            **kwargs,
        )
        self.allow_local = allow_local


def capability_for_tests() -> EngineCapability:
    return LIGHTPANDA_CAPABILITY
