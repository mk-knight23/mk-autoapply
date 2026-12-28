"""Tests for the five-candidate pilot preparation (roster, scheduler recovery, simulation, console)."""

from __future__ import annotations

import csv
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from core.candidates import CandidateRegistry, run_scheduler_tick
from scripts.ops.pilot_roster import _ledger_stats, build_roster
from scripts.ops.pilot_simulate import run_simulation

REPO = Path(__file__).resolve().parents[1]


def _write_csv(path: Path, rows: list[list[str]]) -> None:
    path.write_text("timestamp,platform,job_id,title,company,url,status,reason,application_id\n", encoding="utf-8")
    with path.open("a", encoding="utf-8", newline="") as handle:
        w = csv.writer(handle)
        for r in rows:
            w.writerow(r)


class PilotRosterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.data_dir = root / "data"
        self.legacy_root = root / "legacy"
        self.legacy_root.mkdir(parents=True, exist_ok=True)

        # legacy owner root (MK-0001)
        (self.legacy_root / "profile.json").write_text(json.dumps({
            "fullName": "Owner Test", "email": "owner@example.com", "phone": "+91 90000 00000",
            "city": "Pune", "country": "India", "headline": "AI Engineer", "yearsOfExperience": "3",
            "currentCompany": "Test Co", "degree": "B.Tech", "education": [{"degree": "B.Tech"}],
        }), encoding="utf-8")
        (self.legacy_root / "answers.json").write_text(json.dumps({"First name": "Owner"}), encoding="utf-8")
        (self.legacy_root / "resume.pdf").write_bytes(b"%PDF-1.4 test\n%%EOF\n")
        (self.legacy_root / "STOP").write_text("stop\n", encoding="utf-8")
        _write_csv(self.legacy_root / "applications.csv", [
            ["2026-12-20T10:00:00+00:00", "ziprecruiter", "j1", "t", "c", "https://x.invalid/1", "submitted", "", ""],
            ["2026-12-20T10:01:00+00:00", "mygreenhouse", "j2", "t", "c", "https://x.invalid/2", "submitted", "", ""],
            ["2026-12-20T10:02:00+00:00", "ats", "j3", "t", "c", "https://x.invalid/3", "submitted", "", ""],
            ["2026-12-20T10:03:00+00:00", "ziprecruiter", "j4", "t", "c", "https://x.invalid/4", "skipped", "duplicate", ""],
        ])

        # registry candidates
        self.reg = CandidateRegistry(data_dir=self.data_dir, repo_root=root)
        self.reg.create_candidate(candidate_id="MK-0002", full_name="Registry Two", email="two@example.com",
                                  profile={"fullName": "Registry Two", "email": "two@example.com", "phone": "+91 90000 11111",
                                           "city": "Pune", "country": "India", "yearsOfExperience": "4",
                                           "headline": "Data Engineer", "skills": ["SQL"],
                                           "experience": [{"company": "X"}], "education": [{"degree": "B.E"}]},
                                  preferences={"target_roles": ["Data Engineer"], "daily_limit": 25},
                                  answers={"First name": "Two"},
                                  authorization={"status": "partial_consent", "liveApplyAllowed": False}, daily_limit=25)
        (self.reg.get_context("MK-0002").resumes_dir / "cv.pdf").write_bytes(b"%PDF-1.4 x\n%%EOF\n")
        self.reg.create_candidate(candidate_id="MK-0004", full_name="Draft Four", email="",
                                  profile={"fullName": "Draft Four", "phone": "7875638594", "draft": True,
                                           "targetRoles": ["Automation Engineer"], "skillsFromTeamPortfolio": ["Python"],
                                           "emailRouting": {"proposedTemp": "musharraf@mkazi.live", "ownership": "operator-temporary"}},
                                  preferences={"target_roles": ["Automation Engineer"], "draft": True},
                                  answers={}, authorization={"status": "pending", "liveApplyAllowed": False}, daily_limit=20)
        (self.reg.get_context("MK-0004").stop_file.write_text("stop\n", encoding="utf-8"))

        pilot = self.data_dir / "pilot"
        pilot.mkdir(parents=True, exist_ok=True)
        (pilot / "email_routing.json").write_text(json.dumps({"routes": [
            {"candidate_id": "MK-0001", "address": "owner@example.com", "ownership": "candidate-owner-confirmed",
             "status": "active-historical", "active": True, "candidate_confirmed": True},
            {"candidate_id": "MK-0002", "address": "two@example.com", "ownership": "candidate-owned-confirmed",
             "status": "historical-only", "active": False, "candidate_confirmed": True},
            {"candidate_id": "MK-0004", "address": "", "proposed_address": "musharraf@mkazi.live",
             "ownership": "operator-temporary-proposed", "status": "inactive", "active": False, "candidate_confirmed": False},
        ], "policy": {"isolation": "test"}}), encoding="utf-8")
        (pilot / "outcomes.json").write_text(json.dumps({"candidates": {"MK-0002": {"interviews_scheduled": 2}}}), encoding="utf-8")
        (pilot / "pending_questions.json").write_text(json.dumps({"MK-0004": ["Which email should we use?"]}), encoding="utf-8")
        (pilot / "portal_inventory_notes.json").write_text(json.dumps({
            "MK-0002": {"configured_platforms": ["linkedin", "indeed"], "note": "to be checked"},
        }), encoding="utf-8")

    def test_ledger_stats(self) -> None:
        stats = _ledger_stats(self.legacy_root / "applications.csv")
        self.assertEqual(stats["events"], 4)
        self.assertEqual(stats["submitted"], 3)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(stats["platforms_submitted"], {"ziprecruiter": 1, "mygreenhouse": 1, "ats": 1})

    def test_roster_builds_all_five_style_records(self) -> None:
        roster = build_roster(self.data_dir, self.legacy_root)
        ids = [c["candidate_id"] for c in roster["candidates"]]
        self.assertEqual(ids, ["MK-0001", "MK-0002", "MK-0004"])
        by_id = {c["candidate_id"]: c for c in roster["candidates"]}

        owner = by_id["MK-0001"]
        self.assertEqual(owner["applications"]["submitted"], 3)
        self.assertTrue(owner["stopped"])
        self.assertEqual(owner["email_route"]["address"], "owner@example.com")
        self.assertEqual(owner["portal_inventory"]["platforms"]["ziprecruiter"]["status"], "existing-verified")
        self.assertEqual(owner["portal_inventory"]["platforms"]["greenhouse"]["status"], "existing-verified")  # ats -> greenhouse
        self.assertEqual(owner["portal_inventory"]["platforms"]["linkedin"]["status"], "candidate-confirmation-required")

        two = by_id["MK-0002"]
        self.assertEqual(two["authorization"]["status"], "partial_consent")
        self.assertEqual(two["outcomes"], {"interviews_scheduled": 2})
        self.assertTrue(two["email_route"]["active"] is False)
        # email route is candidate-confirmed even though the handler is not connected
        self.assertTrue(two["completeness"]["checks"]["email_route_confirmed"])
        self.assertEqual(two["portal_inventory"]["platforms"]["linkedin"]["status"], "authentication-required")
        self.assertEqual(two["completeness"]["checks"]["resume"], True)

        four = by_id["MK-0004"]
        self.assertTrue(four["draft"])
        self.assertEqual(four["email_route"]["proposed"], "musharraf@mkazi.live")
        self.assertFalse(four["email_route"]["candidate_confirmed"])
        self.assertFalse(four["completeness"]["checks"]["candidate_email"])
        self.assertFalse(four["completeness"]["checks"]["email_route_confirmed"])
        self.assertEqual(four["portal_inventory"]["platforms"]["email"]["status"], "candidate-confirmation-required")
        self.assertEqual(four["portal_inventory"]["platforms"]["greenhouse"]["status"], "not-required")
        self.assertEqual(four["pending_questions"], ["Which email should we use?"])
        self.assertLess(four["completeness"]["percent"], 60)

    def test_roster_never_requires_network_and_is_json_serialisable(self) -> None:
        roster = build_roster(self.data_dir, self.legacy_root)
        json.dumps(roster)  # no non-serialisable values


class SchedulerCrashRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.reg = CandidateRegistry(data_dir=root / "data", repo_root=root)
        for cid in ("MK-0002", "MK-0003"):
            self.reg.create_candidate(candidate_id=cid, full_name=f"Synthetic {cid}", email=f"{cid}@example.com",
                                      profile={"fullName": f"Synthetic {cid}", "email": f"{cid}@example.com"},
                                      authorization={"status": "approved", "liveApplyAllowed": False}, daily_limit=3)
            self.reg.upsert_schedule(cid, enabled=True, mode="dry_run", daily_limit=3, timezone_name="UTC",
                                     allowed_platforms=["ats"], start_hour=0, end_hour=23,
                                     working_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"])

    def test_failing_worker_does_not_abort_the_tick(self) -> None:
        executed: list[str] = []

        def executor(ctx, sched):
            if ctx.candidate_id == "MK-0002":
                raise RuntimeError("boom")
            executed.append(ctx.candidate_id)
            return 0

        results = run_scheduler_tick(self.reg, executor=executor)
        by_cid = {r["candidate_id"]: r for r in results}
        self.assertEqual(by_cid["MK-0002"]["reason"], "runner_error:RuntimeError")
        self.assertFalse(by_cid["MK-0002"]["executed"])
        self.assertTrue(by_cid["MK-0003"]["executed"])
        self.assertEqual(executed, ["MK-0003"])
        sched = self.reg.get_schedule("MK-0002")
        self.assertIn("runner_error", json.dumps(sched.get("last_result") or {}))


class PilotSimulationTests(unittest.TestCase):
    def test_two_candidate_simulation_passes_all_scenarios(self) -> None:
        result = run_simulation(candidates=2, delay=0.001)
        sc = result["scenarios"]
        self.assertEqual(len(sc["five_eligible"]["executed"]), 2)
        self.assertTrue(sc["five_eligible"]["within_two_worker_budget"])
        self.assertTrue(sc["five_eligible"]["isolation"]["distinct_cdp_ports"])
        self.assertTrue(sc["lru_order"]["oldest_first"])
        self.assertTrue(sc["tick_lock"]["locked"])
        self.assertEqual(result["browser_processes_launched"], 0)


class RosterConsoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        data_dir = root / "data"
        reg = CandidateRegistry(data_dir=data_dir, repo_root=root)
        reg.create_candidate(candidate_id="MK-0002", full_name="Console Two", email="c2@example.com",
                             profile={"fullName": "Console Two", "email": "c2@example.com"},
                             authorization={"status": "pending", "liveApplyAllowed": False}, daily_limit=20)
        from scripts.web.web_server import AutoApplyWebHandler

        handler_cls = type("RosterTestHandler", (AutoApplyWebHandler,), {"data_dir": str(data_dir), "admin_token": "t0ken"})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _get(self, path: str, headers: dict | None = None, follow: bool = True):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        if follow:
            opener = urllib.request.build_opener()
        else:
            opener = urllib.request.build_opener(type("NoRedirect", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a, **k: None}))
        try:
            with opener.open(req, timeout=20) as resp:
                return resp.status, resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", "replace")

    def test_roster_api_and_page_require_auth(self) -> None:
        code, _ = self._get("/api/roster")
        self.assertEqual(code, 401)
        code, _ = self._get("/roster", follow=False)
        self.assertEqual(code, 302)

        code, body = self._get("/api/roster", {"Authorization": "Bearer t0ken"})
        self.assertEqual(code, 200)
        payload = json.loads(body)
        self.assertTrue(payload["ok"])
        ids = [c["candidate_id"] for c in payload["candidates"]]
        self.assertIn("MK-0002", ids)
        self.assertIn("MK-0001", ids)  # legacy owner root contributes

        code, html = self._get("/roster", {"Authorization": "Bearer t0ken"})
        self.assertEqual(code, 200)
        self.assertIn("Pilot roster", html)
        self.assertIn("/api/roster", html)


if __name__ == "__main__":
    unittest.main()
