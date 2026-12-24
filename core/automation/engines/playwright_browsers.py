"""Playwright-managed full browsers: Firefox, WebKit and bundled Chromium.

These are independent browser-engine families used to prove which operations can run
without Google Chrome (Firefox / WebKit) and without any Chromium-family runtime. They are
driven by Playwright's own browser binaries (not Google Chrome) with isolated profiles in
``~/.mk-autoapply-eval/profiles/<engine>`` — never a live candidate profile, never Chrome
cookies imported.

Policy: technically these are full browsers (JS, DOM, forms, uploads, screenshots), but
``application_allowed`` stays False until the qualification file promotes the engine with a
scope that covers application work; discovery scope is granted only after the fixture
benchmark (``scripts/ops/bench_engines.py`` / ``bench_playwright_browsers.py``).
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from core.automation.engines.base import (
    BrowserEngine,
    CapabilityError,
    EngineCapability,
    PageSnapshot,
)

VERSIONS = {"firefox": "playwright-firefox", "webkit": "playwright-webkit", "playwright_chromium": "playwright-chromium"}


def _capability(name: str) -> EngineCapability:
    return EngineCapability(
        engine=name,
        version=VERSIONS.get(name, ""),
        supports_javascript=True,
        supports_cdp=False,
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
        supports_authenticated_sessions=False,
        supports_final_submission=False,
        supports_mcp=False,
        discovery_allowed=False,
        application_allowed=False,
        notes="Playwright-managed full browser (isolated evaluation profile); qualification-gated",
    )


def ensure_browsers_path() -> None:
    """Point Playwright at the isolated evaluation browsers dir when one is installed."""
    import os

    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return
    candidate = Path.home() / ".mk-autoapply-eval" / "browsers"
    if candidate.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)


def browser_executable_missing_reason(name: str) -> str:
    """Return '' when the Playwright browser binary is installed, else a reason string."""
    ensure_browsers_path()
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            engine = {"firefox": pw.firefox, "webkit": pw.webkit, "playwright_chromium": pw.chromium}[name]
            exe = Path(engine.executable_path)
            if exe.exists():
                return ""
            return f"browser_binary_missing:{exe.name}"
    except KeyError:
        return f"unknown_engine:{name}"
    except Exception as exc:  # noqa: BLE001
        return f"probe_error:{type(exc).__name__}"


class PlaywrightBrowserEngine(BrowserEngine):
    """Unified Playwright-backed engine for Firefox / WebKit / bundled Chromium."""

    def __init__(
        self,
        name: str,
        *,
        headless: bool = True,
        profile_dir: str | Path | None = None,
        persistent: bool = False,
        run_root: str | Path | None = None,
        page_timeout_ms: int = 15_000,
        **kwargs: Any,
    ) -> None:
        if name not in VERSIONS:
            raise ValueError(f"unknown playwright browser engine: {name}")
        self.name = name
        self.capability = _capability(name)
        self.version = VERSIONS[name]
        self.headless = bool(headless)
        self.persistent = bool(persistent)
        base = Path(run_root) if run_root else (Path.home() / ".mk-autoapply-eval" / "profiles")
        self.profile_dir = Path(profile_dir) if profile_dir else (base / name)
        self.page_timeout_ms = page_timeout_ms
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: list[Any] = []
        self._launch_seconds: float | None = None
        self._connect_seconds: float | None = None
        self._shutdown_stats: dict[str, Any] = {}

    # -- lifecycle ------------------------------------------------------------------
    def initialize(self) -> None:
        self.launch()

    def check_health(self) -> tuple[bool, str]:
        if self._browser is None and self._context is None:
            return False, "not_launched"
        try:
            return True, f"pages={len(self._pages)}"
        except Exception as exc:  # noqa: BLE001
            return False, f"error:{type(exc).__name__}"

    def _launcher(self) -> Any:
        if self._pw is None:
            ensure_browsers_path()
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
        return {"firefox": self._pw.firefox, "webkit": self._pw.webkit,
                "playwright_chromium": self._pw.chromium}[self.name]

    def launch(self) -> None:
        t0 = time.perf_counter()
        launcher = self._launcher()
        if self.persistent:
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            self._context = launcher.launch_persistent_context(
                user_data_dir=str(self.profile_dir), headless=self.headless,
            )
        else:
            self._browser = launcher.launch(headless=self.headless)
        self._launch_seconds = round(time.perf_counter() - t0, 3)

    def connect(self) -> None:
        if self._browser is None and self._context is None:
            self.launch()
        self._ensure_context()
        if self._connect_seconds is None:
            self._connect_seconds = 0.0

    def _ensure_context(self) -> Any:
        if self._context is None:
            self._context = self._browser.new_context()
        return self._context

    def create_context(self, **kwargs: Any) -> Any:
        self._require("supports_browser_contexts", "create_context")
        self.connect()
        if kwargs:
            return self._browser.new_context(**kwargs) if self._browser is not None else self._context
        return self._context

    def create_session(self) -> Any:
        return {"engine": self.name, "context": self._ensure_context()}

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
        return PageSnapshot(url=page.url, title=self.get_title(page), html=self.get_html(page),
                            text=self.get_text(page))

    def capture_screenshot(self, page: Any, path: str, *, full_page: bool = False) -> str:
        self._require("supports_screenshots", "capture_screenshot")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path, full_page=full_page)
        return path

    # -- application-form operations (technically supported; qualification gates use) ----
    def inspect_form(self, page: Any) -> dict[str, Any]:
        self._require("supports_dynamic_forms", "inspect_form")
        return page.evaluate(
            """() => {
              const fields = Array.from(document.querySelectorAll('input,select,textarea')).map((el) => ({
                tag: el.tagName.toLowerCase(), type: el.getAttribute('type') || '',
                name: el.getAttribute('name') || '', id: el.id || '',
                required: !!(el.required || el.getAttribute('aria-required') === 'true'),
                visible: !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length),
                options: el.tagName.toLowerCase() === 'select' ? Array.from(el.options).map(o => o.value) : [],
              }));
              return {fields, url: location.href};
            }"""
        )

    def fill_field(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "fill_field")
        page.fill(selector, value)

    def select_option(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "select_option")
        page.select_option(selector, value)

    def upload_file(self, page: Any, selector: str, path: str) -> None:
        self._require("supports_file_upload", "upload_file")
        page.set_input_files(selector, path)

    def validate_form(self, page: Any) -> tuple[bool, list[str]]:
        self._require("supports_dynamic_forms", "validate_form")
        invalid = page.evaluate(
            "() => Array.from(document.querySelectorAll(':invalid')).map(el => el.name || el.id || el.tagName)"
        )
        return (len(invalid) == 0), list(invalid or [])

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
        result: dict[str, Any] = {"engine": self.name, "launch_sec": self._launch_seconds}
        for page in list(self._pages):
            try:
                page.close()
            except Exception:
                pass
        self._pages.clear()
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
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
        result["shutdown_sec"] = round(time.perf_counter() - t0, 3)
        self._shutdown_stats = result
        return result

    def get_resource_usage(self) -> dict[str, Any]:
        """Measure the Playwright browser processes (children of this Python process)."""
        rss_mb = 0.0
        cpu_seconds = 0.0
        try:
            import os
            import psutil

            me = psutil.Process(os.getpid())
            for child in me.children(recursive=True):
                try:
                    rss_mb += child.memory_info().rss
                    t = child.cpu_times()
                    cpu_seconds += t.user + t.system
                except Exception:
                    continue
            rss_mb = round(rss_mb / (1024 * 1024), 2)
            cpu_seconds = round(cpu_seconds, 3)
        except Exception:
            pass
        return {"engine": self.name, "rss_mb": rss_mb, "cpu_seconds": cpu_seconds,
                "pid": 0, "pages": len(self._pages), "launch_sec": self._launch_seconds}


def firefox_engine(**kwargs: Any) -> PlaywrightBrowserEngine:
    return PlaywrightBrowserEngine("firefox", **kwargs)


def webkit_engine(**kwargs: Any) -> PlaywrightBrowserEngine:
    return PlaywrightBrowserEngine("webkit", **kwargs)


def playwright_chromium_engine(**kwargs: Any) -> PlaywrightBrowserEngine:
    return PlaywrightBrowserEngine("playwright_chromium", **kwargs)
