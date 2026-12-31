"""Mandatory 20-invariant campaign regression suite (TEST 01 through TEST 20).

Verifies non-blocking platform parallelism, HITL tab protection, discovery-to-apply
routing, atomic job claims, job-level dedup, personal-tab safety, checkpoint &
unknown-outcome safety, strict candidate allowlist isolation, and evidence accounting
using isolated temporary directories and mocked/fixture pages (zero live submits).
"""

from __future__ import annotations

import concurrent.futures
import csv
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from core.browser.tab_manager import TabLimits, TabManager, TabState
from core.candidates.allowlist import is_candidate_blocked
from core.common import company_guard, human_intervention as HI, lifecycle
from core.verification import reservations
from core.common.retry_policy import build_ats_exclusion_set
from core.orchestration import dashboard as dash
from core.orchestration.config import ExecutionConfig
from core.orchestration.resources import ResourceGovernor, ResourceSnapshot, ResourceThresholds
from core.orchestration.supervisor import Supervisor
from core.orchestration.workers import WorkerSpec, build_workers, ordered_apply_workers
from core.platforms import portal_handoff
from core.platforms.ats import human_gate, overflow
from core.common.page_recovery import PageCheckpoint


def _script_worker(wid: str, sleep_s: float = 0.25, *, kind: str = "apply", platform: str = "ats", rc: int = 0) -> WorkerSpec:
    code = f"import sys, time; time.sleep({sleep_s}); sys.exit({rc})"
    return WorkerSpec(
        id=wid, label=wid, kind=kind, platform=platform,
        argv=(sys.executable, "-c", code), uses_browser=False,
    )


class _DummyLocator:
    def __init__(self, count: int = 0, text: str = ""):
        self._count = count
        self._text = text
        self.first = self

    def count(self) -> int:
        return self._count

    def is_visible(self, timeout: int = 0) -> bool:
        return self._count > 0

    def click(self, timeout: int = 0) -> None:
        return None

    def inner_text(self, timeout: int = 0) -> str:
        return self._text


class _DummyPage:
    def __init__(self, url: str = "https://example.com/job/1", title: str = "Job", window_name: str = ""):
        self.url = url
        self._title = title
        self._window_name = window_name
        self.closed = False
        self.context = None

    def is_closed(self) -> bool:
        return self.closed

    def close(self) -> None:
        self.closed = True

    def title(self) -> str:
        return self._title

    def evaluate(self, script: str, *args):
        if "window.name" in script and not args:
            return self._window_name
        if "window.name =" in script and args:
            self._window_name = str(args[0])
            return None
        return ""

    def locator(self, _sel: str):
        return _DummyLocator(0)

    def goto(self, *_a, **_kw) -> None:
        return None

    def wait_for_timeout(self, _ms: int) -> None:
        return None


class _DummyContext:
    def __init__(self, pages: list[_DummyPage] | None = None):
        self.pages = list(pages or [])
        for p in self.pages:
            p.context = self


