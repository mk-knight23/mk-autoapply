"""Regression tests for the 2027-01-01 scraping, discovery, normalization, and isolation upgrades."""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from core.candidates import discovery_store
from core.common import eligibility, target_roles
from core.common.lifecycle import SubmissionBaseline, finalize_submission_outcome
from core.direct import resolver
from core.discovery.http_cache import cached_get, get_cache_stats, reset_cache_memory
from core.discovery.manager import DiscoveryManager
from core.discovery.providers.base import DiscoveryRequest
from core.discovery.schema import normalize_job
from core.platforms.ats.overflow import record_overflow_urls
from core.platforms.ats_secondary.client import smartrecruiters_feed
from core.platforms.simplyhired.driver import HOSTS as SH_HOSTS
from scripts.scrape import scrape_remote_boards as srb


class ConditionalHttpCacheTests(unittest.TestCase):
    def test_etag_304_and_fresh_ttl_cache_and_ssrf_guard(self) -> None:
        reset_cache_memory()
        calls = {"count": 0}
        payload = json.dumps({"jobs": [{"id": "1", "title": "AI Engineer"}]}).encode("utf-8")

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                calls["count"] += 1
                if self.headers.get("If-None-Match") == '"v1"':
                    self.send_response(304)
                    self.send_header("ETag", '"v1"')
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("ETag", '"v1"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as td:
                cpath = Path(td) / "http_cache.json"
                url = f"http://127.0.0.1:{srv.server_address[1]}/jobs.json"
                # SSRF blocks local URLs unless allow_local=True
                with self.assertRaises(ValueError):
                    cached_get(url, allow_local=False, cache_path=cpath)

                r1 = cached_get(url, allow_local=True, ttl_sec=60.0, cache_path=cpath)
                self.assertEqual(r1.status_code, 200)
                self.assertFalse(r1.from_cache)
                self.assertEqual(calls["count"], 1)

                # Fresh TTL short-circuit avoids network altogether
                r2 = cached_get(url, allow_local=True, ttl_sec=60.0, cache_path=cpath)
                self.assertTrue(r2.from_cache)
                self.assertEqual(calls["count"], 1)

                # Force conditional revalidation after TTL expiry -> 304 Not Modified reuses body
                reset_cache_memory()
                data = json.loads(cpath.read_text(encoding="utf-8"))
                data["entries"][url]["cached_at"] = 1.0
                cpath.write_text(json.dumps(data), encoding="utf-8")

                r3 = cached_get(url, allow_local=True, ttl_sec=60.0, cache_path=cpath)
                self.assertEqual(r3.status_code, 200)
                self.assertTrue(r3.not_modified)
                self.assertEqual(r3.json()["jobs"][0]["title"], "AI Engineer")
                self.assertEqual(calls["count"], 2)

                stats = get_cache_stats(cpath)
                self.assertEqual(stats["not_modified_304"], 1)
        finally:
            srv.shutdown()
            srv.server_close()
            srv.server_close()
            reset_cache_memory()


class BatchOverflowAndPaginationTests(unittest.TestCase):
    def test_record_overflow_urls_dedupes_tracking_params(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            q = Path(td) / "ats_overflow.jsonl"
            added = record_overflow_urls(
                [
                    {
                        "source": "remotive",
                        "title": "AI Engineer",
                        "company": "Acme",
                        "url": "https://boards.greenhouse.io/acme/jobs/101?utm_source=remotive",
                    },
                    {
                        "source": "himalayas",
                        "title": "AI Engineer",
                        "company": "Acme",
                        "url": "https://boards.greenhouse.io/acme/jobs/101/?utm_campaign=abc&ref=board",
                    },
                ],
                queue_path=str(q),
            )
            self.assertEqual(added, 1)
            self.assertEqual(len(q.read_text(encoding="utf-8").splitlines()), 1)

    def test_smartrecruiters_pagination(self) -> None:
        page1 = {
            "totalFound": 3,
            "content": [
                {"id": "1", "name": "AI Engineer", "releasedDate": "2026-12-30", "location": {"city": "London", "country": "gb"}, "company": {"name": "A"}},
                {"id": "2", "name": "ML Engineer", "releasedDate": "2026-12-30", "location": {"city": "Remote", "country": "us"}, "company": {"name": "A"}},
            ],
        }
        page2 = {
            "totalFound": 3,
            "content": [
                {"id": "3", "name": "LLM Engineer", "releasedDate": "2026-12-31", "location": {"city": "Remote", "country": "de"}, "company": {"name": "A"}},
            ],
        }
        with mock.patch("core.platforms.ats_secondary.client._get", side_effect=[page1, page2]) as m:
            rows = smartrecruiters_feed("ACME", limit=2, max_pages=5)
        self.assertEqual(len(rows), 3)
        self.assertEqual(m.call_count, 2)

    def test_remote_boards_himalayas_pagination_and_pre_dedupe(self) -> None:
        self.assertFalse(srb._matches_keywords("Retail Store Manager"))
        self.assertFalse(srb._matches_keywords("Email Operations Coordinator"))
        self.assertTrue(srb._matches_keywords("Applied AI Engineer"))

        p1 = SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"jobs": [{"title": "AI Engineer", "applicationLink": "https://rem.ex/1", "guid": "g1", "companyName": "A"}]},
        )
        p2 = SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {"jobs": []},
        )
        with mock.patch.object(srb, "_remote_get", side_effect=[p1, p2]):
            rows = srb.fetch_himalayas(limit=10, max_pages=3)
        self.assertEqual(len(rows), 1)

        with tempfile.TemporaryDirectory() as td:
            q = Path(td) / "browser.jsonl"
            q.write_text(json.dumps({"url": "https://example.org/job/1"}) + "\n", encoding="utf-8")
            with mock.patch.object(srb, "fetch_remotive", return_value=[{"platform": "remotive", "id": "1", "title": "AI Engineer", "company": "A", "location": "Remote", "url": "https://example.org/job/1"}]), \
                 mock.patch.object(srb, "fetch_himalayas", return_value=[]), \
                 mock.patch.object(srb, "fetch_arbeitnow", return_value=[]), \
                 mock.patch.object(srb, "resolve_ats_destination") as m_res:
                added = srb.scrape_remote_boards(queue_path=str(q), ats_queue=str(Path(td) / "ats.jsonl"), resolve_ats=True)
            self.assertEqual(added, 0)
            m_res.assert_not_called()


