"""Tests for parallel campaign orchestration, worker controls and ledger safety."""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

from core.orchestration.config import ExecutionConfig
from core.orchestration.workers import build_workers, ordered_apply_workers
from core.orchestration.supervisor import Supervisor
from core.orchestration import ats_family as atsf
from core.orchestration import dashboard as dash
from scripts.scrape import scrape_ats_boards as sab
from scripts.ops import reconcile_worker as rw


def _make_worker(wid: str, seconds: float, kind: str = "apply", platform: str = "ziprecruiter",
                 rc: int = 0):
    from core.orchestration.workers import WorkerSpec
    code = f"import sys,time; time.sleep({seconds}); sys.exit({rc})"
    return WorkerSpec(id=wid, label=wid.title(), kind=kind, platform=platform,
                      argv=(sys.executable, "-c", code), uses_browser=False)


class ExecutionConfigTest(unittest.TestCase):
    def test_defaults_and_clamping(self):
        cfg = ExecutionConfig.from_config({})
        self.assertEqual(cfg.mode, "parallel")
        self.assertEqual(cfg.application_tab_concurrency, 4)
        self.assertEqual(cfg.per_origin_submission_concurrency, 1)
        raw = {"execution": {
            "mode": "bogus", "discovery_concurrency": 999,
            "application_tab_concurrency": 50, "max_active_application_tabs": 3,
            "per_origin_submission_concurrency": 0, "worker_restart_limit": 99,
            "reconcile_interval_sec": 1, "targets": {"ziprecruiter": "12", "bad": "x"},
        }}
        cfg = ExecutionConfig.from_config(raw)
        self.assertEqual(cfg.mode, "parallel")
        self.assertEqual(cfg.discovery_concurrency, 16)
        self.assertLessEqual(cfg.application_tab_concurrency, 3)
        self.assertEqual(cfg.max_active_application_tabs, 3)
        self.assertEqual(cfg.per_origin_submission_concurrency, 1)
        self.assertEqual(cfg.worker_restart_limit, 10)
        self.assertEqual(cfg.reconcile_interval_sec, 30)
        self.assertEqual(cfg.targets, {"ziprecruiter": 12})


class WorkerRegistryTest(unittest.TestCase):
    def test_twelve_workers_with_expected_modes(self):
        cfg = {"execution": {"targets": {"ziprecruiter": 92, "ats_greenhouse": 98}}}
        workers = build_workers(cfg, candidate="MK-0001", config_path="cfg.yaml", send=True)
        self.assertEqual(len(workers), 12)
        ids = [w.id for w in workers]
        for expected in ("ziprecruiter", "mygreenhouse", "ats-greenhouse", "ats-lever",
                         "ats-ashby", "wellfound", "indeed-discovery", "simplyhired-discovery",
                         "hiringcafe-discovery", "googlejobs-discovery",
                         "direct-career-discovery", "reconciliation"):
            self.assertIn(expected, ids)
        by_id = {w.id: w for w in workers}
        # apply workers submit; discovery workers never pass --send
        self.assertIn("--send", by_id["ziprecruiter"].argv)
        self.assertEqual(by_id["ziprecruiter"].target, 92)
        self.assertIn("--target-sent", by_id["ziprecruiter"].argv)
        self.assertIn("ats_family_worker.py", by_id["ats-greenhouse"].argv[0])
        self.assertIn("--family", by_id["ats-greenhouse"].argv)
        self.assertIn("greenhouse", by_id["ats-greenhouse"].argv)
        self.assertEqual(by_id["ats-greenhouse"].env.get("MK_ELIGIBILITY_SKIP"), "1")
        for wid in ("indeed-discovery", "simplyhired-discovery", "hiringcafe-discovery"):
            self.assertNotIn("--send", by_id[wid].argv)
            self.assertEqual(by_id[wid].kind, "discovery")
        self.assertFalse(by_id["googlejobs-discovery"].supported)
        self.assertFalse(by_id["direct-career-discovery"].supported)
        self.assertEqual(by_id["reconciliation"].kind, "reconcile")

    def test_dry_run_build_never_includes_send(self):
        workers = build_workers({}, send=False)
        apply_workers = [w for w in workers if w.kind == "apply"]
        self.assertTrue(apply_workers)
        for w in apply_workers:
            self.assertNotIn("--send", w.argv)

    def test_apply_priority_order_is_deterministic(self):
        workers = build_workers({}, send=True)
        ordered = ordered_apply_workers(workers, ["weird", "wellfound", "ziprecruiter"])
        self.assertEqual([w.id for w in ordered[:2]], ["wellfound", "ziprecruiter"])
        self.assertEqual(len(ordered), 6)


