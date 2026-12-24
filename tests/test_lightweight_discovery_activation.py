"""P0 tests: lightweight browser engines actually serve campaign discovery.

Two layers:
  * unit — ``run_browserless_discovery`` asks for an ``html_listing`` fallback when an ATS
    board returns zero jobs or when public career pages are configured, merges the jobs and
    reports the fallback;
  * live (opt-in on Lightpanda being installed) — the production routine path runs against
    a local JS-rendered fixture: official ATS returns nothing, Scrapling (static) misses,
    Lightpanda renders and extracts, jobs merge into the report, metrics record the run.
"""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path

from core.automation.engines.process_manager import resolve_engine_binary
from core.discovery import browser_fallback as bfb
from core.discovery import routine_step
from core.discovery.manager import DiscoveryManager
from core.discovery.providers.base import DiscoveryRequest, DiscoveryResult
from core.discovery.providers.lightweight_browser import LightweightBrowserProvider
from core.discovery.providers.official_ats import OfficialAtsProvider
from core.discovery.providers.registry import ProviderRegistry
from core.discovery.providers.scrapling_provider import ScraplingProvider, SelectorStore

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "engines"


class _RecordingManager:
    """Manager double that records every request and returns scripted results."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[DiscoveryRequest] = []

    def discover(self, request: DiscoveryRequest, *, provider=None):
        self.requests.append(request)
        result = self.script.pop(0)
        record = {"kind": request.kind, "provider": result.provider, "jobs": len(result.jobs)}
        return result, record


class BrowserFallbackTests(unittest.TestCase):
    def setUp(self):
        from unittest import mock as _mock

        p = _mock.patch.object(bfb, "_static_fetch", lambda url, **kw: "")
        p.start()
        self.addCleanup(p.stop)

    def test_public_board_urls(self):
        self.assertEqual(bfb.public_board_url("greenhouse", "acme"), "https://boards.greenhouse.io/acme")
        self.assertEqual(bfb.public_board_url("lever", "acme"), "https://jobs.lever.co/acme")
        self.assertEqual(bfb.public_board_url("ashby", "acme"), "https://jobs.ashbyhq.com/acme")
        self.assertEqual(bfb.public_board_url("unknown", "acme"), "")

    def test_fallback_requests_html_listing_for_empty_boards_and_career_pages(self):
        from core.discovery.schema import NormalizedJob

        fb_result = DiscoveryResult(provider="lightweight_browser")
        fb_result.jobs.append(NormalizedJob(title="AI Engineer", apply_url="https://boards.greenhouse.io/acme/1",
                                            source_platform="lightpanda"))
        fb_result.stats["engine"] = "lightpanda"
        manager = _RecordingManager([fb_result])
        with tempfile.TemporaryDirectory() as tmp:
            report = bfb.run_browser_fallback(
                manager,
                boards=[{"ats": "greenhouse", "slug": "acme"}],
                career_pages=[{"url": "https://careers.example.com/jobs", "company": "Example"}],
                max_boards=5,
                root=tmp,
            )
        self.assertEqual(report["requests_attempted"], 2)
        self.assertEqual(report["jobs_found"], 1)
        self.assertEqual(report["engines_used"], ["lightweight_browser"])
        first = manager.requests[0]
        self.assertEqual(first.kind, "html_listing")
        self.assertTrue(first.extra.get("js_fallback"))
        self.assertEqual(first.url, "https://boards.greenhouse.io/acme")
        self.assertEqual(manager.requests[1].url, "https://careers.example.com/jobs")
        self.assertEqual(manager.requests[1].extra.get("company"), "Example")

    def test_fallback_blocked_by_chrome_only_mode(self):
        manager = _RecordingManager([])
        cfg = {"mode": "chrome_only", "engines": {}}
        report = bfb.run_browser_fallback(
            manager, boards=[{"ats": "greenhouse", "slug": "acme"}], root=tempfile.gettempdir(), config=cfg)
        self.assertFalse(report["enabled"])
        self.assertIn("mode_blocks_lightweight", report["skipped"])
        self.assertEqual(manager.requests, [])

    def test_fallback_respects_max_boards(self):
        manager = _RecordingManager([])
        boards = [{"ats": "greenhouse", "slug": f"b{i}"} for i in range(10)]
        report = bfb.run_browser_fallback(manager, boards=boards, max_boards=3,
                                          root=tempfile.gettempdir())
        self.assertEqual(report["requests_attempted"], 3)
        self.assertEqual(len(manager.requests), 3)

    def test_career_pages_from_config(self):
        yaml_text = (
            "ats_boards:\n"
            "  greenhouse: [acme]\n"
            "  career_pages:\n"
            "    - url: https://careers.example.com/jobs\n"
            "      company: Example\n"
            "    - not-a-url\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text(yaml_text, encoding="utf-8")
            pages = bfb.career_pages_from_config(cfg)
        self.assertEqual(pages, [{"url": "https://careers.example.com/jobs", "company": "Example"}])


class RoutineStepFallbackTests(unittest.TestCase):
    def setUp(self):
        from unittest import mock as _mock

        p = _mock.patch.object(bfb, "_static_fetch", lambda url, **kw: "")
        p.start()
        self.addCleanup(p.stop)

    def test_routine_requests_fallback_after_empty_ats_board(self):
        from core.discovery.schema import NormalizedJob

        official = DiscoveryResult(provider="official_ats")
        official.stats["empty_boards"] = [{"ats": "greenhouse", "slug": "acme"}]
        fb = DiscoveryResult(provider="lightweight_browser")
        fb.jobs.append(NormalizedJob(title="ML Engineer", apply_url="https://boards.greenhouse.io/acme/9",
                                     source_platform="lightpanda"))
        manager = _RecordingManager([official, fb])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text("ats_boards:\n  greenhouse: [acme]\n", encoding="utf-8")
            report = routine_step.run_browserless_discovery(
                root=root, config_path=root / "config.yaml", manager=manager, governor=object(),
                titles="all",
            )
        self.assertEqual(len(manager.requests), 2)
        self.assertEqual(manager.requests[0].kind, "ats_boards")
        self.assertEqual(manager.requests[1].kind, "html_listing")
        self.assertEqual(manager.requests[1].url, "https://boards.greenhouse.io/acme")
        self.assertTrue(manager.requests[1].extra.get("js_fallback"))
        self.assertEqual(report["jobs"], 1)
        self.assertEqual(report["browser_fallback"]["jobs_added"], 1)

    def test_routine_skips_fallback_when_boards_return_jobs(self):
        from core.discovery.schema import NormalizedJob

        official = DiscoveryResult(provider="official_ats")
        official.jobs.append(NormalizedJob(title="AI Engineer", apply_url="https://boards.greenhouse.io/acme/1"))
        official.stats["empty_boards"] = []
        manager = _RecordingManager([official])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text("ats_boards:\n  greenhouse: [acme]\n", encoding="utf-8")
            report = routine_step.run_browserless_discovery(
                root=root, config_path=root / "config.yaml", manager=manager, governor=object(), titles="all")
        self.assertEqual(len(manager.requests), 1)
        self.assertNotIn("browser_fallback", report)

    def test_routine_fallback_can_be_disabled(self):
        official = DiscoveryResult(provider="official_ats")
        official.stats["empty_boards"] = [{"ats": "greenhouse", "slug": "acme"}]
        manager = _RecordingManager([official])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "config.yaml").write_text("ats_boards:\n  greenhouse: [acme]\n", encoding="utf-8")
            routine_step.run_browserless_discovery(
                root=root, config_path=root / "config.yaml", manager=manager, governor=object(),
                browser_fallback=False, titles="all")
        self.assertEqual(len(manager.requests), 1)


class _FixtureHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        path = self.path.split("?", 1)[0].lstrip("/") or "dynamic_hydrate.html"
        target = (FIXTURES / path).resolve()
        if not str(target).startswith(str(FIXTURES.resolve())) or not target.is_file():
            self.send_response(404)
            self.end_headers()
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@unittest.skipUnless(resolve_engine_binary("lightpanda") is not None, "lightpanda not installed")
class LiveLightweightDiscoveryActivationTests(unittest.TestCase):
    """Production discovery routine against a local JS-rendered fixture page."""

    def test_routine_falls_back_to_lightpanda_and_extracts_jobs(self):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                cfg_path = tmp_path / "config.yaml"
                cfg_path.write_text(
                    "ats_boards:\n"
                    "  greenhouse: [acme]\n"
                    "  career_pages:\n"
                    f"    - url: {base}/dynamic_hydrate.html\n"
                    "      company: Example\n",
                    encoding="utf-8",
                )
                state_root = tmp_path / "root"
                state_root.mkdir()
                os.environ["MK_ENGINE_METRICS"] = str(state_root / "logs" / "browser" / "engine_metrics.jsonl")
                try:
                    official = OfficialAtsProvider(fetcher=lambda ats, slug, terms: [])
                    scrapling = ScraplingProvider(store=SelectorStore(tmp_path / "selectors.json"))
                    lightweight = LightweightBrowserProvider(
                        engine_name="lightpanda",
                        qualification_fn=lambda n: (True, "promoted:1.0.10"),
                        run_root=str(tmp_path / "run"),
                        admission=lambda: True,
                    )
                    manager = DiscoveryManager(
                        ProviderRegistry(providers={
                            "official_ats": official,
                            "scrapling": scrapling,
                            "lightweight_browser": lightweight,
                        }),
                        decision_log=state_root / "logs" / "discovery" / "decisions.jsonl",
                    )
                    from unittest import mock

                    with mock.patch.object(bfb, "public_board_url",
                                           lambda ats, slug: f"{base}/dynamic_hydrate.html"):
                        report = routine_step.run_browserless_discovery(
                            root=state_root, config_path=cfg_path, manager=manager, governor=object(),
                            titles="all", allow_local=True, max_fallback_boards=4,
                        )
                    from core.automation import engine_metrics

                    metrics = engine_metrics.summarize(state_root)
                    decision_lines = [
                        json.loads(line) for line in
                        (state_root / "logs" / "discovery" / "decisions.jsonl").read_text(encoding="utf-8").splitlines()
                        if line.strip()
                    ]
                finally:
                    os.environ.pop("MK_ENGINE_METRICS", None)
            fb = report.get("browser_fallback") or {}
            self.assertEqual(fb.get("requests_attempted"), 2)
            self.assertGreaterEqual(fb.get("jobs_added", 0), 4)
            self.assertEqual(report["jobs"], fb["jobs_added"])
            providers = [r.get("provider") for r in fb.get("requests", [])]
            self.assertEqual(providers, ["lightweight_browser", "lightweight_browser"])
            engines = [r.get("engine") for r in fb.get("requests", [])]
            self.assertEqual(engines, ["lightpanda", "lightpanda"])
            # the decision log proves the static provider missed first and Lightpanda served the request
            fb_rows = [r for r in decision_lines if r.get("fallback_provider") == "lightweight_browser"]
            self.assertEqual(len(fb_rows), 2)
            self.assertTrue(all(r.get("selected_provider") == "scrapling" for r in fb_rows))
            lp = metrics["engines"].get("lightpanda") or {}
            self.assertGreaterEqual(int(lp.get("tasks") or 0), 2)
            self.assertGreaterEqual(int(lp.get("successful") or 0), 2)
            self.assertEqual(int(lp.get("fallbacks") or 0), int(lp.get("tasks") or 0))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
