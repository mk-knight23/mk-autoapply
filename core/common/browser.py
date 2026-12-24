"""Single-instance persistent headed Chrome launcher & CDP attachment."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal

from playwright.sync_api import BrowserContext, Page, sync_playwright

from core.common.errors import record_suppressed

DEFAULT_CDP_PORT = 9222


def resolve_cdp_port(default: int = DEFAULT_CDP_PORT) -> int:
    """Return the CDP port from MK_CDP_PORT, then PORT, falling back to the local default."""
    for key in ("MK_CDP_PORT", "PORT"):
        raw = os.environ.get(key, "").strip()
        if raw.isdigit():
            port = int(raw)
            if 0 < port < 65536:
                return port
    return default
_CDP_LOCK = threading.Lock()
CHROME_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--start-maximized",
    "--no-first-run",
    "--no-default-browser-check",
    # Memory containment: GPU + shm + per-site renderer sharing keep a long-lived
    # shared Chrome from ballooning to ~10 GB across worker recycles.
    "--disable-gpu",
    "--disable-dev-shm-usage",
    "--process-per-site",
    "--disable-features=Translate,BackForwardCache",
    "--disk-cache-size=268435456",
    *(["--use-mock-keychain"] if sys.platform == "darwin" else []),
]


def _find_chrome_binary() -> str:
    """Locate the installed Google Chrome binary on macOS, Linux, or Windows."""
    mac_chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if mac_chrome.exists():
        return str(mac_chrome)
    for candidate in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
        found = shutil.which(candidate)
        if found:
            return found
    raise FileNotFoundError("Google Chrome binary not found. Install Chrome or verify its path.")


def is_chrome_running(port: int | None = None) -> bool:
    """Return True if our persistent Chrome instance is listening on the resolved CDP port."""
    resolved_port = resolve_cdp_port() if port is None else int(port)
    try:
        # Local loopback Chrome DevTools Protocol check
        with urllib.request.urlopen(f"http://127.0.0.1:{resolved_port}/json/version", timeout=0.6) as resp:  # nosec B310
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def verify_cdp_profile_ownership(port: int, expected_profile_dir: str | Path) -> tuple[bool, str]:
    """Verify a running Chrome on `port` was not launched with a different candidate's user_data_dir."""
    expected = Path(expected_profile_dir).resolve()
    try:
        out = subprocess.check_output(["ps", "-ax", "-o", "command="], text=True, timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        return False, "ps_unavailable"
    port_pattern = re.compile(r"(?:^|\s)--remote-debugging-port=" + str(int(port)) + r"(?=\s|$)")
    matches = [line for line in out.splitlines() if port_pattern.search(line)]
    if not matches:
        return False, "cdp_process_not_found"
    for line in matches:
        profile = re.search(r"(?:^|\s)--user-data-dir=(.*?)(?=\s+--|$)", line)
        if not profile:
            return False, "cdp_profile_not_found"
        actual = profile.group(1).strip().strip('"').strip("'")
        try:
            if Path(actual).resolve() != expected:
                return False, f"cdp_port_{port}_owned_by_other_profile"
        except OSError:
            return False, "cdp_profile_unverifiable"
    return True, "ok"


def ensure_chrome_open(
    profile_dir: str = "./user_data",
    port: int | None = None,
    initial_url: str | None = None,
) -> bool:
    """Launch ONE persistent headed Chrome window if not already running; return True if newly launched."""
    resolved_port = resolve_cdp_port() if port is None else int(port)
    if is_chrome_running(resolved_port):
        ok, reason = verify_cdp_profile_ownership(resolved_port, profile_dir)
        if not ok:
            raise RuntimeError(f"Refusing cross-candidate browser attach: {reason}")
        return False

    profile_path = Path(profile_dir).resolve()
    profile_path.mkdir(parents=True, exist_ok=True)
    binary = _find_chrome_binary()

    cmd = [
        binary,
        f"--user-data-dir={profile_path}",
        f"--remote-debugging-port={resolved_port}",
        *CHROME_ARGS,
    ]
    if initial_url:
        cmd.append(initial_url)

    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=(sys.platform != "win32"),
    )

    deadline = time.time() + 12.0
    while time.time() < deadline:
        if is_chrome_running(resolved_port):
            return True
        time.sleep(0.25)

    raise RuntimeError(f"Chrome did not expose CDP port {resolved_port} within 12 seconds.")


def _pick_or_open_tab(context: BrowserContext, tab_domain: str | None = None, new_tab: bool = False) -> tuple[Page, bool]:
    """Return (tab, created) — domain-isolated Chrome tab so concurrent runners never hijack another tab.

    ``created`` tells get_context() whether this call opened the tab; tabs opened here
    are closed on context exit so repeated worker recycles cannot leak Chrome tabs.
    """
    if new_tab:
        return context.new_page(), True
    if tab_domain:
        dom = tab_domain.lower()
        for existing in context.pages:
            try:
                if dom in (existing.url or "").lower():
                    return existing, False
            except Exception:
                continue
        return context.new_page(), True
    if context.pages:
        return context.pages[0], False
    return context.new_page(), True