class SupervisorParallelTest(unittest.TestCase):
    def test_workers_run_concurrently_not_sequentially(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "PAUSE").unlink(missing_ok=True)
            workers = [_make_worker("w1", 0.7, "apply", "p1"), _make_worker("w2", 0.7, "apply", "p2"),
                       _make_worker("w3", 0.7, "apply", "p3")]
            cfg = ExecutionConfig(mode="parallel", application_tab_concurrency=3,
                                  max_active_application_tabs=3, reconcile_interval_sec=30,
                                  resource_guard=False)
            sup = Supervisor(root, execution=cfg, workers=workers, allow_existing=True,
                             tick_interval=0.05, max_seconds=6, printer=lambda _m: None)
            t0 = time.monotonic()
            rc = sup.run()
            elapsed = time.monotonic() - t0
            self.assertEqual(rc, 0)
            self.assertLess(elapsed, 1.8, "three 0.7s workers should overlap (<1.8s), not serialize (~2.1s)")
            state = json.loads((root / "logs" / "orchestrator" / "state.json").read_text())
            self.assertEqual({w["state"] for w in state["workers"].values()}, {"completed"})

    def test_apply_tab_concurrency_is_bounded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [_make_worker(f"a{i}", 0.5, "apply", f"p{i}") for i in range(4)]
            cfg = ExecutionConfig(application_tab_concurrency=2, max_active_application_tabs=2,
                                  resource_guard=False)
            sup = Supervisor(root, execution=cfg, workers=workers, allow_existing=True,
                             tick_interval=0.05, max_seconds=8, printer=lambda _m: None)
            t0 = time.monotonic()
            sup.run()
            elapsed = time.monotonic() - t0
            # two batches of two 0.5s workers
            self.assertGreaterEqual(elapsed, 0.9)
            self.assertLess(elapsed, 1.9)
            state = json.loads((root / "logs" / "orchestrator" / "state.json").read_text())
            self.assertEqual({w["state"] for w in state["workers"].values()}, {"completed"})

    def test_failure_is_independent_and_does_not_stop_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [_make_worker("bad", 0.2, "apply", "p1", rc=1),
                       _make_worker("good", 0.4, "apply", "p2", rc=0)]
            cfg = ExecutionConfig(worker_restart_limit=0, application_tab_concurrency=2,
                                  max_active_application_tabs=2, fail_independently=True,
                                  resource_guard=False)
            sup = Supervisor(root, execution=cfg, workers=workers, allow_existing=True,
                             tick_interval=0.05, max_seconds=5, printer=lambda _m: None)
            self.assertEqual(sup.run(), 0)
            state = json.loads((root / "logs" / "orchestrator" / "state.json").read_text())
            self.assertEqual(state["workers"]["bad"]["state"], "failed")
            self.assertEqual(state["workers"]["good"]["state"], "completed")

    def test_global_pause_prevents_new_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "PAUSE").write_text("paused", encoding="utf-8")
            workers = [_make_worker("w1", 0.2, "apply")]
            sup = Supervisor(root, execution=ExecutionConfig(), workers=workers,
                             allow_existing=True, tick_interval=0.05, max_seconds=0.4,
                             printer=lambda _m: None)
            sup.run()
            state = json.loads((root / "logs" / "orchestrator" / "state.json").read_text())
            self.assertEqual(state["workers"]["w1"]["state"], "pending")

    def test_stop_marker_terminates_stuck_worker_after_grace(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workers = [_make_worker("stuck", 30.0, "apply")]
            sup = Supervisor(root, execution=ExecutionConfig(resource_guard=False), workers=workers,
                             allow_existing=True, tick_interval=0.05, max_seconds=6,
                             stop_grace_sec=0.5, printer=lambda _m: None)
            import threading
            t = threading.Thread(target=sup.run)
            t0 = time.monotonic()
            t.start()
            time.sleep(0.5)
            (root / "STOP").write_text("stop", encoding="utf-8")
            t.join(timeout=5)
            self.assertFalse(t.is_alive(), "supervisor must exit after STOP + grace")
            self.assertLess(time.monotonic() - t0, 3.5)
            state = json.loads((root / "logs" / "orchestrator" / "state.json").read_text())
            self.assertIn(state["workers"]["stuck"]["state"], ("stopped", "completed", "failed"))
            self.assertIsNone(state["workers"]["stuck"]["pid"])

    def test_existing_runner_blocks_new_supervisor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sup = Supervisor(root, execution=ExecutionConfig(), workers=[_make_worker("w1", 0.1)],
                             allow_existing=False, printer=lambda _m: None)
            with mock.patch("core.orchestration.supervisor.find_existing_runner_pids",
                            return_value=[(999, "python scripts/run.py")]):
                self.assertEqual(sup.run(), 4)

    def test_second_supervisor_instance_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = Supervisor(root, execution=ExecutionConfig(), workers=[],
                               allow_existing=True, printer=lambda _m: None)
            self.assertTrue(first._acquire_singleton())
            second = Supervisor(root, execution=ExecutionConfig(), workers=[],
                                allow_existing=True, printer=lambda _m: None)
            self.assertFalse(second._acquire_singleton())
            first._release_singleton()


class AtsFamilyWorkerTest(unittest.TestCase):
    def test_family_from_url(self):
        self.assertEqual(atsf.family_from_url("https://boards.greenhouse.io/acme/jobs/1"), "greenhouse")
        self.assertEqual(atsf.family_from_url("https://jobs.lever.co/acme/x"), "lever")
        self.assertEqual(atsf.family_from_url("https://jobs.ashbyhq.com/acme/x"), "ashby")
        self.assertEqual(atsf.family_from_url("https://example.com/job"), "")

    def test_submitted_today_counts_only_family(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "applications.csv"
            with ledger.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url",
                            "status", "reason", "application_id"])
                w.writerow(["2026-12-23T10:00:00+05:30", "ats", "1", "T", "C",
                            "https://boards.greenhouse.io/acme/jobs/1", "submitted", "", ""])
                w.writerow(["2026-12-23T10:05:00+05:30", "ats", "2", "T", "C",
                            "https://jobs.lever.co/acme/2", "submitted", "", ""])
                w.writerow(["2026-12-23T10:06:00+05:30", "ats", "3", "T", "C",
                            "https://jobs.ashbyhq.com/acme/3", "skipped", "", ""])
                w.writerow(["2026-12-22T10:06:00+05:30", "ats", "4", "T", "C",
                            "https://boards.greenhouse.io/acme/jobs/4", "submitted", "", ""])
            self.assertEqual(atsf.submitted_today_for_family(ledger, "greenhouse", today="2026-12-23"), 1)
            self.assertEqual(atsf.submitted_today_for_family(ledger, "lever", today="2026-12-23"), 1)
            self.assertEqual(atsf.submitted_today_for_family(ledger, "ashby", today="2026-12-23"), 0)

    def test_worker_scrapes_then_applies_with_family_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "applications.csv"
            ledger.write_text("timestamp,platform,job_id,title,company,url,status,reason,application_id\n",
                              encoding="utf-8")
            calls = {"scrape": [], "exec": []}

            def fake_scrape(**kw):
                calls["scrape"].append(kw)
                return {"greenhouse": 3, "lever": 0, "ashby": 0, "total_added": 3, "fetched": 3}

            def fake_exec(cmd, cwd=None):
                calls["exec"].append(cmd)
                return mock.Mock(returncode=0)

            rc = atsf.run_family_worker(
                family="greenhouse", config_path="cfg.yaml", candidate="MK-0001",
                ledger_path=ledger, queue_path=root / "q.jsonl", target_sent=None,
                send=True, max_cycles=1, root=root, execute=fake_exec,
                sleep=lambda _s: None, scrape_fn=fake_scrape,
                stop_fn=lambda: False, pause_fn=lambda: False,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(calls["scrape"][0]["ats_filter"], "greenhouse")
            cmd = calls["exec"][0]
            self.assertIn("--ats-family", cmd)
            self.assertIn("greenhouse", cmd)
            self.assertIn("--send", cmd)

    def test_worker_exits_when_target_already_reached(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = root / "applications.csv"
            ledger.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason,application_id\n"
                + f"{__import__('datetime').datetime.now().astimezone().strftime('%Y-%m-%dT%H:%M:%S%z')},ats,1,T,C,https://boards.greenhouse.io/a/1,submitted,,\n",
                encoding="utf-8")
            called = []
            rc = atsf.run_family_worker(
                family="greenhouse", ledger_path=ledger, target_sent=1, send=True,
                max_cycles=1, root=root, scrape_fn=lambda **k: called.append(k) or {},
                execute=lambda *a, **k: called.append(a),
                stop_fn=lambda: False, pause_fn=lambda: False, sleep=lambda _s: None,
            )
            self.assertEqual(rc, 0)
            self.assertEqual(called, [])


class ReconcileWorkerTest(unittest.TestCase):
    def test_evidence_only_counts_and_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / "logs" / "evidence"
            evidence_dir.mkdir(parents=True)
            shot = evidence_dir / "shot1.png"
            shot.write_bytes(b"png")
            (evidence_dir / "index.jsonl").write_text(
                json.dumps({"url": "https://boards.greenhouse.io/a/jobs/1", "file": str(shot)}) + "\n",
                encoding="utf-8")
            ledger = root / "applications.csv"
            with ledger.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url",
                            "status", "reason", "application_id"])
                w.writerow(["2026-12-23T10:00:00+05:30", "ats", "j1", "AI Eng", "Acme",
                            "https://boards.greenhouse.io/a/jobs/1", "submitted", "", ""])
                w.writerow(["2026-12-23T10:10:00+05:30", "ats", "j2", "AI Eng", "Beta",
                            "https://jobs.lever.co/b/2", "submitted", "", ""])
                w.writerow(["2026-12-23T10:11:00+05:30", "indeed", "j3", "AI Eng", "Gamma",
                            "https://indeed.com/viewjob?jk=3", "skipped", "step_filled_hand_off", ""])
            report = rw.reconcile_rows(ledger, since="2026-12-23",
                                       evidence_index=evidence_dir / "index.jsonl")
            self.assertEqual(report["by_provider"], {"greenhouse": 1})
            self.assertEqual(len(report["held"]), 1)
            self.assertEqual(len(report["assisted"]), 1)
            text = rw.write_report(report, root / "STATUS.md", "2026-12-23")
            self.assertIn("Verified since 2026-12-23 · 1", text)
            self.assertIn("greenhouse — 1/100", text)
            self.assertIn("Unverified — do not retry", text)


