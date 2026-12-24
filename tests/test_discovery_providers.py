"""Tests for the multi-provider discovery layer (schema, dispatcher, providers, catalog)."""

from __future__ import annotations

import http.server
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from core.discovery import catalog
from core.discovery.dispatcher import (
    AdaptiveDispatcher,
    PermanentError,
    RateLimitError,
    RetryableError,
)
from core.discovery.manager import DiscoveryManager
from core.discovery.providers.base import DiscoveryRequest, is_public_http_url
from core.discovery.providers.crawl4ai_provider import Crawl4AIProvider
from core.discovery.providers.firecrawl_provider import FirecrawlProvider, career_url_filter
from core.discovery.providers.httpx_provider import HttpxProvider
from core.discovery.providers.official_ats import OfficialAtsProvider
from core.discovery.providers.registry import ProviderRegistry
from core.discovery.providers.scrapling_provider import ScraplingProvider, SelectorStore
from core.discovery.schema import NormalizedJob, normalize_job, to_shared_catalog_row, validate_job

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "discovery"


def _serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *args):  # silence
            return

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class SchemaTests(unittest.TestCase):
    def test_normalize_and_validate(self):
        job = normalize_job(
            {
                "title": "Senior AI Engineer",
                "url": "https://boards.greenhouse.io/acme/jobs/123?utm_source=x",
                "company": "Acme",
                "location": "Remote - India",
                "description": "<p>Build <b>LLM</b> agents</p>",
                "salary": "INR 30 LPA",
                "skills": "python, llm, rag",
                "id": "123",
            },
            provider="test",
        )
        ok, missing = validate_job(job)
        self.assertTrue(ok, missing)
        self.assertEqual(job.title, "Senior AI Engineer")
        self.assertTrue(job.apply_url.startswith("https://boards.greenhouse.io/acme/jobs/123"))
        self.assertNotIn("utm_source", job.apply_url)
        self.assertEqual(job.description, "Build LLM agents")
        self.assertEqual(job.required_skills, ["python", "llm", "rag"])
        self.assertTrue(job.remote_eligible)
        self.assertEqual(job.ats_provider, "greenhouse")
        self.assertTrue(job.content_hash)
        self.assertTrue(job.job_key.startswith("sj_"))
        row = to_shared_catalog_row(job)
        self.assertEqual(row["employer"], "Acme")
        self.assertNotIn("description", row)  # catalog stores public listing identity only
        self.assertTrue(validate_job(normalize_job({"title": "x"}, provider="t"))[1])

    def test_job_key_stable_across_providers(self):
        a = normalize_job({"title": "AI Engineer", "url": "https://jobs.lever.co/acme/abc"}, provider="p1")
        b = normalize_job({"title": "AI Engineer", "url": "https://jobs.lever.co/acme/abc"}, provider="p2")
        self.assertEqual(a.job_key, b.job_key)
        self.assertEqual(a.content_hash, b.content_hash)


