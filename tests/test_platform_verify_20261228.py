"""Offline platform verification harness tests (scripts/ops/platform_verify.py)."""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from scripts.ops import platform_verify as pv

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "scripts" / "ops" / "platform_verify.py"
NOW = datetime(2026, 12, 28, 12, 0, 0)
HEADER = ["timestamp", "platform", "job_id", "title", "company", "url", "status", "reason", "application_id"]


def _write_row(writer, platform: str, reason: str, when: datetime, job_id: str) -> None:
    writer.writerow(
        [when.isoformat(timespec="seconds"), platform, job_id, "Engineer", "Acme", f"https://x/{job_id}", "skipped", reason, ""]
    )


class PlatformVerifyFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._make_fixture_root(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_fixture_root(self, root: Path) -> None:
        (root / "core" / "platforms" / "demo").mkdir(parents=True)
        (root / "core" / "__init__.py").write_text("", encoding="utf-8")
        (root / "core" / "platforms" / "__init__.py").write_text("", encoding="utf-8")
        (root / "core" / "platforms" / "demo" / "__init__.py").write_text("", encoding="utf-8")
        (root / "core" / "platforms" / "demo" / "driver.py").write_text(
            "def apply_to_job(*args, **kwargs):\n    return {'status': 'ok'}\n\n"
            "def helper():\n    return None\n",
            encoding="utf-8",
        )
        (root / "scripts").mkdir()
        (root / "scripts" / "run.py").write_text(
            'valid = {"demo", "glassdoor", "all"}\nDISPATCH = {"demo": _run_demo}\n',
            encoding="utf-8",
        )
        (root / "tests").mkdir()
        (root / "tests" / "test_demo_smoke.py").write_text("# demo platform smoke\n", encoding="utf-8")
        (root / "answers.json").write_text("{}", encoding="utf-8")
        (root / "profile.json").write_text("{}", encoding="utf-8")

        with (root / "applications.csv").open("w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(HEADER)
            legal = "Are you legally authorized to work in the United States?"
            _write_row(writer, "demo", f"unanswered_required_question: {legal}", NOW - timedelta(days=1), "1")
            _write_row(writer, "demo", f"unanswered_required_question: {legal}", NOW - timedelta(days=2), "2")
            _write_row(writer, "demo", "required_field_empty: What is your favorite color?", NOW - timedelta(days=3), "3")
            # Outside the 30-day default window.
            _write_row(writer, "demo", "required_field_empty: Old outside window question?", NOW - timedelta(days=45), "4")
            # Other platform, must not leak into demo counts.
            _write_row(writer, "other", "required_field_empty: Other platform question?", NOW - timedelta(days=1), "5")

    def test_report_coverage_and_checks(self) -> None:
        rows = pv.build_report(self.root, days=30, now=NOW)
        by_name = {r["platform"]: r for r in rows}
        self.assertIn("demo", by_name)
        self.assertIn("glassdoor", by_name)  # dispatch-only name from run.py
        self.assertNotIn("other", by_name)  # not a directory or dispatch key

        demo = by_name["demo"]
        checks = demo["checks"]
        self.assertEqual(checks["import"], "PASS")
        self.assertEqual(checks["dispatch"], "PASS")
        self.assertEqual(checks["answer_coverage_pct"], 50.0)
        self.assertEqual(checks["tests"], 1)
        self.assertIn("What is your favorite color?", checks["missing_labels"])
        self.assertNotIn("Are you legally authorized to work in the United States?", checks["missing_labels"])
        self.assertNotIn("Old outside window question?", checks["missing_labels"])
        self.assertNotIn("Other platform question?", checks["missing_labels"])
        self.assertEqual(demo["overall"], "WARN")  # gaps + missing unknown answer

        glassdoor = by_name["glassdoor"]
        self.assertEqual(glassdoor["checks"]["import"], "FAIL")
        self.assertEqual(glassdoor["checks"]["dispatch"], "PASS")
        self.assertEqual(glassdoor["overall"], "FAIL")
        # Stable contract keys only.
        for row in rows:
            self.assertEqual(set(row.keys()), {"platform", "checks", "overall"})
            self.assertEqual(
                set(row["checks"].keys()),
                {"import", "dispatch", "answer_coverage_pct", "missing_labels", "tests"},
            )

    def test_window_excludes_old_rows(self) -> None:
        rows = pv.build_report(self.root, days=7, now=NOW)
        demo = {r["platform"]: r for r in rows}["demo"]
        # Only the three in-window rows remain: 2 legal + 1 color -> 50%.
        self.assertEqual(demo["checks"]["answer_coverage_pct"], 50.0)
        self.assertEqual(demo["checks"]["missing_labels"], ["What is your favorite color?"])

    def test_missing_files_tolerated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._make_fixture_root(root)
            (root / "applications.csv").unlink()
            (root / "answers.json").unlink()
            (root / "profile.json").unlink()
            (root / "scripts" / "run.py").unlink()
            rows = pv.build_report(root, days=30, now=NOW)
            demo = {r["platform"]: r for r in rows}["demo"]
            self.assertIsNone(demo["checks"]["answer_coverage_pct"])
            self.assertEqual(demo["checks"]["missing_labels"], [])
            self.assertEqual(demo["checks"]["import"], "PASS")
            self.assertEqual(demo["checks"]["dispatch"], "WARN")
            self.assertEqual(demo["checks"]["tests"], 1)
            self.assertEqual(demo["overall"], "WARN")

    def test_corrupt_json_tolerated(self) -> None:
        (self.root / "answers.json").write_text("{not json", encoding="utf-8")
        (self.root / "profile.json").write_text("[1,2,3]", encoding="utf-8")
        rows = pv.build_report(self.root, days=30, now=NOW)
        demo = {r["platform"]: r for r in rows}["demo"]
        self.assertIsNone(demo["checks"]["answer_coverage_pct"])
        self.assertEqual(demo["overall"], "WARN")

    def test_coverage_resolves_known_and_unknown_labels(self) -> None:
        labels = Counter(
            {
                "Are you legally authorized to work in the United States?": 5,
                "What is your favorite color?": 3,
            }
        )
        pct, missing = pv.check_answer_coverage(labels, self.root)
        self.assertEqual(pct, 50.0)
        self.assertEqual(missing, ["What is your favorite color?"])

    def test_cli_json_parse_and_read_only(self) -> None:
        def snapshot(root: Path) -> list[tuple[str, int, int]]:
            out = []
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    st = p.stat()
                    out.append((str(p.relative_to(root)), st.st_size, st.st_mtime_ns))
                else:
                    out.append((str(p.relative_to(root)) + "/", 0, 0))
            return out

        before = snapshot(self.root)
        env = dict(os.environ)
        env.pop("MK_LIVE_ROOT", None)
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--root", str(self.root), "--json", "--days", "14"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertIsInstance(payload, list)
        demo = next(r for r in payload if r["platform"] == "demo")
        self.assertEqual(demo["checks"]["answer_coverage_pct"], 50.0)
        self.assertEqual(snapshot(self.root), before)

    def test_table_render_and_cli_human(self) -> None:
        rows = pv.build_report(self.root, days=30, now=NOW)
        table = pv.render_table(rows)
        self.assertIn("demo", table)
        self.assertIn("Overall", table)

    def test_import_detects_entrypoints(self) -> None:
        status, entrypoints = pv.check_import("demo", self.root / "core" / "platforms")
        self.assertEqual(status, "PASS")
        self.assertIn("apply_to_job", entrypoints)

    def test_dispatch_missing_source_warns(self) -> None:
        self.assertEqual(pv.check_dispatch("demo", None), "WARN")
        self.assertEqual(pv.check_dispatch("demo", 'valid = {"demo"}'), "PASS")
        self.assertEqual(pv.check_dispatch("demo", 'valid = {"other"}'), "WARN")


if __name__ == "__main__":
    unittest.main()