class LedgerConcurrencyTest(unittest.TestCase):
    def test_multiprocess_log_application_preserves_every_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = Path(tmp) / "applications.csv"
            worker_code = (
                "import sys; sys.path.insert(0, r'%s');"
                "from core.common.logger import log_application;"
                "[log_application(platform='ziprecruiter', job_id=f'w%s-{i}', title='AI', "
                "company='C', url='u', status='skipped', reason='x', csv_path=r'%s') "
                "for i in range(40)]"
            )
            procs = [
                subprocess.Popen([sys.executable, "-c", worker_code % (ROOT, wid, ledger)],
                                 cwd=str(ROOT))
                for wid in range(6)
            ]
            for p in procs:
                self.assertEqual(p.wait(timeout=60), 0)
            lines = ledger.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines.count("timestamp,platform,job_id,title,company,url,status,reason,application_id"), 1)
            rows = list(csv.DictReader(lines))
            self.assertEqual(len(rows), 240)
            self.assertEqual({len(r) for r in rows}, {9})
            self.assertEqual(len({r["job_id"] for r in rows}), 240)


class DashboardTest(unittest.TestCase):
    def test_render_and_controls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state_dir = root / "logs" / "orchestrator"
            state_dir.mkdir(parents=True)
            state = {
                "schema": "orchestration.v1", "candidate": "MK-0001",
                "supervisor_pid": os.getpid(), "started_at": time.time() - 3600,
                "updated_at": time.time(), "mode": "parallel",
                "concurrency": {"application_tab_concurrency": 4, "discovery_concurrency": 8},
                "workers": {
                    "ziprecruiter": {"id": "ziprecruiter", "kind": "apply", "platform": "ziprecruiter",
                                     "state": "running", "pid": os.getpid(), "attempts": 1,
                                     "target": 92, "log": str(state_dir / "workers" / "zr.log")},
                    "ats-greenhouse": {"id": "ats-greenhouse", "kind": "apply", "platform": "ats",
                                       "state": "running", "pid": os.getpid(), "attempts": 1,
                                       "target": 98, "log": str(state_dir / "workers" / "gh.log")},
                    "reconciliation": {"id": "reconciliation", "kind": "reconcile",
                                       "platform": "reconcile", "state": "idle", "pid": None,
                                       "attempts": 1, "target": None, "log": ""},
                },
            }
            (state_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
            (state_dir / "workers").mkdir(exist_ok=True)
            (state_dir / "workers" / "zr.log").write_text("[ZR sent=1/92 skip=3] submitted: AI @ Acme\n",
                                                          encoding="utf-8")
            ledger = root / "applications.csv"
            with ledger.open("w", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                w.writerow(["timestamp", "platform", "job_id", "title", "company", "url",
                            "status", "reason", "application_id"])
                today = __import__("datetime").date.today().isoformat()
                w.writerow([f"{today}T10:00:00", "ziprecruiter", "1", "AI", "Acme", "u",
                            "submitted", "", ""])
                w.writerow([f"{today}T10:01:00", "ats", "2", "AI", "Beta",
                            "https://boards.greenhouse.io/b/2", "submitted", "", ""])
                w.writerow([f"{today}T10:02:00", "ziprecruiter", "3", "AI", "Gamma", "u",
                            "skipped", "company_already_applied", ""])
            summary = dash.summarize_ledger(ledger, today)
            self.assertEqual(summary["confirmed"], 2)
            self.assertEqual(summary["submitted_by_provider"],
                             {"ziprecruiter": 1, "ats": 1})
            text = dash.render(state, summary,
                               {"supervisor_alive": True, "browser_cdp": True, "cdp_port": 9222,
                                "chrome_procs": 10, "chrome_rss_mb": 500.0, "load_1_5_15": [1, 1, 1]},
                               root=root)
            self.assertIn("ziprecruiter", text)
            self.assertIn("ats-greenhouse", text)
            self.assertIn("apply tabs 2/4", text)
            self.assertIn("submitted by provider", text)
            dash.control(root, "pause")
            self.assertTrue((root / "PAUSE").exists())
            dash.control(root, "resume")
            self.assertFalse((root / "PAUSE").exists())
            dash.control(root, "worker-restart", "ziprecruiter")
            self.assertTrue((state_dir / "workers" / "ziprecruiter.restart").exists())


class ScrapeFamilyFilterTest(unittest.TestCase):
    def test_only_requested_family_is_fetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg.yaml"
            cfg.write_text("ats_boards:\n  greenhouse: [a]\n  lever: [b]\n  ashby: [c]\n",
                           encoding="utf-8")
            called = {"gh": 0, "lv": 0, "ab": 0}

            def gh(slug, title_keywords=None):
                called["gh"] += 1
                return []

            def lv(slug, title_keywords=None):
                called["lv"] += 1
                return []

            def ab(slug, title_keywords=None):
                called["ab"] += 1
                return []

            with mock.patch.object(sab, "fetch_greenhouse_board", gh), \
                 mock.patch.object(sab, "fetch_lever_board", lv), \
                 mock.patch.object(sab, "fetch_ashby_board", ab), \
                 mock.patch.object(sab, "discover_slugs_from_overflow",
                                   return_value={"greenhouse": [], "lever": [], "ashby": []}):
                stats = sab.scrape_ats_boards(queue_path=str(Path(tmp) / "q.jsonl"),
                                              config_path=str(cfg), dry_run=True,
                                              ats_filter="lever")
            self.assertEqual(called, {"gh": 0, "lv": 1, "ab": 0})
            self.assertEqual(stats["total_added"], 0)

    def test_unknown_family_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg.yaml"
            cfg.write_text("ats_boards: {}\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                sab.scrape_ats_boards(queue_path=str(Path(tmp) / "q.jsonl"),
                                      config_path=str(cfg), dry_run=True, ats_filter="workday")


class EligibilitySemanticsTest(unittest.TestCase):
    def test_mk_eligibility_skip_is_a_stricter_filter_not_a_bypass(self):
        from core.common.eligibility import should_skip
        hard = {"verdict": "no_sponsorship"}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MK_ELIGIBILITY_SKIP", None)
            self.assertFalse(should_skip(hard), "default is report-only")
        with mock.patch.dict(os.environ, {"MK_ELIGIBILITY_SKIP": "1"}):
            self.assertTrue(should_skip(hard), "set => skip postings that refuse sponsorship")
            self.assertFalse(should_skip({"verdict": "unknown"}))
            self.assertFalse(should_skip({"verdict": "sponsorship_offered"}))

    def test_run_py_supports_ats_family_filter(self):
        src = (ROOT / "scripts" / "run.py").read_text(encoding="utf-8")
        self.assertIn("--ats-family", src)
        self.assertIn("if _family and ats_kind != _family", src)
        self.assertIn(".ats_run_", src)


if __name__ == "__main__":
    unittest.main()