class CampaignInvariantsTest(unittest.TestCase):
    # TEST 01: Indeed login requirement does not stop ZipRecruiter
    def test_01_indeed_login_does_not_stop_ziprecruiter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [
                _script_worker("indeed", 0.1, platform="indeed", rc=2),
                _script_worker("ziprecruiter", 0.25, platform="ziprecruiter", rc=0),
            ]
            cfg = ExecutionConfig(worker_restart_limit=0, application_tab_concurrency=2,
                                  max_active_application_tabs=2, fail_independently=True,
                                  resource_guard=False)
            sup = Supervisor(root, execution=cfg, workers=workers, allow_existing=True,
                             tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            self.assertEqual(sup.run(), 0)
            st = json.loads((root / "logs/orchestrator/state.json").read_text())["workers"]
            self.assertEqual(st["indeed"]["state"], "failed")
            self.assertEqual(st["ziprecruiter"]["state"], "completed")

    # TEST 02: Ashby CAPTCHA preserves tab & releases lane while Greenhouse/Lever continue
    def test_02_ashby_captcha_preserves_tab_while_gh_and_lever_continue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {
                "MK_INTERVENTION_ROOT": str(root / "interventions"),
                "MK_NONBLOCKING_INTERVENTION": "1",
                "MK_CANDIDATE": "MK-0001",
            }):
                page = _DummyPage("https://jobs.ashbyhq.com/acme/111/application")
                res = human_gate.handle_result(
                    {"status": "blocked", "reason": "captcha_challenge", "url": page.url},
                    page=page, company="Acme", job_title="AI Engineer", job_url=page.url, family="ashby",
                )
                self.assertEqual(res["status"], "blocked")
                self.assertTrue(res["tab_protected"])
                self.assertFalse(page.closed)
                self.assertTrue(HI.page_is_protected(page))
                self.assertEqual(len(HI.pending()), 1)

            workers = [
                _script_worker("ats-greenhouse", 0.2, platform="ats", rc=0),
                _script_worker("ats-lever", 0.2, platform="ats", rc=0),
            ]
            sup = Supervisor(root, execution=ExecutionConfig(application_tab_concurrency=2, max_active_application_tabs=2, resource_guard=False),
                             workers=workers, allow_existing=True, tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            self.assertEqual(sup.run(), 0)
            st = json.loads((root / "logs/orchestrator/state.json").read_text())["workers"]
            self.assertEqual(st["ats-greenhouse"]["state"], "completed")
            self.assertEqual(st["ats-lever"]["state"], "completed")

    # TEST 03: Wellfound restriction does not stop other platforms
    def test_03_wellfound_restriction_does_not_stop_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [
                _script_worker("wellfound", 0.1, platform="wellfound", rc=2),
                _script_worker("mygreenhouse", 0.2, platform="mygreenhouse", rc=0),
                _script_worker("ats-greenhouse", 0.2, platform="ats", rc=0),
            ]
            cfg = ExecutionConfig(worker_restart_limit=0, application_tab_concurrency=3,
                                  max_active_application_tabs=3, fail_independently=True,
                                  resource_guard=False)
            sup = Supervisor(root, execution=cfg, workers=workers, allow_existing=True,
                             tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            self.assertEqual(sup.run(), 0)
            st = json.loads((root / "logs/orchestrator/state.json").read_text())["workers"]
            self.assertEqual(st["wellfound"]["state"], "failed")
            self.assertEqual(st["mygreenhouse"]["state"], "completed")
            self.assertEqual(st["ats-greenhouse"]["state"], "completed")

    # TEST 04: SimplyHired discovery routes offsite employer URL to direct apply & overflow fallback
    def test_04_simplyhired_routes_offsite_to_direct_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            off_url = "https://boards.greenhouse.io/acme/jobs/12345"
            target_page = _DummyPage(url=off_url)
            src_page = _DummyPage(url="https://www.simplyhired.com/job/xyz")
            src_page.context = _DummyContext([src_page])
            with mock.patch.object(portal_handoff, "_click_apply", return_value=(True, "Apply")), \
                 mock.patch.object(portal_handoff, "_await_apply_tab", return_value=target_page), \
                 mock.patch("core.direct.engine.apply_direct_job", return_value={"status": "submitted", "reason": "greenhouse_submitted"}) as m_direct:
                res = portal_handoff.apply_via_portal(
                    src_page, src_page.url, "simplyhired", {}, {}, send=True,
                    csv_path=str(Path(tmp) / "applications.csv"),
                    job_title="AI Engineer", company="Acme",
                )
            self.assertEqual(res["status"], "submitted")
            self.assertEqual(res["offsite_url"], off_url)
            m_direct.assert_called_once()

    # TEST 05: HiringCafe queue reaches direct_apply_pass and calls apply_direct_job
    def test_05_hiringcafe_routes_to_direct_apply(self):
        from scripts.ops import direct_apply_pass as dap
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            q = root / "portal_hiringcafe.jsonl"
            q.write_text(json.dumps({
                "job_id": "hc-1", "title": "AI Engineer", "company": "Acme",
                "url": "https://boards.greenhouse.io/acme/jobs/999", "posted_at": "2026-12-31",
                "source": "hiringcafe",
            }) + "\n", encoding="utf-8")
            cfg_p = root / "cfg.yaml"
            cfg_p.write_text("target_roles:\n- AI Engineer\n", encoding="utf-8")
            prof_p = root / "profile.json"
            prof_p.write_text(json.dumps({"candidateId": "MK-0001", "fullName": "Kazi Musharraf",
                                          "email": "k@example.com", "phone": "+1 407-537-0672",
                                          "city": "Pune", "country": "India"}), encoding="utf-8")
            ans_p = root / "answers.json"
            ans_p.write_text("{}", encoding="utf-8")
            csv_p = root / "applications.csv"
            dummy_page = _DummyPage()
            dummy_ctx = _DummyContext([dummy_page])

            class _CtxMgr:
                def __enter__(self):
                    return dummy_ctx, dummy_page
                def __exit__(self, *args):
                    return False

            with mock.patch.object(dap, "get_context", return_value=_CtxMgr()), \
                 mock.patch.object(dap, "apply_direct_job", return_value={"status": "submitted", "reason": "ok"}) as m_apply, \
                 mock.patch.object(sys, "argv", [
                     "direct_apply_pass.py", "--queue", str(q), "--config", str(cfg_p),
                     "--profile", str(prof_p), "--answers", str(ans_p),
                     "--csv", str(csv_p), "--unknown", str(root / "unk.json"), "--limit", "5", "--sleep", "0",
                 ]):
                rc = dap.main()
            self.assertEqual(rc, 0)
            m_apply.assert_called_once()
            with csv_p.open(encoding="utf-8") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "submitted")

    # TEST 06: Two workers cannot claim/submit the same vacancy concurrently
    def test_06_atomic_job_claim_prevents_double_submission(self):
        from core.verification.reservations import ReservationStore
        with tempfile.TemporaryDirectory() as tmp:
            store = ReservationStore(Path(tmp) / "res.sqlite3", timeout=15.0)
            store._connect().close()  # initialize schema/WAL once before thread race
            def _claim(i: int):
                ok, _reason, _row = store.claim("MK-0001", "ats:same-job-1", platform="ats", worker_id=f"w{i}")
                return ok
            with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                outcomes = list(ex.map(_claim, range(6)))
            winners = [ok for ok in outcomes if ok]
            self.assertEqual(len(winners), 1)

    # TEST 07: Different suitable vacancies at one company remain eligible under MK_JOB_LEVEL_DEDUP=1
    def test_07_job_level_dedup_allows_sibling_roles_and_blocks_same_req(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "applications.csv"
            with csv_p.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"])
                w.writerow(["2026-12-31T15:00:00", "ats", "job-1", "ML Engineer", "Togetherai",
                            "https://job-boards.greenhouse.io/togetherai/jobs/111", "submitted", "greenhouse_submitted", "111"])
            with mock.patch.dict(os.environ, {"MK_JOB_LEVEL_DEDUP": "1"}):
                same = company_guard.guard_reason("Togetherai", csv_path=csv_p, title="ML Engineer",
                                                  url="https://job-boards.greenhouse.io/togetherai/jobs/111", job_id="job-1", platform="ats")
                sibling = company_guard.guard_reason("Togetherai", csv_path=csv_p, title="Infra Agent Systems Engineer",
                                                     url="https://job-boards.greenhouse.io/togetherai/jobs/222", job_id="job-2", platform="ats")
                self.assertEqual(same, company_guard.REQUISITION_REASON)
                self.assertEqual(sibling, "")

    # TEST 08: Protected HITL tabs survive cleanup AND do not starve _admit
    def test_08_protected_hitl_tabs_survive_cleanup_and_do_not_starve_admit(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = TabManager(tmp, candidate="MK-0001", limits=TabLimits(max_application_tabs_per_candidate=2, max_global_managed_tabs=4))
            t1 = mgr.register_tab(url="https://jobs.lever.co/a/1", kind="application")
            t2 = mgr.register_tab(url="https://jobs.ashbyhq.com/b/2", kind="application")
            mgr.mark_protected(t1)
            mgr.mark_manual_review(t2, reason="unknown_question")
            # Even with 2 HITL tabs held, a new application tab MUST still admit
            t3 = mgr.register_tab(url="https://job-boards.greenhouse.io/c/3", kind="application")
            self.assertTrue(t3)
            mgr.close_completed_tabs()
            rep = mgr.watchdog_sweep(apply=True)
            self.assertIn(t1, rep["protected"])
            self.assertIn(t2, rep["protected"])
            tabs = {r["tab_id"]: r for r in mgr.list_tabs(include_closed=True)}
            self.assertNotEqual(tabs[t1]["state"], TabState.CLOSED.value)
            self.assertNotEqual(tabs[t2]["state"], TabState.CLOSED.value)

    # TEST 09: Completed campaign tabs are automatically closed
    def test_09_completed_campaign_tabs_auto_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = TabManager(tmp, candidate="MK-0001")
            t1 = mgr.register_tab(url="https://job-boards.greenhouse.io/a/1", kind="application")
            mgr.resolve_submission(t1, status="submitted", reason="greenhouse_submitted")
            closed = mgr.close_completed_tabs()
            self.assertIn(t1, closed)
            tabs = {r["tab_id"]: r for r in mgr.list_tabs(include_closed=True)}
            self.assertEqual(tabs[t1]["state"], TabState.CLOSED.value)

    # TEST 10: Personal unregistered browser tabs remain untouched
    def test_10_personal_tabs_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = TabManager(tmp, candidate="MK-0001")
            personal = _DummyPage(url="https://mail.google.com/mail/u/0/#inbox", title="Inbox", window_name="")
            ctx = _DummyContext([personal])
            pg, tid = mgr.claim_reuse(context=ctx)
            self.assertIsNone(pg)
            self.assertEqual(tid, "")
            rep = mgr.repair_registry(apply=True, pages=ctx.pages)
            self.assertEqual(rep.get("repaired", []), [])
            mgr.watchdog_sweep(apply=True)
            mgr.shutdown()
            self.assertFalse(personal.closed)

    # TEST 11: Worker crashes preserve application checkpoints
    def test_11_worker_crash_preserves_checkpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            cp_path = Path(tmp) / "indeed_cp.json"
            cp = PageCheckpoint(cp_path)
            cp.mark("job-1", "in_progress", url="https://indeed.com/job/1")
            cp.mark("job-2", "submitted", url="https://indeed.com/job/2")
            reloaded = PageCheckpoint(cp_path)
            self.assertIn("job-1", reloaded.skip_ids())
            self.assertIn("job-2", reloaded.skip_ids())
            self.assertNotIn("job-3", reloaded.skip_ids())

    # TEST 12: Unknown submission outcomes cannot trigger blind retries
    def test_12_unknown_submission_blocks_retries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            csv_p = root / "applications.csv"
            url = "https://jobs.ashbyhq.com/acme/999"
            with csv_p.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"])
                w.writerow(["2026-12-31T15:00:00", "ats", "ash-999", "AI Eng", "Acme", url, "submission_unknown", "ashby_unknown_result_after_submit", ""])
            excl = build_ats_exclusion_set(csv_p, {}, {})
            self.assertIn("ash-999", excl)
            self.assertEqual(company_guard.guard_reason("Acme", csv_path=csv_p, title="AI Eng", url=url, job_id="ash-999", platform="ats"),
                             company_guard.BLOCK_REASON)
            with mock.patch.dict(os.environ, {"MK_APPLICATION_RESERVATIONS": "1"}):
                ok, _ = reservations.claim_for_run(candidate_id="MK-0001", job_key="ats:ash-999", platform="ats", root=root)
                self.assertTrue(ok)
                reservations.finish_for_run(candidate_id="MK-0001", job_key="ats:ash-999",
                                            new_state=reservations.UNKNOWN_PENDING_REVIEW, reason="ashby_unknown_result_after_submit", root=root)
                ok2, reason2 = reservations.claim_for_run(candidate_id="MK-0001", job_key="ats:ash-999", platform="ats", root=root)
                self.assertFalse(ok2)
                self.assertTrue("unknown" in reason2.lower() or "already" in reason2.lower(), reason2)

    # TEST 13: Workers receive fair execution opportunities
    def test_13_workers_receive_fair_execution(self):
        workers = build_workers({}, send=True)
        ordered = ordered_apply_workers(workers, ["ats-greenhouse", "ats-ashby", "ats-lever", "ziprecruiter", "mygreenhouse", "wellfound"])
        self.assertEqual(len(ordered), 6)
        self.assertEqual([w.id for w in ordered], ["ats-greenhouse", "ats-ashby", "ats-lever", "ziprecruiter", "mygreenhouse", "wellfound"])

    # TEST 14: Unavailable answer pauses/protects only that application without halting worker
    def test_14_unavailable_answer_protects_only_affected_tab(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.dict(os.environ, {
                "MK_INTERVENTION_ROOT": str(root / "interventions"),
                "MK_NONBLOCKING_INTERVENTION": "1",
                "MK_CANDIDATE": "MK-0001",
            }):
                p1 = _DummyPage("https://job-boards.greenhouse.io/glean/jobs/1")
                res = human_gate.handle_result(
                    {"status": "skipped", "reason": "required_field_empty: Custom question", "url": p1.url, "filled": 5},
                    page=p1, company="Glean", job_title="ML Eng", job_url=p1.url, family="greenhouse",
                )
                self.assertEqual(res["status"], "blocked")
                self.assertTrue(HI.page_is_protected(p1))
                self.assertFalse(p1.closed)

    # TEST 15: Other candidate identities cannot enter MK-0001 campaign allowlist
    def test_15_candidate_allowlist_blocks_non_mk0001(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp)
            (d1 / "campaign_allowlist.json").write_text(json.dumps({"allowed": ["MK-0002", "MK-0003"]}), encoding="utf-8")
            with mock.patch.dict(os.environ, {"MK_CAMPAIGN_ALLOWLIST": "MK-0001"}):
                self.assertFalse(is_candidate_blocked([d1], "MK-0001"))
                for other in ("MK-0002", "MK-0003", "MK-0004", "MK-0005"):
                    self.assertTrue(is_candidate_blocked([d1], other))

    # TEST 16: Discovery continues while existing inventory is being applied
    def test_16_discovery_runs_concurrently_with_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [
                _script_worker("apply-1", 0.7, kind="apply", platform="ats"),
                _script_worker("disc-1", 0.7, kind="discovery", platform="hiringcafe"),
            ]
            sup = Supervisor(root, execution=ExecutionConfig(application_tab_concurrency=1, discovery_concurrency=1, resource_guard=False),
                             workers=workers, allow_existing=True, tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            t0 = time.monotonic()
            sup.run()
            self.assertLess(time.monotonic() - t0, 1.35)

    # TEST 17: No platform waits for another platform's entire queue to finish
    def test_17_platforms_run_without_waiting_for_other_queues(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [
                _script_worker("ats-greenhouse", 0.7, kind="apply", platform="ats-gh"),
                _script_worker("ats-ashby", 0.7, kind="apply", platform="ats-ashby"),
                _script_worker("ziprecruiter", 0.7, kind="apply", platform="ziprecruiter"),
            ]
            sup = Supervisor(root, execution=ExecutionConfig(application_tab_concurrency=3, max_active_application_tabs=3, resource_guard=False),
                             workers=workers, allow_existing=True, tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            t0 = time.monotonic()
            sup.run()
            self.assertLess(time.monotonic() - t0, 1.8)

    # TEST 18: Supervisor restart does not duplicate live campaign processes
    def test_18_supervisor_blocks_duplicate_instance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch("core.orchestration.supervisor.find_existing_runner_pids", return_value=[(99999, "supervisor")]):
                sup = Supervisor(root, execution=ExecutionConfig(), workers=[_script_worker("w1", 0.1)],
                                 allow_existing=False, printer=lambda _m: None)
                self.assertNotEqual(sup.run(), 0)

    # TEST 19: Confirmed submission counts only SUBMITTED_CONFIRMED
    def test_19_confirmed_count_excludes_uncertain_and_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_p = Path(tmp) / "applications.csv"
            with csv_p.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"])
                w.writerow(["2026-12-31T15:01:00", "ats", "1", "AI", "A", "https://boards.greenhouse.io/a/1", "submitted", "greenhouse_submitted", "1"])
                w.writerow(["2026-12-31T15:02:00", "ats", "2", "AI", "B", "https://jobs.ashbyhq.com/b/2", "submission_unknown", "ashby_unknown", ""])
                w.writerow(["2026-12-31T15:03:00", "ziprecruiter", "3", "AI", "C", "https://zr.com/3", "skipped", "modal_incomplete_before_submit", ""])
                w.writerow(["2026-12-31T15:04:00", "ziprecruiter", "4", "AI", "D", "https://zr.com/4", "failed", "err", ""])
                w.writerow(["2026-12-31T15:05:00", "indeed", "5", "AI", "E", "https://indeed.com/5", "dry_run", "dry_run", ""])
            summary = dash.summarize_ledger(csv_p, "2026-12-31")
            self.assertEqual(summary["confirmed"], 1)
            self.assertEqual(summary["uncertain"], 1)
            self.assertEqual(summary["skipped"], 1)
            self.assertEqual(summary["failed"], 1)

    # TEST 20: Adaptive memory governor throttles under pressure and recovers cleanly
    def test_20_resource_governor_scales_with_memory_pressure(self):
        gov = ResourceGovernor(
            ResourceThresholds(automation_memory_soft_mb=7000, automation_memory_hard_mb=8500,
                               recovery_stable_samples=2),
        )
        high_pressure = ResourceSnapshot(
            timestamp=1.0, total_memory_mb=16384, available_memory_mb=500,
            available_memory_pct=3.0, cpu_count=10, load_1m=8.0, load_per_core=0.8,
            automation_rss_mb=8700, automation_processes=10, source="test",
        )
        gov.sample(lambda: high_pressure, force=True, record_history=False)
        self.assertEqual(gov.state, "red")
        self.assertEqual(gov.apply_limit(4), 0)
        healthy = ResourceSnapshot(
            timestamp=2.0, total_memory_mb=16384, available_memory_mb=6000,
            available_memory_pct=36.6, cpu_count=10, load_1m=2.0, load_per_core=0.2,
            automation_rss_mb=4000, automation_processes=6, source="test",
        )
        gov.sample(lambda: healthy, force=True, record_history=False)
        self.assertEqual(gov.state, "recovery")
        gov.sample(lambda: healthy, force=True, record_history=False)
        self.assertEqual(gov.state, "green")
        self.assertEqual(gov.apply_limit(4), 4)


if __name__ == "__main__":
    unittest.main()