class ResolverNormalizationAndRolesTests(unittest.TestCase):
    def test_career_cache_step_c_uses_careers_url_and_ttl(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cache = resolver.CareerCache(Path(td) / "career_cache.json")
            cache.put("Beta Corp", domain="beta.example", careers_url="https://beta.example/careers", ats="ashby", verified=True)
            hit = resolver.resolve_career_target({"title": "AI Engineer", "company": "Beta Corp"}, cache=cache, allow_probe=False)
            self.assertEqual(hit["method"], "cache")
            self.assertEqual(hit["url"], "https://beta.example/careers")
            self.assertEqual(hit["ats"], "ashby")

            ck = resolver.company_key("Beta Corp")
            cache.data[ck]["updated_at"] = "2020-01-01T00:00:00"
            cache.path.write_text(json.dumps(cache.data), encoding="utf-8")
            self.assertIsNone(cache.get("Beta Corp", max_age_sec=60.0))

    def test_discovery_manager_autofetch_jsonld_expiry_and_urljoin(self) -> None:
        rel_job = normalize_job({"title": "AI Engineer", "url": "careers/apply?id=9", "company": "Acme"}, base_url="https://acme.example/team/")
        self.assertEqual(rel_job.apply_url, "https://acme.example/team/careers/apply?id=9")

        html = """<!doctype html><html><head>
        <link rel="canonical" href="https://acme.example/jobs/canonical-42" />
        <script type="application/ld+json">
        {"@type":"JobPosting","title":"Senior AI Engineer","datePosted":"2026-12-01","validThrough":"2020-01-01",
         "hiringOrganization":{"@type":"Organization","name":"Acme"},
         "jobLocation":[{"address":{"addressLocality":"London","addressCountry":"UK"}},{"address":{"addressLocality":"Remote","addressCountry":"Anywhere"}}],
         "identifier":{"@type":"PropertyValue","value":"REQ-42"}}
        </script></head><body></body></html>"""
        body_bytes = html.encode("utf-8")

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body_bytes)))
                self.end_headers()
                self.wfile.write(body_bytes)

            def log_message(self, *args):
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_address[1]}/jobs"
            mgr = DiscoveryManager()
            res, _rec = mgr.discover(DiscoveryRequest(kind="html_listing", url=url, allow_local=True, extra={"js_fallback": False}))
            self.assertEqual(len(res.jobs), 1)
            j = res.jobs[0]
            self.assertTrue(j.expired)
            self.assertEqual(j.apply_url, "https://acme.example/jobs/canonical-42")
            self.assertIn("London, UK", j.location)
            self.assertIn("Remote, Anywhere", j.location)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_word_boundary_role_matching_and_hosts(self) -> None:
        self.assertFalse(target_roles.title_matches("Credit Analyst", ["IT Analyst"]))
        self.assertTrue(target_roles.title_matches("IT Operations Analyst", ["IT Operations Analyst"]))
        self.assertFalse(discovery_store._matches_role_term("credit analyst", "it analyst"))
        self.assertTrue(discovery_store._matches_role_term("senior ai engineer", "AI Engineer"))
        elig = eligibility.evaluate_posting_eligibility("Prompt Engineer", "Build LLM evaluation pipelines and RAG agents in Python across remote teams.")
        self.assertIn(elig["decision"], ("eligible", "needs_review"))
        self.assertIn("GB", SH_HOSTS)


