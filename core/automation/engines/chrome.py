"""Headless Chrome baseline adapter for the engine comparison.

Launches the locally installed Google Chrome in ``--headless=new`` mode with an isolated
temporary profile and a managed CDP port, so the harness can measure the *full browser*
baseline with exactly the same code path as the lightweight engines. This never attaches to
candidate Chrome profiles (ports 9222/9223/9224 are excluded by the process manager).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from core.automation.engines.base import EngineCapability, CapabilityError
from core.automation.engines.cdp_engine import CdpBrowserEngine
from core.automation.engines.process_manager import BrowserProcessManager

CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)

CHROME_CAPABILITY = EngineCapability(
    engine="chrome_headless",
    version="",
    supports_javascript=True,
    supports_cdp=True,
    supports_browser_contexts=True,
    supports_persistent_profiles=True,
    supports_cookies=True,
    supports_local_storage=True,
    supports_indexeddb=True,
    supports_iframes=True,
    supports_shadow_dom=True,
    supports_network_events=True,
    supports_parallel_pages=True,
    supports_markdown=False,
    supports_screenshots=True,
    supports_visual_layout=True,
    supports_file_upload=True,
    supports_dynamic_forms=True,
    supports_authenticated_sessions=True,
    supports_final_submission=True,
    supports_mcp=False,
    discovery_allowed=True,
    application_allowed=True,
    notes="Full-browser baseline (headless Chrome, isolated temp profile)",
)


def find_chrome() -> Path | None:
    override = os.environ.get("MK_CHROME_BIN")
    candidates = ([override] if override else []) + list(CHROME_CANDIDATES)
    for cand in candidates:
        path = Path(cand)
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def chrome_args(port: int, profile_dir: str) -> list[str]:
    return [
        "--headless=new",
        f"--remote-debugging-port={port}",
        "--remote-debugging-address=127.0.0.1",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-gpu",
        "--disable-background-networking",
        "--disable-extensions",
        "--disable-sync",
        "--metrics-recording-only",
        "about:blank",
    ]


class ChromeHeadlessEngine(CdpBrowserEngine):
    def __init__(
        self,
        *,
        binary: str | Path | None = None,
        manager: BrowserProcessManager | None = None,
        run_root: str | Path | None = None,
        **kwargs: Any,
    ):
        resolved = binary or find_chrome()
        if resolved is None:
            raise FileNotFoundError("Chrome/Chromium binary not found for headless baseline")
        super().__init__(
            name="chrome_headless",
            capability=CHROME_CAPABILITY,
            binary=resolved,
            launch_args=chrome_args,
            version="local",
            manager=manager,
            run_root=run_root,
            ready_timeout=25.0,
            **kwargs,
        )

    # Baseline supports the full application surface; the lightweight engines intentionally do not.
    def inspect_form(self, page: Any) -> dict[str, Any]:
        if not self.capability.supports_dynamic_forms:
            raise CapabilityError(self.name, "inspect_form")
        return page.evaluate(
            """(() => Array.from(document.querySelectorAll('input,select,textarea,button'))
                .filter(el => el.offsetParent !== null)
                .map(el => ({tag: el.tagName.toLowerCase(), type: el.type || '', name: el.name || '',
                             id: el.id || '', required: !!el.required})))()"""
        )
