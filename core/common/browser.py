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
    """Return the CDP port from MK_CDP_PORT, then PORT, falling back to the local default.

    Fail-closed guard for multi-candidate operation: a process that declares a
    non-owner candidate (``MK_CANDIDATE=MK-0002``) may never fall back to the owner
    default 9222 — it must be given the candidate's own registered port explicitly.
    """
    for key in ("MK_CDP_PORT", "PORT"):
        raw = os.environ.get(key, "").strip()
        if raw.isdigit():
            port = int(raw)
            if 0 < port < 65536:
                return port
    candidate = os.environ.get("MK_CANDIDATE", "").strip().upper()
    if default == DEFAULT_CDP_PORT and candidate and candidate != "MK-0001":
        raise RuntimeError(
            f"Refusing owner default CDP port {DEFAULT_CDP_PORT} for non-owner candidate {candidate}; "
            "set MK_CDP_PORT to the candidate's registered port"
        )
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
    out = ""
    for _attempt in range(2):
        try:
            out = subprocess.check_output(["ps", "-ax", "-o", "command="], text=True, timeout=5.0)
            break
        except (OSError, subprocess.SubprocessError):
            time.sleep(0.25)
    if not out:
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


def _chrome_launch_allowed() -> tuple[bool, str]:
    """Browser operating-mode gate: never launch Google Chrome when the mode forbids it."""
    try:
        from core.automation.browser_config import GOOGLE_CHROME, load_browser_config, mode_allows_family

        cfg = load_browser_config()
        return mode_allows_family(GOOGLE_CHROME, cfg)
    except Exception:  # noqa: BLE001 - config trouble must not block legacy behaviour
        return True, "allowed"


def _candidate_id_from_profile_dir(profile_dir: str | Path) -> str:
    """Return the candidate id when ``profile_dir`` lives inside a candidate workspace."""
    try:
        resolved = str(Path(profile_dir).resolve())
    except OSError:
        return ""
    match = re.search(r"/candidates/(MK-\d{4,6})/", resolved + "/")
    return match.group(1) if match else ""


def ensure_chrome_open(
    profile_dir: str = "./user_data",
    port: int | None = None,
    initial_url: str | None = None,
) -> bool:
    """Launch ONE persistent headed Chrome window if not already running; return True if newly launched."""
    resolved_port = resolve_cdp_port() if port is None else int(port)
    owner_of_dir = _candidate_id_from_profile_dir(profile_dir)
    if owner_of_dir and owner_of_dir != "MK-0001" and resolved_port == DEFAULT_CDP_PORT:
        raise RuntimeError(
            f"Refusing owner default CDP port {DEFAULT_CDP_PORT} for candidate profile {owner_of_dir}; "
            "use the candidate's registered port"
        )
    if not is_chrome_running(resolved_port):
        allowed, why = _chrome_launch_allowed()
        if not allowed:
            raise RuntimeError(
                f"Google Chrome launch refused: browser mode restriction {why!r} "
                "(use scripts/ops/browser_modes.py to change the operating mode)"
            )
    if is_chrome_running(resolved_port):
        ok, reason = verify_cdp_profile_ownership(resolved_port, profile_dir)
        if not ok:
            raise RuntimeError(f"Refusing cross-candidate browser attach: {reason}")
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{resolved_port}/json/list", timeout=1.0) as _resp:
                _targets = json.loads(_resp.read().decode("utf-8", "replace") or "[]")
            if not any(isinstance(t, dict) and t.get("type") == "page" for t in _targets):
                _req = urllib.request.Request(
                    f"http://127.0.0.1:{resolved_port}/json/new?about:blank", method="PUT"
                )
                urllib.request.urlopen(_req, timeout=2.0).read()
        except Exception:
            pass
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


def _tab_manager(port: int | None = None, profile_dir: str = "./user_data"):
    """Best-effort TabManager for the current working root (None when unavailable)."""
    try:
        from core.browser.tab_manager import get_tab_manager

        return get_tab_manager(os.environ.get("MK_TAB_STATE_ROOT") or os.getcwd(), port=port)
    except Exception:
        return None


def _managed_pick_or_open(
    context: BrowserContext,
    *,
    tab_domain: str | None,
    new_tab: bool,
    port: int | None,
    profile_dir: str,
) -> tuple[Page, bool, str, bool]:
    """Acquire a page through the TabManager when available; returns (page, created, tab_id, reused).

    Admission is enforced *before* opening a new tab; a registry-proven IDLE reusable tab is
    preferred. Unregistered pages are never reused or closed (no URL-only ownership proof).
    """
    mgr = _tab_manager(port, profile_dir)
    purpose = "application" if tab_domain else "regular"
    if mgr is not None and not new_tab and tab_domain:
        try:
            page, tid = mgr.claim_reuse(context=context, tab_domain=tab_domain)
        except Exception:
            page, tid = None, ""
        if page is not None and tid:
            try:
                mgr.mark_active(tid, stage="in_use", platform=tab_domain or "")
            except Exception:
                pass
            return page, False, tid, True
    if mgr is not None:
        try:
            allowed, _reason = mgr.admit_new_tab(purpose)
            if not allowed:
                # Reclaim what the policy allows (terminal, expired, blank, unclaimed tabs), then
                # retry admission once. Protected / submission-pending tabs are never reclaimed.
                mgr.close_completed_tabs()
                mgr.close_abandoned_tabs()
                try:
                    mgr.watchdog_sweep(apply=True, skip_live_owners=True)
                except Exception:
                    pass
                allowed, reason = mgr.admit_new_tab(purpose)
                if not allowed:
                    raise RuntimeError(f"tab limit reached ({reason}); refusing to open a new tab")
        except RuntimeError:
            raise
        except Exception:
            pass  # registry non-capacity trouble must never block an application
    page, created = _pick_or_open_tab(
        context,
        tab_domain=None if mgr is not None else tab_domain,
        new_tab=True if mgr is not None else new_tab,
    )
    tid = ""
    if mgr is not None and created:
        try:
            tid = mgr.register_tab(page, kind=purpose, platform=tab_domain or "", reusable=True)
        except Exception:
            tid = ""
    return page, created, tid, False


