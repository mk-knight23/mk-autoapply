"""Tests for wiring browserless discovery into the daily routine / maintenance tick."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.discovery.providers.base import DiscoveryRequest, DiscoveryResult
from core.discovery.providers.official_ats import OfficialAtsProvider, _unfiltered_board_rows
from core.discovery.providers.registry import ProviderRegistry
from core.discovery.routine_step import (
    governor_admission,
    load_ats_boards,
    run_browserless_discovery,
    summary_line,
)
from core.discovery.schema import normalize_job


class FakeGovernor:
    def __init__(self, state: str = "green"):
        self.state = state
        self.samples = 0

    def sample(self, *a, **kw):
        self.samples += 1
        return self.state

    def allows_new_discovery(self) -> bool:
        return self.state in ("green", "yellow", "recovery")


class FakeManager:
    def __init__(self, jobs):
        self.jobs = jobs
        self.request = None

    def discover(self, request: DiscoveryRequest, *, provider=None):
        self.request = request
        res = DiscoveryResult(provider="official_ats", jobs=list(self.jobs), stats={"boards": len(request.boards)}, elapsed_sec=0.01)
        return res, {"provider": "official_ats", "selection": "fake", "jobs": len(self.jobs)}


def _write_config(root: Path) -> Path:
    cfg = root / "config.yaml"
    cfg.write_text(
        "ats_boards:\n"
        "  greenhouse:\n    - acme\n    - beta\n    - acme\n"
        "  lever:\n    - gamma\n"
        "  ashby:\n    - delta\n",
        encoding="utf-8",
    )
    return cfg


class LoadBoardsTests(unittest.TestCase):
    def test_load_ats_boards_dedupes_filters_and_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = _write_config(root)
            boards = load_ats_boards(cfg)
            self.assertEqual(boards, [
                {"ats": "greenhouse", "slug": "acme"},
                {"ats": "greenhouse", "slug": "beta"},
                {"ats": "lever", "slug": "gamma"},
                {"ats": "ashby", "slug": "delta"},
            ])
            self.assertEqual(len(load_ats_boards(cfg, families=["lever"])), 1)
            self.assertEqual(len(load_ats_boards(cfg, max_boards=2)), 2)
            self.assertEqual(load_ats_boards(root / "missing.yaml"), [])


class GovernorAdmissionTests(unittest.TestCase):
    def test_admission_follows_governor_state(self):
        gov = FakeGovernor("green")
        cb = governor_admission(gov)
        self.assertTrue(cb())
        gov.state = "red"
        self.assertFalse(cb())
        self.assertEqual(gov.samples, 2)

    def test_provider_registry_propagates_admission(self):
        calls = {"n": 0}

        def admit():
            calls["n"] += 1
            return True

        reg = ProviderRegistry(admission=admit)
        for name in ("official_ats", "httpx", "crawl4ai"):
            self.assertIs(reg.get(name).admission, admit)
        self.assertIsNone(getattr(reg.get("scrapling"), "admission", None))


class RoutineStepTests(unittest.TestCase):
    def _jobs(self):
        return [
            normalize_job({"title": "AI Engineer", "url": "https://boards.greenhouse.io/acme/jobs/1", "company": "Acme"}, provider="official_ats", source_platform="greenhouse"),
            normalize_job({"title": "Cloud Support Engineer", "url": "https://boards.greenhouse.io/acme/jobs/2", "company": "Acme", "location": "Remote"}, provider="official_ats", source_platform="greenhouse"),
        ]

    def test_stop_file_skips_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_config(root)
            (root / "STOP").write_text("stop\n", encoding="utf-8")
            report = run_browserless_discovery(root=root, manager=FakeManager([]), governor=FakeGovernor())
            self.assertEqual(report["skipped"], "stop_file_present")
            self.assertFalse(report["apply"])

    def test_dry_run_does_not_touch_catalog_or_registry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_config(root)
            mgr = FakeManager(self._jobs())
            report = run_browserless_discovery(root=root, manager=mgr, governor=FakeGovernor())
            self.assertTrue(report["dry_run"])
            self.assertEqual(report["boards"], 4)
            self.assertEqual(report["jobs"], 2)
            self.assertEqual(report["provider"], "official_ats")
            self.assertEqual(report["governor"], "green")
            self.assertEqual(report["by_ats"], {"greenhouse": 2})
            self.assertEqual(report["remote"], 1)
            # request shape: unfiltered shared catalog crawl across all families
            self.assertEqual(mgr.request.kind, "ats_boards")
            self.assertTrue(mgr.request.extra["all_titles"])
            self.assertEqual(len(mgr.request.boards), 4)
            self.assertNotIn("catalog", report)
            self.assertTrue(Path(report["report_file"]).is_file())
            self.assertIn("DRY-RUN", summary_line(report))
            # no registry created / no shared job files written
            self.assertFalse((root / "shared").exists())

    def test_apply_ingests_into_shared_catalog_and_distributes_safely(self):
        from core.candidates.storage import CandidateRegistry

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "live"
            root.mkdir()
            _write_config(root)
            data = Path(tmp) / "data"
            with mock.patch.dict(os.environ, {"HOME": tmp}):
                reg = CandidateRegistry(data_dir=data, repo_root=root)
                report = run_browserless_discovery(
                    root=root, data_root=data, apply=True, distribute=True,
                    manager=FakeManager(self._jobs()), governor=FakeGovernor(),
                )
            self.assertFalse(report["dry_run"])
            self.assertTrue(report["apply"])
            self.assertEqual(report["catalog"]["valid"], 2)
            self.assertEqual(report["catalog"]["new"], 2)
            self.assertEqual(report["catalog"]["ingest"]["ingested"], 2)
            self.assertIn("distribution", report)
            rows = reg.list_shared_jobs(include_expired=False, limit=20)
            self.assertEqual(len(rows), 2)
            self.assertIn("APPLIED", summary_line(report))

    def test_red_governor_still_reports_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_config(root)
            report = run_browserless_discovery(root=root, manager=FakeManager(self._jobs()), governor=FakeGovernor("red"))
            self.assertEqual(report["governor"], "red")


class OfficialAtsUnfilteredTests(unittest.TestCase):
    def test_unfiltered_rows_keep_non_ai_titles(self):
        class Resp:
            status_code = 200

            def json(self):
                return {"jobs": [
                    {"title": "AI Engineer", "absolute_url": "https://boards.greenhouse.io/acme/jobs/1", "id": 1, "location": {"name": "Remote "}, "updated_at": "2026-12-20"},
                    {"title": "Cloud Support Engineer", "absolute_url": "https://boards.greenhouse.io/acme/jobs/2", "id": 2, "location": {"name": "Pune"}},
                ]}

        with mock.patch("scripts.scrape.scrape_ats_boards._board_get", return_value=Resp()):
            rows = _unfiltered_board_rows("greenhouse", "acme")
        self.assertEqual(sorted(r["title"] for r in rows), ["AI Engineer", "Cloud Support Engineer"])
        self.assertEqual(rows[0]["requisition_id"], "1")

    def test_provider_all_titles_uses_unfiltered_path(self):
        # A fake fetcher always classifies as custom, so all_titles falls back to calling it with None
        seen = {}

        def fetcher(ats, slug, keywords):
            seen["keywords"] = keywords
            return [{"title": "Cloud Support Engineer", "url": f"https://boards.greenhouse.io/{slug}/jobs/9", "company": slug.title()}]

        prov = OfficialAtsProvider(fetcher=fetcher)
        res = prov.discover(DiscoveryRequest(kind="ats_boards", boards=[{"ats": "greenhouse", "slug": "acme"}], extra={"all_titles": True}))
        self.assertIsNone(seen["keywords"])
        self.assertEqual(len(res.jobs), 1)
        self.assertEqual(res.jobs[0].title, "Cloud Support Engineer")

    def test_unfiltered_board_rows_rejects_unknown_family(self):
        with self.assertRaises(ValueError):
            _unfiltered_board_rows("workday", "x")


class MaintenanceAndRoutineWiringTests(unittest.TestCase):
    def test_maintenance_tick_browserless_flag_dry_run(self):
        from scripts.ops.maintenance_tick import run_maintenance

        captured = {}

        def fake_run(**kwargs):
            captured.update(kwargs)
            return {"dry_run": True, "boards": 0, "jobs": 0, "provider": "official_ats", "error_count": 0, "governor": "green", "elapsed_sec": 0.0}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "live"
            root.mkdir()
            with mock.patch("core.discovery.routine_step.run_browserless_discovery", side_effect=fake_run):
                report = run_maintenance(root, apply=True, browserless_discovery=True, data_roots=[str(Path(tmp) / "data")])
        self.assertTrue(captured["apply"] is False)  # dry-run unless --browserless-apply
        self.assertFalse(captured["distribute"])
        self.assertIn("browserless_discovery", report)
        self.assertIn("summary", report["browserless_discovery"])

    def test_maintenance_tick_browserless_apply_and_distribute_flags(self):
        from scripts.ops.maintenance_tick import run_maintenance

        captured = {}

        def fake_run(**kwargs):
            captured.update(kwargs)
            return {"apply": True, "distribute": True, "boards": 1, "jobs": 1, "provider": "official_ats", "error_count": 0, "governor": "green", "elapsed_sec": 0.0}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "live"
            root.mkdir()
            with mock.patch("core.discovery.routine_step.run_browserless_discovery", side_effect=fake_run):
                run_maintenance(root, apply=True, browserless_discovery=True, browserless_distribute=True, browserless_max_boards=5)
        self.assertTrue(captured["apply"])
        self.assertTrue(captured["distribute"])
        self.assertEqual(captured["max_boards"], 5)

    def test_routine_status_skips_browserless_discovery(self):
        import importlib.util

        root_repo = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("routine_mod", root_repo / "scripts" / "ops" / "routine.py")
        routine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(routine)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "logs").mkdir()
            with mock.patch.object(routine, "ROOT", tmp_root), \
                 mock.patch.object(routine, "ps_snapshot", return_value=""), \
                 mock.patch("sys.argv", ["routine.py", "--status", "--platforms", "linkedin", "--browserless-discovery"]):
                rc = routine.main()
            self.assertEqual(rc, 0)
            log = (tmp_root / "logs" / "routine.log").read_text(encoding="utf-8")
            self.assertIn("browserless   discovery: skipped (--status report only)", log)


if __name__ == "__main__":
    unittest.main()