class DispatcherTests(unittest.TestCase):
    def test_bounded_concurrency_and_streaming(self):
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def worker(item):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.05)
            with lock:
                active["now"] -= 1
            return f"{item}#done"

        d = AdaptiveDispatcher(max_concurrency=2, per_origin_concurrency=2, sleep=lambda s: time.sleep(0))
        items = [f"https://example.com/job/{i}" for i in range(8)]
        outcomes, stats = d.run(items, worker)
        self.assertEqual(stats.succeeded, 8)
        self.assertLessEqual(active["max"], 2)
        self.assertLessEqual(stats.max_inflight, 2)
        self.assertEqual(sorted(o.result for o in outcomes), sorted(f"{i}#done" for i in items))

    def test_retry_then_success_and_permanent(self):
        calls = {"n": 0}

        def worker(item):
            if item.endswith("/flaky"):
                calls["n"] += 1
                if calls["n"] < 2:
                    raise RetryableError("temporary")
                return "ok"
            raise PermanentError("bad")

        d = AdaptiveDispatcher(max_concurrency=2, per_origin_concurrency=2, max_attempts=3, backoff_sec=0, sleep=lambda s: None)
        outcomes, stats = d.run(["https://example.com/flaky", "https://example.com/bad"], worker)
        by_item = {o.item: o for o in outcomes}
        self.assertTrue(by_item["https://example.com/flaky"].ok)
        self.assertEqual(by_item["https://example.com/flaky"].attempts, 2)
        self.assertFalse(by_item["https://example.com/bad"].ok)
        self.assertIn("PermanentError", by_item["https://example.com/bad"].error)
        self.assertEqual(stats.retried, 1)
        self.assertEqual(stats.failed, 1)

    def test_per_origin_serialization(self):
        active = {"now": 0, "max": 0}
        lock = threading.Lock()

        def worker(item):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            time.sleep(0.03)
            with lock:
                active["now"] -= 1
            return item

        d = AdaptiveDispatcher(max_concurrency=4, per_origin_concurrency=1, sleep=lambda s: time.sleep(0))
        items = [f"https://same.example.com/job/{i}" for i in range(4)]
        outcomes, stats = d.run(items, worker)
        self.assertEqual(stats.succeeded, 4)
        self.assertEqual(active["max"], 1)

    def test_rate_limit_cooldown_counts(self):
        def worker(item):
            raise RateLimitError("429", retry_after=0.05)

        d = AdaptiveDispatcher(max_concurrency=1, max_attempts=2, rate_limit_cooldown_sec=0.01, sleep=lambda s: None)
        outcomes, stats = d.run(["https://rl.example.com/a"], worker)
        self.assertEqual(stats.rate_limited, 2)
        self.assertEqual(outcomes[0].attempts, 2)
        self.assertFalse(outcomes[0].ok)

    def test_cancellation_stops_new_work(self):
        cancel = threading.Event()

        def worker(item):
            cancel.set()
            return item

        d = AdaptiveDispatcher(max_concurrency=1, cancel_event=cancel, sleep=lambda s: None)
        outcomes, stats = d.run([f"https://example.com/{i}" for i in range(5)], worker)
        self.assertTrue(stats.cancelled)
        self.assertLess(stats.processed, 5)

    def test_admission_throttle_blocks_until_allowed(self):
        state = {"allowed": False}

        def worker(item):
            return item

        d = AdaptiveDispatcher(max_concurrency=2, admission=lambda: state["allowed"], sleep=lambda s: time.sleep(0.01))
        t = threading.Timer(0.1, lambda: state.__setitem__("allowed", True))
        t.start()
        outcomes, stats = d.run(["https://example.com/a"], worker)
        t.cancel()
        self.assertEqual(stats.succeeded, 1)
        self.assertGreaterEqual(stats.throttled_samples, 1)