LEASE_HEARTBEAT_SECONDS = 25.0


def _start_lease_heartbeat(mgr, tab_id: str, *, interval: float = LEASE_HEARTBEAT_SECONDS):
    """Refresh a tab's TabManager lease while a worker session holds the page.

    Tab leases last ``LEASE_SECONDS`` (90 s) and register/mark_active are called only at
    session start.  Without a heartbeat the supervisor watchdog classifies a busy tab as
    unleased (blank after 15 s / unclaimed after 120 s) and closes it mid-session, which
    surfaces in workers as ``TargetClosedError``.  Returns a ``threading.Event``; call
    ``.set()`` to stop the heartbeat before releasing the tab.
    """
    stop = threading.Event()

    def _beat() -> None:
        while not stop.wait(interval):
            try:
                mgr.heartbeat(tab_id)
            except Exception:  # noqa: BLE001 - a stalled heartbeat must not kill the session
                return

    try:
        threading.Thread(target=_beat, name=f"mk-tab-hb-{tab_id[-6:]}", daemon=True).start()
    except Exception:  # noqa: BLE001
        pass
    return stop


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

    Tabs are managed through ``core.browser.tab_manager``: admission limits are enforced before a
    tab is created, a registry-proven IDLE tab may be reused, and the tab is always released in
    ``finally`` (created tabs are closed; reused tabs return to the idle pool for the watchdog).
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
            page, _tab_created, _tab_id, _reused = _managed_pick_or_open(
                context,
                tab_domain=tab_domain,
                new_tab=new_tab,
                port=resolved_port,
                profile_dir=profile_dir,
            )
            failing = False
            _hb_stop = None
            if _tab_id:
                try:
                    _mgr_hb = _tab_manager(resolved_port, profile_dir)
                    if _mgr_hb is not None:
                        _mgr_hb.mark_active(_tab_id, stage="session_start")
                        _hb_stop = _start_lease_heartbeat(_mgr_hb, _tab_id)
                except Exception:
                    _hb_stop = None
            try:
                yield context, page
            except BaseException:
                failing = True
                raise
            finally:
                if _hb_stop is not None:
                    try:
                        _hb_stop.set()
                    except Exception:
                        pass
                try:
                    mgr = _tab_manager(resolved_port, profile_dir) if _tab_id else None
                    keep_warm = False
                    # Human-in-the-loop: a tab owned by a pending intervention (CAPTCHA, login,
                    # OTP, unanswered question, uncertain submission) is never closed here.
                    _human_protected = False
                    try:
                        from core.common.human_intervention import page_is_protected as _hi_protected

                        _human_protected = bool(_hi_protected(page))
                    except Exception:
                        _human_protected = False
                    if mgr is not None and _tab_id and _human_protected:
                        try:
                            mgr._set_state(_tab_id, "PROTECTED", protected=True, manual_review=True,
                                           stage="waiting_for_human", url=getattr(page, "url", None))
                        except Exception:
                            pass
                        keep_warm = True
                    if mgr is not None and _tab_id and not _human_protected:
                        try:
                            mgr.mark_active(_tab_id, stage="session_end", url=page.url)
                        except Exception:
                            pass
                    if mgr is not None and _tab_id:
                        try:
                            if _tab_created and not failing and not _human_protected:
                                # One warm idle reusable tab per candidate; further tabs close.
                                keep_warm = bool(mgr.keep_warm(_tab_id))
                        except Exception:
                            keep_warm = keep_warm or False
                    if mgr is not None and _tab_id and not keep_warm:
                        try:
                            mgr.release_tab(
                                _tab_id,
                                state="IDLE",
                                close=bool(_tab_created),
                                reason="context_exit" if _tab_created else "",
                                page=page,
                            )
                        except Exception:
                            pass
                    if _tab_created and not keep_warm:
                        try:
                            from core.common.human_intervention import page_is_protected as _hi_protected
                            if not page.is_closed() and not _hi_protected(page):
                                page.close()
                        except Exception:
                            pass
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
            _protected = False
            try:
                from core.common.human_intervention import page_is_protected as _hi_protected

                _protected = any(_hi_protected(pg) for pg in context.pages)
            except Exception:
                _protected = False
            if not _protected:  # never destroy a tab a human is working in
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
    timeout: int | None = None,
    wait_until: Literal["commit", "domcontentloaded", "load", "networkidle"] | None = "domcontentloaded",
) -> None:
    """page.goto with backoff, because navigation, not forms, was the top ATS failure.

    559 ledger failures were bare `Page.goto` errors — DNS blips, employer sites that
    stall past 30s, transient 502s. None are permanent, and a single retry recovers most.
    The final failure is re-raised so callers keep their existing error handling.

    Default timeout comes from the human-intervention timing config
    (PAGE_LOAD_TIMEOUT_SECONDS, default 60s) — a page that is merely slow is never
    written off after a 1-2 second probe.
    """
    if timeout is None:
        try:
            from core.common.human_intervention import page_load_timeout_ms

            timeout = page_load_timeout_ms()
        except Exception:
            timeout = 60000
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
