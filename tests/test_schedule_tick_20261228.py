"""Tests for scripts/ops/schedule_tick.py (multi-candidate scheduler dry-run CLI)."""

from __future__ import annotations

import contextlib
import csv
import importlib.util
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from core.candidates.storage import CandidateRegistry

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ops" / "schedule_tick.py"
_NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)  # Monday


def _load_module():
    spec = importlib.util.spec_from_file_location("schedule_tick_under_test", _SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


st = _load_module()


class ScheduleTickTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name).resolve()
        self.repo = (self.tmp / "repo").resolve()
        self.repo.mkdir()
        self.canonical = (self.tmp / "canonical-data").resolve()
        self.tmp_home = (self.tmp / "home").resolve()
        self.tmp_home.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _seed(self, data_dir: Path, name: str, cid: str, *, status: str = "approved"):
        reg = CandidateRegistry(data_dir=data_dir, repo_root=self.repo)
        rec = reg.create_candidate(
            full_name=name,
            candidate_id=cid,
            authorization={"status": status},
        )
        reg.upsert_schedule(
            cid,
            enabled=True,
            working_days=["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
            start_hour=0,
            end_hour=23,
            timezone_name="UTC",
            daily_limit=5,
            weekly_limit=20,
            mode="dry_run",
        )
        return reg, rec

    def _write_ledger(self, workspace: Path, rows: list[tuple[str, str]]) -> Path:
        ws = Path(workspace)
        ws.mkdir(parents=True, exist_ok=True)
        path = ws / "applications.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                ["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"]
            )
            for i, (ts, status) in enumerate(rows):
                writer.writerow([ts, "ats", f"J{i}", "Engineer", "ACME", "https://example.test/j", status, "", f"A{i}"])
        return path

    def _snapshot(self, root: Path) -> dict[str, tuple[int, int]]:
        snap: dict[str, tuple[int, int]] = {}
        for path in sorted(root.rglob("*")):
            if path.is_file():
                stat = path.stat()
                snap[str(path.relative_to(root))] = (stat.st_size, stat.st_mtime_ns)
        return snap

    def _dry_run(self, **kwargs):
        with mock.patch.object(Path, "home", return_value=self.tmp_home), mock.patch.dict(
            os.environ, {"MK_DATA_DIR": str(self.canonical)}
        ):
            return st.build_dry_run(self.repo, now_utc=_NOW, **kwargs)

    def _main(self, argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with mock.patch.object(Path, "home", return_value=self.tmp_home), mock.patch.dict(
            os.environ, {"MK_DATA_DIR": str(self.canonical)}
        ):
            with contextlib.redirect_stdout(out):
                rc = st.main(argv)
        return rc, out.getvalue()

    def test_dry_run_reports_counts_and_eligibility_without_writes(self) -> None:
        reg, rec = self._seed(self.canonical, "Alice Candidate", "MK-0002")
        ws = Path(rec["workspace_path"])
        self._write_ledger(
            ws,
            [
                ("2026-12-28T10:00:00+00:00", "submitted"),
                ("2026-12-28T11:00:00+00:00", "submitted"),
                ("2026-12-24T09:00:00+00:00", "submitted"),
                ("2026-12-28T09:00:00+00:00", "skipped"),
            ],
        )
        # Close registry connections so the DB settles before snapshotting.
        del reg
        before = self._snapshot(self.canonical)
        ws_before = self._snapshot(ws)

        payload = self._dry_run()

        self.assertEqual(payload["mode"], "dry_run")
        self.assertTrue(payload["read_only"])
        self.assertEqual(len(payload["roots"]), 1)
        entry = payload["roots"][0]
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(len(entry["candidates"]), 1)
        cand = entry["candidates"][0]
        self.assertEqual(cand["candidate_id"], "MK-0002")
        self.assertEqual(cand["name"], "Alice Candidate")
        self.assertEqual(cand["status"], "active")
        self.assertEqual(cand["context_source"], "readonly_from_registry_row")
        self.assertEqual(cand["schedule"]["enabled"], True)
        self.assertEqual(cand["schedule"]["mode"], "dry_run")
        self.assertEqual(cand["schedule"]["timezone"], "UTC")
        self.assertEqual(cand["schedule"]["daily_limit"], 5)
        self.assertEqual(cand["schedule"]["weekly_limit"], 20)
        self.assertEqual(cand["submissions"]["today"], 2)
        self.assertEqual(cand["submissions"]["week"], 3)
        self.assertEqual(cand["submissions"]["ledger"], "ok")
        self.assertEqual(cand["eligibility"]["eligible"], True)
        self.assertEqual(cand["eligibility"]["reason"], "eligible")

        after = self._snapshot(self.canonical)
        self.assertEqual(before, after)
        self.assertEqual(ws_before, self._snapshot(ws))

    def test_daily_limit_reached_reported(self) -> None:
        reg, rec = self._seed(self.canonical, "Busy Candidate", "MK-0002")
        self._write_ledger(
            Path(rec["workspace_path"]),
            [("2026-12-28T08:00:00+00:00", "submitted")] * 5,
        )
        del reg
        payload = self._dry_run()
        cand = payload["roots"][0]["candidates"][0]
        self.assertEqual(cand["submissions"]["today"], 5)
        self.assertEqual(cand["eligibility"]["eligible"], False)
        self.assertEqual(cand["eligibility"]["reason"], "daily_limit_reached_5/5")

    def test_schedule_disabled_and_paused_status_reasons(self) -> None:
        reg, _ = self._seed(self.canonical, "Paused Candidate", "MK-0002")
        reg.upsert_schedule("MK-0002", enabled=False, mode="dry_run", timezone_name="UTC")
        reg.pause_candidate("MK-0002")
        del reg
        payload = self._dry_run()
        cand = payload["roots"][0]["candidates"][0]
        self.assertEqual(cand["schedule"]["enabled"], False)
        self.assertEqual(cand["eligibility"]["eligible"], False)
        self.assertEqual(cand["eligibility"]["reason"], "candidate_status_paused")

    def test_fair_ordering_least_recently_run_first(self) -> None:
        reg, _ = self._seed(self.canonical, "Ran Recently", "MK-0002")
        self._seed(self.canonical, "Never Ran", "MK-0003")
        reg.mark_schedule_ran("MK-0002", result_json=json.dumps({"returncode": 0}))
        del reg
        payload = self._dry_run()
        ids = [c["candidate_id"] for c in payload["roots"][0]["candidates"]]
        self.assertEqual(ids, ["MK-0003", "MK-0002"])

        limited = self._dry_run(limit=1)
        self.assertEqual([c["candidate_id"] for c in limited["roots"][0]["candidates"]], ["MK-0003"])

    def test_json_output_parses(self) -> None:
        reg, rec = self._seed(self.canonical, "Json Candidate", "MK-0002")
        self._write_ledger(
            Path(rec["workspace_path"]),
            [("2026-12-28T10:00:00+00:00", "submitted")],
        )
        del reg
        rc, out = self._main(
            ["--root", str(self.repo), "--json", "--now", "2026-12-28T12:00:00+00:00"]
        )
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["mode"], "dry_run")
        self.assertEqual(payload["now_utc"], "2026-12-28T12:00:00+00:00")
        cands = payload["roots"][0]["candidates"]
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0]["candidate_id"], "MK-0002")
        self.assertEqual(cands[0]["eligibility"]["eligible"], True)
        self.assertEqual(cands[0]["submissions"]["today"], 1)
        self.assertEqual(cands[0]["context_source"], "readonly_from_registry_row")

    def test_missing_and_corrupt_registry_tolerated(self) -> None:
        # Corrupt canonical registry, missing legacy root (home has candidates dir).
        self.canonical.mkdir(parents=True, exist_ok=True)
        (self.canonical / "registry.sqlite").write_bytes(b"not a sqlite file" * 64)
        legacy = self.tmp_home / ".mk-autoapply-data"
        (legacy / "candidates").mkdir(parents=True)

        with mock.patch.object(Path, "home", return_value=self.tmp_home), mock.patch.dict(
            os.environ, {"MK_DATA_DIR": str(self.canonical)}
        ):
            payload = st.build_dry_run(self.repo, now_utc=_NOW)

        self.assertEqual(len(payload["roots"]), 2)
        bad, missing = payload["roots"]
        self.assertNotEqual(bad["status"], "ok")
        self.assertTrue(bad["error"])
        self.assertEqual(bad["candidates"], [])
        self.assertEqual(missing["status"], "missing")
        self.assertEqual(missing["candidates"], [])

        # --json still works and exits 0
        rc, out = self._main(["--root", str(self.repo), "--json"])
        self.assertEqual(rc, 0)
        parsed = json.loads(out)
        self.assertEqual(len(parsed["roots"]), 2)

        # Table render also tolerates it
        rc, text = self._main(["--root", str(self.repo)])
        self.assertEqual(rc, 0)
        self.assertIn("Scheduler tick (dry_run)", text)

    def test_execute_refuses_missing_registry_and_counts_only(self) -> None:
        self.canonical.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(Path, "home", return_value=self.tmp_home), mock.patch.dict(
            os.environ, {"MK_DATA_DIR": str(self.canonical)}
        ):
            refused = st.execute_roots(self.repo, now_utc=_NOW)
        self.assertEqual(refused["roots"][0]["status"], "refused")
        self.assertEqual(refused["roots"][0]["results"], [])
        self.assertFalse((self.canonical / "registry.sqlite").exists())

    def test_execute_runs_tick_with_counting_executor_no_subprocess(self) -> None:
        self._seed(self.canonical, "Exec Candidate", "MK-0002")
        calls: list[str] = []

        def _boom(*args, **kwargs):  # pragma: no cover - only runs on regression
            calls.append("subprocess")
            raise AssertionError("--execute must not spawn external processes")

        with mock.patch.object(Path, "home", return_value=self.tmp_home), mock.patch.dict(
            os.environ, {"MK_DATA_DIR": str(self.canonical)}
        ), mock.patch("subprocess.run", _boom), mock.patch("subprocess.Popen", _boom):
            rc, out = self._main(
                ["--root", str(self.repo), "--execute", "--json", "--now", "2026-12-28T12:00:00+00:00"]
            )
        self.assertEqual(rc, 0)
        payload = json.loads(out)
        self.assertEqual(payload["mode"], "execute")
        self.assertFalse(payload["read_only"])
        results = payload["roots"][0]["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["candidate_id"], "MK-0002")
        self.assertEqual(results[0]["executed"], True)
        self.assertEqual(results[0]["returncode"], 0)
        self.assertEqual(results[0]["mode"], "dry_run")
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