def _ensure_page_target(port: int | None = None) -> None:
    """Guarantee at least one page target exists before Playwright attaches.

    Chrome running with zero open tabs rejects Playwright's browser-context
    setup with "Browser context management is not supported", which looks like a
    protocol/version problem but is really an empty browser. Opening about:blank
    makes the attach succeed.
    """
    resolved_port = resolve_cdp_port() if port is None else int(port)
    try:
        # Local loopback Chrome DevTools target list
        with urllib.request.urlopen(f"http://127.0.0.1:{resolved_port}/json/list", timeout=1.0) as resp:  # nosec B310
            targets = json.loads(resp.read().decode("utf-8") or "[]")
    except Exception:
        targets = []

    if any(isinstance(t, dict) and t.get("type") == "page" for t in targets):
        return

    try:
        req = urllib.request.Request(f"http://127.0.0.1:{resolved_port}/json/new?about:blank", method="PUT")
        urllib.request.urlopen(req, timeout=2.0).read()  # nosec B310
        time.sleep(0.4)
    except Exception as _suppressed_exc:
        record_suppressed("core.common.browser._ensure_page_target", _suppressed_exc)


@contextmanager
def get_context(
    profile_dir: str = "./user_data",
    headless: bool = False,
    port: int | None = None,
    keep_open: bool = True,
    tab_domain: str | None = None,
    new_tab: bool = False,
) -> Iterator[tuple[BrowserContext, Page]]:
    """Attach to the single persistent Chrome window (launching it once if needed) and yield (context, page).

    Headless mode is explicitly rejected because DataDome/Cloudflare block headless Chromium.
    When keep_open=True (default), Chrome stays open across all scripts so you never lose tabs or sessions.
    Passing tab_domain or new_tab=True isolates simultaneous platform runners onto separate Chrome tabs.
    """
    if headless:
        raise ValueError(
            "headless=True is forbidden; Wellfound DataDome detects CDP-based headless sessions."
        )

    if keep_open:
        resolved_port = resolve_cdp_port() if port is None else int(port)
        with _CDP_LOCK:
            ensure_chrome_open(profile_dir=profile_dir, port=resolved_port)
            _ensure_page_target(resolved_port)
        with sync_playwright() as playwright:
            browser = playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{resolved_port}")
            context = browser.contexts[0] if browser.contexts else browser.new_context()
            page, _tab_created = _pick_or_open_tab(context, tab_domain=tab_domain, new_tab=new_tab)
            try:
                yield context, page
            finally:
                # Close only a tab this context created; reuse tabs (domain tabs)
                # stay for the next pass. Without this, every 180 s worker recycle
                # plus every probe left a new renderer tab behind (hundreds of procs, ~10 GB).
                if _tab_created:
                    try:
                        if not page.is_closed():
                            page.close()
                    except Exception:
                        pass
                # Do NOT call browser.close() here. On a connect_over_cdp session
                # Playwright's close() terminates the attached Chrome, which kills
                # any other run sharing the window ("Target page... has been
                # closed"). Leaving the CDP client to be collected keeps the
                # persistent browser alive, which is the whole point of keep_open.
        return

    profile_path = Path(profile_dir).resolve()
    profile_path.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_path),
            headless=False,
            channel="chrome",
            args=CHROME_ARGS[:2],
            viewport=None,
            locale="en-US",
        )
        try:
            page = context.pages[0] if context.pages else context.new_page()
            page.goto("about:blank")
            yield context, page
        finally:
            context.close()


def session_is_alive(page: Page) -> bool:
    """Navigate to Wellfound jobs and return True when the session appears authenticated."""
    page.goto("https://wellfound.com/jobs", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(2500)
    if "/login" in (page.url or "").lower():
        return False
    has_login = page.locator('a[href*="/login"], a:has-text("Log in")').count() > 0
    return not has_login


def goto_with_retry(
    page: Page,
    url: str,
    attempts: int = 3,
    timeout: int = 30000,
    wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] | None = "domcontentloaded",
) -> None:
    """page.goto with backoff, because navigation, not forms, was the top ATS failure.

    559 ledger failures were bare `Page.goto` errors — DNS blips, employer sites that
    stall past 30s, transient 502s. None are permanent, and a single retry recovers most.
    The final failure is re-raised so callers keep their existing error handling.
    """
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            page.goto(url, wait_until=wait_until, timeout=timeout)
            return
        except Exception as exc:  # noqa: BLE001 - retry any navigation error
            last = exc
            if attempt < attempts:
                try:
                    page.wait_for_timeout(1200 * attempt)
                except Exception:
                    time.sleep(1.2 * attempt)
    if last is not None:
        raise last
