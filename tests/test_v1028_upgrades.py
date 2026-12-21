"""Regression and functional tests for v1.0.28 upgrades (discovery catalog, SmartRecruiters, run modularization)."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core.candidates import (
    CandidateRegistry,
    compute_shared_job_key,
    distribute_shared_jobs,
    ingest_shared_jobs,
    matches_candidate_preferences,
    normalize_public_job_url,
)
from core.direct.ats import is_supported_ats
from scripts.run import _run_card_board, read_jsonl, run_aggregator, run_builtin, run_dice, run_linkedin, run_mygreenhouse
from scripts.web.web_server import AutoApplyWebHandler


class TestV1028Upgrades(unittest.TestCase):
    def test_url_normalization_and_dedupe_key(self) -> None:
        u1 = "HTTPS://Boards.Greenhouse.io/Acme/jobs/42/?utm_source=linkedin&ref=abc#apply"
        u2 = "https://boards.greenhouse.io/Acme/jobs/42"
        self.assertEqual(normalize_public_job_url(u1), normalize_public_job_url(u2))
        self.assertEqual(
            compute_shared_job_key({"url": u1}),
            compute_shared_job_key({"url": u2}),
        )

    def test_shared_discovery_store_and_multi_candidate_distribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            data_dir = Path(tmp) / "data"
            root.mkdir()
            reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
            c_ai = reg.create_candidate(
                full_name="Aisha Rao",
                email="aisha@example.com",
                profile={"firstName": "Aisha", "lastName": "Rao", "country": "India"},
                preferences={
                    "target_roles": ["AI Engineer", "LLM Engineer"],
                    "remote_only": True,
                    "excluded_employers": ["BlockedCorp"],
                    "allowed_platforms": ["wellfound", "ats"],
                },
            )
            c_sup = reg.create_candidate(
                full_name="Jordan Lee",
                email="jordan@example.com",
                profile={"firstName": "Jordan", "lastName": "Lee", "country": "Canada"},
                preferences={
                    "target_roles": ["Customer Support Specialist"],
                    "target_countries": ["Canada"],
                    "remote_only": False,
                },
            )

            stats = ingest_shared_jobs(
                reg,
                [
                    {
                        "source_platform": "wellfound",
                        "title": "Senior AI Engineer (Remote)",
                        "employer": "NovaAI",
                        "employer_domain": "novaai.dev",
                        "url": "https://jobs.smartrecruiters.com/NovaAI/9001?utm_source=wf",
                        "location": "Remote",
                        "remote_eligible": True,
                    },
                    {
                        "source_platform": "wellfound",
                        "title": "AI Engineer",
                        "employer": "BlockedCorp",
                        "url": "https://boards.greenhouse.io/blocked/jobs/1",
                        "location": "Remote",
                        "remote_eligible": True,
                    },
                    {
                        "source_platform": "indeed",
                        "title": "Customer Support Specialist",
                        "employer": "MapleCloud",
                        "url": "https://nordic.teamtailor.com/jobs/777",
                        "location": "Toronto, Canada",
                        "remote_eligible": False,
                    },
                    {
                        "source_platform": "wellfound",
                        "title": "Senior AI Engineer - Expired (Job Closed)",
                        "employer": "OldCo",
                        "url": "https://jobs.lever.co/oldco/999",
                        "location": "Remote",
                        "remote_eligible": True,
                    },
                ],
            )
            self.assertEqual(stats["ingested"], 4)
            self.assertEqual(stats["expired"], 1)

            dist1 = distribute_shared_jobs(reg)
            self.assertEqual(dist1[c_ai["candidate_id"]]["queued"], 1)
            self.assertEqual(dist1[c_ai["candidate_id"]]["ats_overflow"], 1)
            self.assertEqual(dist1[c_sup["candidate_id"]]["queued"], 1)
            self.assertEqual(dist1[c_sup["candidate_id"]]["ats_overflow"], 1)

            # Repeated distribution is strictly idempotent
            dist2 = distribute_shared_jobs(reg)
            self.assertEqual(dist2[c_ai["candidate_id"]]["queued"], 0)
            self.assertEqual(dist2[c_sup["candidate_id"]]["queued"], 0)

            ai_items = read_jsonl(str(reg.get_context(c_ai["candidate_id"]).queues_dir / "discovery_queue.jsonl"))
            sup_items = read_jsonl(str(reg.get_context(c_sup["candidate_id"]).queues_dir / "discovery_queue.jsonl"))
            self.assertEqual([x["company"] for x in ai_items], ["NovaAI"])
            self.assertEqual([x["company"] for x in sup_items], ["MapleCloud"])
            ok_bad, why_bad = matches_candidate_preferences(
                {"employer": "BlockedCorp", "title": "AI Engineer", "remote_eligible": True},
                {"excluded_employers": ["BlockedCorp"], "target_roles": ["AI Engineer"]},
            )
            self.assertFalse(ok_bad)
            self.assertIn("excluded_employer", why_bad)

    def test_shared_jobs_api_endpoints_require_auth_and_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            reg = CandidateRegistry(data_dir=data_dir, repo_root=Path(tmp))
            c1 = reg.create_candidate(full_name="Test Candidate", email="t@example.com", preferences={"target_roles": ["AI Engineer"]})

            class _Handler(AutoApplyWebHandler):
                pass

            _Handler.data_dir = data_dir
            _Handler.admin_token = "tok-shared-1028"
            srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(f"http://127.0.0.1:{port}/api/shared-jobs")
                self.assertEqual(ctx.exception.code, 401)
                ctx.exception.close()

                headers = {"Authorization": "Bearer tok-shared-1028", "Content-Type": "application/json"}
                req_ing = Request(
                    f"http://127.0.0.1:{port}/api/shared-jobs/ingest",
                    data=json.dumps(
                        {
                            "jobs": [
                                {
                                    "source_platform": "wellfound",
                                    "title": "AI Engineer",
                                    "employer": "OpenVec",
                                    "url": "https://jobs.smartrecruiters.com/OpenVec/111",
                                    "location": "Remote",
                                    "remote_eligible": True,
                                }
                            ]
                        }
                    ).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_ing) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                self.assertTrue(body["ok"])
                self.assertEqual(body["ingested"], 1)

                req_dist = Request(
                    f"http://127.0.0.1:{port}/api/shared-jobs/distribute",
                    data=json.dumps({}).encode("utf-8"),
                    headers=headers,
                    method="POST",
                )
                with urlopen(req_dist) as resp2:
                    dist_body = json.loads(resp2.read().decode("utf-8"))
                self.assertTrue(dist_body["ok"])
                self.assertEqual(dist_body["distribution"][c1["candidate_id"]]["queued"], 1)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_smartrecruiters_registered_and_runner_modularized(self) -> None:
        from core.common.form_filler import _option_matches, resolve_field_answer
        from core.platforms.ats.smartrecruiters import _normalize_smartrecruiters_url

        self.assertTrue(is_supported_ats("smartrecruiters"))
        self.assertEqual(
            _normalize_smartrecruiters_url("https://api.smartrecruiters.com/v1/companies/CDPROJEKTRED/postings/744000165"),
            "https://jobs.smartrecruiters.com/CDPROJEKTRED/744000165",
        )
        for fn in (_run_card_board, run_dice, run_builtin, run_linkedin, run_mygreenhouse, run_aggregator):
            self.assertTrue(callable(fn))
        self.assertLess(len(Path("scripts/run.py").read_text(encoding="utf-8").splitlines()), 1450)
        self.assertEqual(resolve_field_answer("DEPT® Privacy Statement*", {}, {}), "Yes")
        self.assertEqual(resolve_field_answer("Earliest start date*", {}, {}), "Immediately")
        self.assertEqual(resolve_field_answer("When could you start?", {}, {}), "Immediately")
        self.assertTrue(_option_matches("4-6 years", "5"))
        self.assertTrue(_option_matches("3+ years", "4"))


if __name__ == "__main__":
    unittest.main()
