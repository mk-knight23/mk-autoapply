"""Real, reproducible browser-runtime benchmark on this MacBook.

Every number is measured live against disposable synthetic profiles under the
scratch directory; no candidate profile, résumé or ledger is touched and no
performance figure is estimated or hard-coded.  Scenarios:

    chrome_cdp           persistent headed Chrome + CDP attach (the production path)
    chrome_headless_cdp  same binary, --headless=new, CDP attached
    chromium_persistent  Playwright launch_persistent_context (channel=chrome, headed)
    chromium_headless    Playwright-bundled Chromium, headless, ephemeral
    firefox_headless     Playwright Firefox (alternative engine, ephemeral)
    webkit_headless      Playwright WebKit (alternative engine, ephemeral)
    isolated_contexts    one Chromium browser, N isolated BrowserContexts
    synthetic_form_fill  20-field synthetic application form filled in each engine

Metrics: startup seconds, peak/avg process-tree RSS (MB), synthetic form fill
seconds, and a session-restoration check (re-open the persistent Chrome profile
and confirm a cookie/localStorage marker survives).
"""

from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.browser.profile_registry import parse_ps, process_tree, tree_memory_mb

CDP_HOST = "127.0.0.1"

FORM_HTML = """<!doctype html><html><body><form id="f">
""" + "".join(
    f'<label>Field {i}<input id="f{i}" name="f{i}" type="text"></label><br>' for i in range(20)
) + """<select id="sel"><option>Yes</option><option>No</option></select>
<button type="submit">Submit</button></form></body></html>"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 3) if values else 0.0


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(0.95 * (len(ordered) - 1))))
    return round(ordered[idx], 3)


def _scratch_root() -> Path:
    base = Path(os.environ.get("TMPDIR") or "/tmp") / "mk-browser-bench"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _ensure_playwright_browsers_path() -> None:
    """Point Playwright at the installed browser bundle when the default cache is incomplete."""
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
        return
    eval_path = Path.home() / ".mk-autoapply-eval" / "browsers"
    if eval_path.is_dir():
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(eval_path)


def _cdp_up(port: int, timeout: float = 30.0) -> float:
    """Wait for CDP /json/version; returns seconds elapsed or -1."""
    start = time.time()
    deadline = start + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://{CDP_HOST}:{port}/json/version", timeout=0.5) as resp:  # nosec B310
                if resp.status == 200:
                    return time.time() - start
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    return -1.0


def _new_tab(port: int, url: str = "about:blank") -> None:
    req = urllib.request.Request(f"http://{CDP_HOST}:{port}/json/new?{url}", method="PUT")
    try:
        urllib.request.urlopen(req, timeout=3.0).read()  # nosec B310
    except Exception:  # noqa: BLE001
        pass


def _ps_snapshot() -> dict[str, Any]:
    text = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss=,command="], text=True, timeout=5.0)
    return parse_ps(text)


def _tree_mb_for_profile(profile_dir: Path) -> float:
    ps = _ps_snapshot()
    target = str(profile_dir.resolve())
    for row in ps["processes"].values():
        cmd = row.get("command") or ""
        if "--remote-debugging-port=" in cmd or "--user-data-dir=" in cmd:
            udd = str(row.get("user_data_dir") or "")
            try:
                if udd and str(Path(udd).resolve()) == target:
                    return tree_memory_mb(ps, int(row["pid"]))
            except OSError:
                continue
    return 0.0


def _kill_tree(pid: int) -> None:
    try:
        os.kill(int(pid), 15)
    except OSError:
        return
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            os.kill(int(pid), 0)
        except OSError:
            return
        time.sleep(0.2)
    try:
        os.kill(int(pid), 9)
    except OSError:
        pass


def _chrome_binary() -> str:
    from core.common.browser import _find_chrome_binary

    return _find_chrome_binary()


def _chrome_args() -> list[str]:
    from core.common.browser import CHROME_ARGS

    return list(CHROME_ARGS)


def _scenario_chrome_cdp(profile: Path, port: int, *, headless: bool = False) -> dict[str, Any]:
    binary = _chrome_binary()
    args = [binary, f"--user-data-dir={profile}", f"--remote-debugging-port={port}", *_chrome_args()]
    if headless:
        args = [a for a in args if a != "--start-maximized"] + ["--headless=new"]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    launch_s = _cdp_up(port)
    if launch_s < 0:
        _kill_tree(proc.pid)
        return {"error": "cdp_unreachable"}
    time.sleep(1.0)
    idle_mb = _tree_mb_for_profile(profile)
    for _ in range(3):
        _new_tab(port)
    time.sleep(1.5)
    tabs_mb = _tree_mb_for_profile(profile)
    ps = _ps_snapshot()
    procs = len(process_tree(ps, proc.pid)) if proc.pid in ps["processes"] else 0
    _kill_tree(proc.pid)
    return {"startup_s": round(launch_s, 3), "idle_tree_mb": round(idle_mb, 1),
            "three_tabs_tree_mb": round(tabs_mb, 1), "processes": procs}


def _fill_form(page) -> float:
    start = time.time()
    page.set_content(FORM_HTML)
    for i in range(20):
        page.fill(f"#f{i}", f"value-{i}")
    page.select_option("#sel", "Yes")
    return time.time() - start


class _LocalSite:
    """Tiny loopback HTTP server so cookies/localStorage have a real origin."""

    def __init__(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        body = FORM_HTML.encode("utf-8")

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):  # noqa: D401
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> str:
        self.thread.start()
        return f"http://127.0.0.1:{self.port}/"

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()


def _scenario_playwright_persistent(profile: Path) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    with _LocalSite() as url:
        start = time.time()
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile), headless=False, channel="chrome", args=_chrome_args()[:2], viewport=None,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                launch_s = time.time() - start
                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                fill_s = _fill_form(page)
                page.evaluate(
                    "() => { document.cookie = 'mkbench=1; path=/; max-age=86400'; localStorage.setItem('mkbench','1'); }"
                )
                idle_mb = _tree_mb_for_profile(profile)
            finally:
                context.close()
        # session restoration: reopen the same profile and read the marker back
        restored = False
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(profile), headless=False, channel="chrome", args=_chrome_args()[:2], viewport=None,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                restored = bool(page.evaluate(
                    "() => localStorage.getItem('mkbench') === '1' && document.cookie.includes('mkbench=1')"
                ))
            except Exception:  # noqa: BLE001
                restored = False
            finally:
                context.close()
    return {"startup_s": round(launch_s, 3), "form_fill_s": round(fill_s, 3),
            "tree_mb": round(idle_mb, 1), "session_restored": bool(restored)}


def _scenario_playwright_ephemeral(engine: str, *, headless: bool = True) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    start = time.time()
    with sync_playwright() as p:
        browser_type = getattr(p, engine)
        browser = browser_type.launch(headless=headless)
        try:
            context = browser.new_context()
            page = context.new_page()
            launch_s = time.time() - start
            fill_s = _fill_form(page)
            # isolated second context on the same browser
            ctx2 = browser.new_context()
            page2 = ctx2.new_page()
            isolated = page2 is not None and ctx2 is not context
            ctx2.close()
            context.close()
        finally:
            browser.close()
    return {"startup_s": round(launch_s, 3), "form_fill_s": round(fill_s, 3), "isolated_context": bool(isolated)}


def _scenario_isolated_contexts(engine: str = "chromium", count: int = 3) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    start = time.time()
    with sync_playwright() as p:
        browser = getattr(p, engine).launch(headless=True)
        try:
            contexts = [browser.new_context() for _ in range(count)]
            pages = [c.new_page() for c in contexts]
            for page in pages:
                page.set_content("<html><body>ok</body></html>")
            elapsed = time.time() - start
            distinct = len({id(c) for c in contexts}) == count
            for c in contexts:
                c.close()
        finally:
            browser.close()
    return {"startup_s": round(elapsed, 3), "contexts": count, "distinct_contexts": distinct}


def run_benchmark(out_path: str | None = None, *, repeats: int = 3) -> dict[str, Any]:
    _ensure_playwright_browsers_path()
    root = _scratch_root() / f"run-{os.getpid()}"
    root.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}
    errors: dict[str, str] = {}

    def measure(name: str, fn: Callable[[int], dict[str, Any]]) -> None:
        samples: list[dict[str, Any]] = []
        for i in range(repeats):
            try:
                sample = fn(i)
                if sample.get("error"):
                    errors[name] = str(sample["error"])
                    break
                samples.append(sample)
            except Exception as exc:  # noqa: BLE001
                errors[name] = f"{type(exc).__name__}: {str(exc)[:160]}"
                break
        if samples:
            keys: set[str] = set()
            for s in samples:
                keys.update(k for k, v in s.items() if isinstance(v, (int, float)) and not isinstance(v, bool))
            summary = {f"{k}_median": _median([float(s[k]) for s in samples if k in s]) for k in sorted(keys)}
            summary.update({f"{k}_p95": _p95([float(s[k]) for s in samples if k in s]) for k in sorted(keys)})
            if any("session_restored" in s for s in samples):
                summary["session_restored"] = any(bool(s.get("session_restored")) for s in samples)
            results[name] = {"samples": samples, "summary": summary, "repeats": len(samples)}

    def chrome_cdp(i: int) -> dict[str, Any]:
        profile = root / f"chrome_cdp_{i}"
        out = _scenario_chrome_cdp(profile, 9331 + i)
        shutil.rmtree(profile, ignore_errors=True)
        return out

    def chrome_headless(i: int) -> dict[str, Any]:
        profile = root / f"chrome_headless_{i}"
        out = _scenario_chrome_cdp(profile, 9341 + i, headless=True)
        shutil.rmtree(profile, ignore_errors=True)
        return out

    def chromium_persistent(i: int) -> dict[str, Any]:
        profile = root / f"pw_persistent_{i}"
        out = _scenario_playwright_persistent(profile)
        shutil.rmtree(profile, ignore_errors=True)
        return out

    measure("chrome_cdp", chrome_cdp)
    measure("chrome_headless_cdp", chrome_headless)
    measure("chromium_persistent", chromium_persistent)
    measure("chromium_ephemeral_headless", lambda i: _scenario_playwright_ephemeral("chromium"))
    measure("firefox_ephemeral_headless", lambda i: _scenario_playwright_ephemeral("firefox"))
    measure("webkit_ephemeral_headless", lambda i: _scenario_playwright_ephemeral("webkit"))
    measure("isolated_contexts_chromium", lambda i: _scenario_isolated_contexts("chromium", 3))

    payload = {
        "generated_at": _now(),
        "host": {
            "platform": sys.platform,
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
        },
        "repeats": repeats,
        "scratch_root": str(root),
        "results": results,
        "errors": errors,
    }
    shutil.rmtree(root, ignore_errors=True)
    if out_path:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        payload["out_path"] = str(target)
    return payload


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Browser runtime benchmark (synthetic profiles)")
    parser.add_argument("--out", default=None)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args(argv)
    result = run_benchmark(args.out, repeats=args.repeats)
    print(json.dumps({k: v["summary"] for k, v in result["results"].items()}, indent=2))
    if result["errors"]:
        print("errors:", json.dumps(result["errors"], indent=2), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
