"""Shared CDP-attached engine implementation.

Lightweight engines (Lightpanda, Obscura, Moli) and the headless Chrome baseline all run as
local subprocesses exposing a CDP endpoint. This module drives them through Playwright's
``connect_over_cdp`` so the same Python code (and the same extraction JS) is used for every
engine — differences in behaviour therefore reflect the engine, not the harness.

Each instance owns its subprocess through :class:`BrowserProcessManager`; ``shutdown()``
terminates the process and verifies it is gone.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Callable

from core.automation.engines.base import (
    BrowserEngine,
    CapabilityError,
    EngineCapability,
    PageSnapshot,
)
from core.automation.engines.process_manager import (
    BrowserProcessManager,
    ManagedProcess,
)


class CdpBrowserEngine(BrowserEngine):
    """Browser engine attached to a managed CDP endpoint via Playwright."""

    def __init__(
        self,
        *,
        name: str,
        capability: EngineCapability,
        binary: str | Path,
        launch_args: Callable[[int, str], list[str]],
        version: str = "",
        manager: BrowserProcessManager | None = None,
        run_root: str | Path | None = None,
        profile_dir: str | Path | None = None,
        log_path: str | Path | None = None,
        worker: str = "",
        candidate_id: str = "",
        ready_timeout: float = 20.0,
        page_timeout_ms: int = 15_000,
    ):
        self.name = name
        self.capability = capability
        self.binary = Path(binary)
        self.version = version
        self._launch_args = launch_args
        self.manager = manager or BrowserProcessManager(root=run_root)
        self.profile_dir = Path(profile_dir) if profile_dir else self.manager.root / f"profile-{name}"
        self.log_path = Path(log_path) if log_path else self.manager.root / f"{name}.log"
        self.worker = worker
        self.candidate_id = candidate_id
        self.ready_timeout = ready_timeout
        self.page_timeout_ms = page_timeout_ms
        self.port: int = 0
        self.managed: ManagedProcess | None = None
        self._proc: Any = None
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: list[Any] = []
        self._launch_seconds: float | None = None
        self._connect_seconds: float | None = None
        self._shutdown_stats: dict[str, Any] = {}

    # -- lifecycle -----------------------------------------------------------------
    def initialize(self) -> None:
        if self.binary is None or not Path(self.binary).exists():
            raise FileNotFoundError(f"{self.name} binary not found at {self.binary}")
        self.launch()

    def check_health(self) -> tuple[bool, str]:
        if self.managed is None:
            return False, "not_launched"
        health = self.manager.health(self.managed)
        if not health["alive"]:
            return False, "process_dead"
        if not health["cdp_ready"]:
            return False, "cdp_not_ready"
        return True, f"port={self.port} rss_mb={health['rss_mb']}"

    def launch(self) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.port = self.manager.allocate_port(reserve=self.name)
        args = self._launch_args(self.port, str(self.profile_dir))
        t0 = time.perf_counter()
        self.managed, self._proc = self.manager.spawn(
            name=self.name,
            exe=self.binary,
            args=args,
            port=self.port,
            profile_dir=self.profile_dir,
            log_path=self.log_path,
            worker=self.worker,
            candidate_id=self.candidate_id,
            version=self.version,
            ready_timeout=self.ready_timeout,
        )
        self._launch_seconds = round(time.perf_counter() - t0, 3)

    def connect(self) -> None:
        from playwright.sync_api import sync_playwright

        t0 = time.perf_counter()
        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.port}")
        self._connect_seconds = round(time.perf_counter() - t0, 3)

    def _ensure_context(self) -> Any:
        if self._browser is None:
            self.connect()
        if self._context is not None:
            return self._context
        contexts = getattr(self._browser, "contexts", []) or []
        if contexts:
            self._context = contexts[0]
        else:
            self._context = self._browser.new_context()
        return self._context

    def create_context(self, **kwargs: Any) -> Any:
        self._require("supports_browser_contexts", "create_context")
        self._ensure_context()
        if kwargs:
            return self._browser.new_context(**kwargs)
        return self._context

    def create_session(self) -> Any:
        self._require("supports_browser_contexts", "create_session")
        return {"engine": self.name, "port": self.port, "context": self._ensure_context()}

    def new_page(self) -> Any:
        context = self._ensure_context()
        page = context.new_page()
        page.set_default_timeout(self.page_timeout_ms)
        self._pages.append(page)
        return page

    # -- page operations -----------------------------------------------------------
    def navigate(self, page: Any, url: str, timeout: float = 15.0) -> None:
        page.goto(url, timeout=int(timeout * 1000), wait_until="domcontentloaded")

    def wait_for_ready(self, page: Any, *, timeout: float = 5.0, marker: str | None = None) -> bool:
        """Wait until the DOM stops changing or an optional JS marker becomes truthy."""
        deadline = time.time() + timeout
        if marker:
            while time.time() < deadline:
                try:
                    if page.evaluate(f"(typeof ({marker}) !== 'undefined') && ({marker})"):
                        return True
                except Exception:
                    pass
                time.sleep(0.05)
            return False
        previous = None
        stable = 0
        while time.time() < deadline:
            try:
                current = page.evaluate("document.querySelectorAll('.job-card').length")
            except Exception:
                current = None
            if current is not None and current == previous:
                stable += 1
                if stable >= 2:
                    return True
            else:
                stable = 0
            previous = current
            time.sleep(0.05)
        return previous is not None

    def get_title(self, page: Any) -> str:
        return page.title()

    def get_html(self, page: Any) -> str:
        return page.content()

    def get_text(self, page: Any) -> str:
        try:
            return page.evaluate("document.body ? document.body.innerText : ''")
        except Exception:
            return ""

    def query_selector(self, page: Any, selector: str) -> Any:
        return page.query_selector(selector)

    def query_all(self, page: Any, selector: str) -> list[Any]:
        return page.query_selector_all(selector)

    def evaluate_javascript(self, page: Any, expression: str) -> Any:
        self._require("supports_javascript", "evaluate_javascript")
        return page.evaluate(expression)

    def capture_snapshot(self, page: Any) -> PageSnapshot:
        return PageSnapshot(
            url=page.url,
            title=self.get_title(page),
            html=self.get_html(page),
            text=self.get_text(page),
            markdown=self.get_markdown(page) if self.capability.supports_markdown else "",
        )

    def capture_screenshot(self, page: Any, path: str, *, full_page: bool = False) -> str:
        self._require("supports_screenshots", "capture_screenshot")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path, full_page=full_page)
        return path

    # -- application ops: unsupported on lightweight CDP engines by policy -------------
    def inspect_form(self, page: Any) -> dict[str, Any]:
        self._require("supports_dynamic_forms", "inspect_form")
        return {}

    def fill_field(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "fill_field")

    def select_option(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "select_option")

    def upload_file(self, page: Any, selector: str, path: str) -> None:
        self._require("supports_file_upload", "upload_file")

    def validate_form(self, page: Any) -> tuple[bool, list[str]]:
        self._require("supports_dynamic_forms", "validate_form")
        return False, []

    def capture_evidence(self, page: Any, path: str) -> dict[str, Any]:
        self._require("supports_final_submission", "capture_evidence")
        return {}

    # -- teardown ------------------------------------------------------------------
    def close_page(self, page: Any) -> None:
        try:
            page.close()
        except Exception:
            pass
        try:
            self._pages.remove(page)
        except ValueError:
            pass

    def close_context(self, context: Any) -> None:
        try:
            context.close()
        except Exception:
            pass
        if context is self._context:
            self._context = None

    def close_session(self, session: Any) -> None:
        return None

    def shutdown(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        result: dict[str, Any] = {"engine": self.name, "launch_sec": self._launch_seconds,
                                  "connect_sec": self._connect_seconds}
        for page in list(self._pages):
            try:
                page.close()
            except Exception:
                pass
        self._pages.clear()
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        if self.managed is not None:
            result["process"] = self.manager.shutdown(self.managed)
            self.managed = None
        if self._proc is not None:
            try:
                self._proc.wait(timeout=2.0)
            except Exception:
                pass
            self._proc = None
        result["shutdown_sec"] = round(time.perf_counter() - t0, 3)
        self._shutdown_stats = result
        return result

    def get_resource_usage(self) -> dict[str, Any]:
        if self.managed is None:
            return {}
        health = self.manager.health(self.managed)
        return {
            "engine": self.name,
            "pid": self.managed.pid,
            "port": self.port,
            "rss_mb": health["rss_mb"],
            "cpu_seconds": health["cpu_seconds"],
            "alive": health["alive"],
            "launch_sec": self._launch_seconds,
        }

    def __enter__(self) -> "CdpBrowserEngine":
        self.initialize()
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.shutdown()