class ProviderTests(unittest.TestCase):
    def test_official_ats_provider_normalizes(self):
        def fake_fetcher(ats, slug, keywords):
            return [
                {"ats": ats, "source": f"boards_api:{slug}", "title": "AI Engineer", "company": slug.title(),
                 "url": f"https://boards.greenhouse.io/{slug}/jobs/1", "posted_at": "2026-12-20"},
                {"ats": ats, "source": f"boards_api:{slug}", "title": "AI Engineer", "company": slug.title(),
                 "url": f"https://boards.greenhouse.io/{slug}/jobs/1", "posted_at": "2026-12-20"},
            ]

        prov = OfficialAtsProvider(fetcher=fake_fetcher)
        res = prov.discover(DiscoveryRequest(kind="ats_boards", boards=[{"ats": "greenhouse", "slug": "acme"}]))
        self.assertEqual(len(res.jobs), 1)
        self.assertEqual(res.jobs[0].ats_provider, "greenhouse")
        self.assertEqual(res.jobs[0].source_provider, "official_ats")
        self.assertEqual(res.stats["boards"], 1)

    def test_official_ats_all_fail_is_retryable(self):
        def bad(ats, slug, kw):
            raise RuntimeError("boom")

        prov = OfficialAtsProvider(fetcher=bad)
        with self.assertRaises(RetryableError):
            prov.discover(DiscoveryRequest(kind="ats_boards", boards=[{"ats": "greenhouse", "slug": "x"}]))

    def test_httpx_provider_reads_public_feed_over_local_server(self):
        srv, base = _serve(FIXTURES)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        prov = HttpxProvider()
        res = prov.discover(DiscoveryRequest(kind="json_feed", url=f"{base}/feed.json", allow_local=True))
        self.assertEqual(len(res.jobs), 2)
        titles = sorted(j.title for j in res.jobs)
        self.assertEqual(titles, ["Azure Data Engineer", "Remote Support Analyst"])
        self.assertTrue(any(j.remote_eligible for j in res.jobs))
        # SSRF guard: localhost rejected when allow_local is False
        res_blocked = prov.discover(DiscoveryRequest(kind="json_feed", url=f"{base}/feed.json", allow_local=False))
        self.assertEqual(len(res_blocked.jobs), 0)
        self.assertTrue(any("blocked_url" in e for e in res_blocked.errors))

    def test_public_url_guard(self):
        self.assertFalse(is_public_http_url("file:///etc/passwd")[0])
        self.assertFalse(is_public_http_url("http://127.0.0.1/x")[0])
        self.assertFalse(is_public_http_url("http://169.254.169.254/latest/meta-data")[0])
        self.assertTrue(is_public_http_url("http://127.0.0.1/x", allow_local=True)[0])

    def test_scrapling_provider_profile_and_adaptive(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store_path = Path(tmp.name) / "profiles.json"
        prov = ScraplingProvider(store=SelectorStore(store_path))
        html1 = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")
        res = prov.discover(DiscoveryRequest(
            kind="html_listing", url="https://careers.acme.example/careers",
            base_url="https://careers.acme.example/careers", profile="generic_job_cards",
            extra={"html": html1},
        ))
        self.assertEqual(len(res.jobs), 2)
        job = res.jobs[0]
        self.assertEqual(job.title, "AI Engineer")
        self.assertEqual(job.company, "Acme Corp")
        self.assertEqual(job.requisition_id, "GH-1001")
        self.assertGreaterEqual(job.extraction_confidence, 0.7)
        self.assertTrue(job.selector_version)
        self.assertEqual(res.stats["adaptive_recovered"] if "adaptive_recovered" in res.stats else 0, 0)
        store = prov.store
        store.save()
        fp = store.fingerprint("generic_job_cards")
        self.assertTrue(fp and fp.get("title_snippet"))

        # layout changed: container selector misses -> adaptive recovery, flagged for review
        prov2 = ScraplingProvider(store=SelectorStore(store_path))
        html2 = (FIXTURES / "board_v2.html").read_text(encoding="utf-8")
        res2 = prov2.discover(DiscoveryRequest(
            kind="html_listing", url="https://careers.acme.example/careers",
            base_url="https://careers.acme.example/careers", profile="generic_job_cards",
            extra={"html": html2},
        ))
        self.assertEqual(len(res2.jobs), 2)
        self.assertTrue(res2.stats.get("needs_review"))
        for j in res2.jobs:
            self.assertTrue(j.raw_meta.get("adaptive"))
            self.assertTrue(j.raw_meta.get("needs_review"))
        # selector version is NOT auto-rewritten by adaptive recovery
        self.assertEqual(prov2.store.profile("generic_job_cards")["version"], "1.0.0")
        diagnostics = prov2.store.data.get("diagnostics") or []
        self.assertTrue(any(d["profile"] == "generic_job_cards" for d in diagnostics))

    def test_scrapling_json_ld_and_guardrails(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        prov = ScraplingProvider(store=SelectorStore(Path(tmp.name) / "p.json"))
        html = (FIXTURES / "json_ld.html").read_text(encoding="utf-8")
        res = prov.discover(DiscoveryRequest(
            kind="html_listing", url="https://careers.contoso.example/careers",
            base_url="https://careers.contoso.example/careers", profile="generic_job_cards",
            extra={"html": html},
        ))
        self.assertEqual(len(res.jobs), 1)
        job = res.jobs[0]
        self.assertEqual(job.title, "Cloud Support Engineer")
        self.assertEqual(job.company, "Contoso")
        self.assertEqual(job.requisition_id, "CS-42")
        self.assertIn("900000", job.salary)
        self.assertEqual(job.extraction_confidence, 1.0)
        # adaptive relocation is forbidden for application/login profiles
        with self.assertRaises(ValueError):
            prov.store.profile("application_form")
        store = prov.store
        with self.assertRaises(ValueError):
            store.bump_version("generic_job_cards", fields={"submit_button": ["button"]})
        new_version = store.bump_version("generic_job_cards", fields={"location": [".loc"]})
        self.assertEqual(new_version, "1.0.1")

    def test_firecrawl_disabled_by_default_and_payload_safety(self):
        calls = {"n": 0}

        class Resp:
            status_code = 200

            def json(self):
                return {"success": True, "creditsUsed": 2, "data": {"links": [
                    {"url": "https://acme.example/about"},
                    {"url": "https://acme.example/careers"},
                    {"url": "https://acme.example/jobs/ai-engineer"},
                ]}}

        def requester(*a, **kw):
            calls["n"] += 1
            return Resp()

        prov = FirecrawlProvider(requester=requester)
        with mock.patch.dict("os.environ", {"MK_ENABLE_FIRECRAWL": "", "FIRECRAWL_API_KEY": ""}, clear=False):
            res = prov.discover(DiscoveryRequest(kind="site_map", url="https://acme.example"))
            self.assertEqual(res.jobs, [])
            self.assertIn("provider_disabled", res.errors)
        self.assertEqual(calls["n"], 0)

        enabled = FirecrawlProvider(enabled=True, api_key="test-key", requester=requester)
        mapped = enabled.map_site("https://acme.example")
        self.assertEqual(mapped.error, "")
        self.assertEqual(mapped.credits_used, 2)
        self.assertTrue(all("career" in u or "job" in u for u in mapped.career_urls))
        self.assertEqual(calls["n"], 1)
        # SSRF / private hosts rejected before any HTTP call
        blocked = enabled.map_site("http://127.0.0.1/admin")
        self.assertIn("blocked_url", blocked.error)
        self.assertEqual(calls["n"], 1)
        # candidate fields are never allowed in outbound payloads
        with self.assertRaises(ValueError):
            from core.discovery.providers.firecrawl_provider import _assert_public_payload

            _assert_public_payload({"url": "https://acme.example", "resume": "cv"})

    def test_crawl4ai_provider_is_optional_and_disabled(self):
        prov = Crawl4AIProvider()
        with mock.patch.dict("os.environ", {"MK_ENABLE_CRAWL4AI": ""}, clear=False):
            ok, reason = prov.available()
            self.assertFalse(ok)
            self.assertIn("disabled", reason)
            res = prov.discover(DiscoveryRequest(kind="html_listing", url="https://acme.example/careers"))
            self.assertIn("provider_disabled", res.errors)

    def test_crawl4ai_provider_uses_local_dispatcher_when_enabled(self):
        html = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")

        def fake_fetch(url, timeout=20.0, allow_local=False):
            return html, "text/html"

        prov = Crawl4AIProvider(enabled=True, fetch=fake_fetch, max_concurrency=2)
        res = prov.discover(DiscoveryRequest(kind="html_listing", url="https://acme.example/careers",
                                             base_url="https://acme.example/careers"))
        self.assertEqual(len(res.jobs), 2)
        self.assertIn("dispatcher", res.stats)


class ManagerAndCatalogTests(unittest.TestCase):
    def _registry(self, tmp: str):
        from core.candidates.storage import CandidateRegistry

        root = Path(tmp) / "repo"
        root.mkdir(exist_ok=True)
        return CandidateRegistry(data_dir=Path(tmp) / "data", repo_root=root)

    def test_manager_selects_provider_by_kind(self):
        manager = DiscoveryManager(ProviderRegistry())
        prov, why = manager.select(DiscoveryRequest(kind="html_listing", url="https://x.example"))
        self.assertEqual(prov.capabilities.name, "scrapling")
        self.assertIn("scrapling:ok", why)
        prov2, _ = manager.select(DiscoveryRequest(kind="json_feed", url="https://x.example/feed"))
        self.assertEqual(prov2.capabilities.name, "httpx")
        with self.assertRaises(RuntimeError):
            manager.select(DiscoveryRequest(kind="site_map", url="https://x.example"))
        with self.assertRaises(RuntimeError):
            manager.select(DiscoveryRequest(kind="unknown_kind"))

    def test_catalog_ingest_dedupe_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._registry(tmp)
            html = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")
            prov = ScraplingProvider(store=SelectorStore(Path(tmp) / "s.json"))
            res = prov.discover(DiscoveryRequest(
                kind="html_listing", url="https://careers.acme.example/careers",
                base_url="https://careers.acme.example/careers", extra={"html": html},
            ))
            first = catalog.ingest_jobs(reg, res.jobs, provider="scrapling", run_stats=res.stats)
            self.assertEqual(first["valid"], 2)
            self.assertEqual(first["new"], 2)
            self.assertEqual(first["duplicates_removed"], 0)
            self.assertEqual(first["ingest"]["ingested"], 2)
            second = catalog.ingest_jobs(reg, res.jobs, provider="scrapling")
            self.assertEqual(second["new"], 0)
            self.assertEqual(second["duplicates_removed"], 2)
            rows = reg.list_shared_jobs(include_expired=False, limit=50)
            self.assertEqual(len(rows), 2)
            meta = json.loads((Path(reg.data_dir) / "shared" / "catalog_meta.json").read_text())
            self.assertEqual(len(meta["hashes"]), 2)
            runs = (Path(reg.data_dir) / "shared" / "discovery_runs.jsonl").read_text().strip().splitlines()
            self.assertEqual(len(runs), 2)
            row = json.loads(runs[-1])
            self.assertEqual(row["provider"], "scrapling")
            # invalid rows are rejected, never ingested
            bad = catalog.ingest_jobs(reg, [NormalizedJob(title="", apply_url="")], provider="x")
            self.assertEqual(bad["invalid"], 1)
            self.assertEqual(bad["new"], 0)

    def test_manager_discover_and_ingest_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            reg = self._registry(tmp)
            html = (FIXTURES / "board_v1.html").read_text(encoding="utf-8")
            manager = DiscoveryManager(ProviderRegistry(), decision_log=Path(tmp) / "decisions.jsonl")
            out = manager.discover_and_ingest(
                DiscoveryRequest(kind="html_listing", url="https://careers.acme.example/careers",
                                 base_url="https://careers.acme.example/careers", extra={"html": html}),
                reg,
            )
            self.assertEqual(out["provider"], "scrapling")
            self.assertEqual(out["catalog"]["new"], 2)
            self.assertTrue((Path(tmp) / "decisions.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
