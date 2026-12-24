"""SimplyHired example configuration must be complete and adapter-compatible."""

import tempfile
import unittest
from pathlib import Path

import yaml

from core.candidates.context import CandidateContext
from core.platforms.aggregator import driver as agg
from core.platforms.simplyhired import driver as sh
from core.runner.simplyhired import run_country_batches
from core.runner import workers

ROOT = Path(__file__).resolve().parents[1]


class SimplyHiredConfigExampleTest(unittest.TestCase):
    def setUp(self):
        self.cfg = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))

    def test_portals_simplyhired_entries_exist_and_use_supported_hosts(self):
        portals = self.cfg.get("portals") or {}
        section = portals.get("simplyhired") or {}
        entries = section.get("entries") or []
        self.assertTrue(entries, "portals.simplyhired.entries must be documented in the example")
        for entry in entries:
            cc = str(entry.get("country") or "").upper()
            self.assertIn(cc, sh.HOSTS, f"simplyhired search driver has no host for {cc}")
            self.assertIn(cc, agg.PORTALS["simplyhired"]["hosts"],
                          f"aggregator has no host for {cc}")
            self.assertTrue(entry.get("location"), "each entry needs a location")
        self.assertGreaterEqual(int(section.get("max_pages", 0)), 1)
        self.assertTrue(section.get("keywords"))

    def test_run_simplyhired_batch_derives_countries_from_portal_entries(self):
        captured = {}

        def fake_aggregator(config, portal, **kwargs):
            captured["portal"] = portal
            return {"discovered": 0, "queued": 0}

        def fake_country_batches(ctx, countries, **kwargs):
            captured["countries"] = list(countries)
            captured["target"] = kwargs.get("target")
            captured["send"] = kwargs.get("send")
            return (0, 0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace("MK-0002", root / "candidate")
            ctx.ensure_directories()
            original_aggregator = workers.run_aggregator
            import core.runner.simplyhired as sh_runner
            original_country_batches = sh_runner.run_country_batches
            workers.run_aggregator = fake_aggregator
            sh_runner.run_country_batches = fake_country_batches
            try:
                workers.run_simplyhired_batch(
                    self.cfg, ctx=ctx, target_sent=7, send=False, data_dir=root / "data"
                )
            finally:
                workers.run_aggregator = original_aggregator
                sh_runner.run_country_batches = original_country_batches

        self.assertEqual(captured["portal"], "simplyhired")
        self.assertEqual(captured["countries"], ["US", "CA"])
        self.assertEqual(captured["target"], 7)
        self.assertFalse(captured["send"])

    def test_missing_portal_entries_skips_batches_without_crashing(self):
        calls = []

        def fake_aggregator(config, portal, **kwargs):
            return {"discovered": 0, "queued": 0}

        def fake_country_batches(*args, **kwargs):
            calls.append(args)
            return (0, 0)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace("MK-0002", root / "candidate")
            ctx.ensure_directories()
            cfg = dict(self.cfg)
            cfg["portals"] = {}
            import core.runner.simplyhired as sh_runner
            original_aggregator = workers.run_aggregator
            original_country_batches = sh_runner.run_country_batches
            workers.run_aggregator = fake_aggregator
            sh_runner.run_country_batches = fake_country_batches
            try:
                workers.run_simplyhired_batch(cfg, ctx=ctx, target_sent=7, send=False,
                                              data_dir=root / "data")
            finally:
                workers.run_aggregator = original_aggregator
                sh_runner.run_country_batches = original_country_batches
        self.assertEqual(calls, [])

    def test_country_batches_still_work_from_example_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = CandidateContext.from_workspace("MK-0002", root / "candidate")
            ctx.ensure_directories()
            seen = []
            entries = self.cfg["portals"]["simplyhired"]["entries"]
            countries = [e["country"] for e in entries]

            def execute(command, **kwargs):
                seen.append(command)
                from types import SimpleNamespace
                return SimpleNamespace(returncode=0)

            outcome = run_country_batches(ctx, countries, target=2, send=False,
                                          data_dir=root / "data", root=root,
                                          execute=execute)
            self.assertEqual(outcome, (0, 0))
            self.assertEqual(len(seen), len(countries))


if __name__ == "__main__":
    unittest.main()