class VerificationAndLifecycleTests(unittest.TestCase):
    def test_finalize_submission_outcome_releases_tab_lock(self) -> None:
        released: list[tuple[str, str]] = []

        class FakeMgr:
            def resolve_submission(self, tid: str, *, status: str, reason: str = "") -> None:
                released.append((status, reason))

        fake_page = SimpleNamespace(url="https://jobs.ashbyhq.com/acme/123")
        baseline = SubmissionBaseline(old_path="/acme/123", previous_matches=set(), baseline_available=False)
        with mock.patch("core.common.lifecycle._tab_id_for", return_value="tab-1"), \
             mock.patch("core.common.lifecycle._tab_manager_for_page", return_value=FakeMgr()):
            finalize_submission_outcome(baseline, fake_page, platform="ashby", status="failed", reason="confirmation_baseline_unavailable")
        self.assertEqual(released, [("failed", "confirmation_baseline_unavailable")])

    def test_live_qa_fixes_and_large_json_not_truncated(self) -> None:
        from core.common import form_filler as ff

        owner_profile = {"candidateId": "MK-0001", "country": "India"}
        self.assertEqual(ff.resolve_field_answer("What is your Python expertise on a 1-5 scale?", {}, owner_profile), "5")
        self.assertEqual(ff.resolve_field_answer("What percentage of time do you generally enjoy spending coding?", {}, owner_profile), "85")
        self.assertEqual(ff.resolve_field_answer("Which U.S. State or Canadian Province do you reside in?", {}, owner_profile), "Outside US (India)")

        # 2.5 MB payload must not be truncated by default 30 MB max_bytes
        big = json.dumps({"jobs": [{"id": i, "title": "AI Engineer"} for i in range(60000)]}).encode("utf-8")
        self.assertGreater(len(big), 2_000_000)

        class BigHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(big)))
                self.end_headers()
                self.wfile.write(big)

            def log_message(self, *args):
                return

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BigHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as td:
                url = f"http://127.0.0.1:{srv.server_address[1]}/big.json"
                resp = cached_get(url, allow_local=True, cache_path=Path(td) / "c.json")
                self.assertEqual(len(resp.json()["jobs"]), 60000)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
