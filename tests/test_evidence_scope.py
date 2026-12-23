import json
from pathlib import Path
import tempfile
import unittest

from scripts.tools.evidence_scope import prepare
from scripts.tools.evidence_preview import reconcile


class ScopeTests(unittest.TestCase):
    def test_file_handoff(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "input.csv"
            dest = Path(folder) / "run"
            path.write_text(
                "timestamp,platform,job_id,title,company,url,status,reason\n2026-12-19T12:00:00Z,lever,abc,Engineer,Demo,https://jobs.lever.co/demo/abc,submitted,private\n2026-12-20,lever,def,Other,Demo,,dry_run,skipped\n"
            )
            before = path.read_bytes()
            self.assertEqual(prepare(path, dest, "a" * 32), 1)
            self.assertEqual(path.read_bytes(), before)
            scope = json.loads((dest / "scope.json").read_text())
            self.assertEqual(set(scope), {"candidate", "references"})
            projection = json.loads((dest / "projection.json").read_text())
            self.assertNotIn("private", str(projection))
            fixture = json.loads((Path(__file__).parent / "fixtures/handler_evidence.json").read_text())
            self.assertEqual(scope["references"], [fixture["events"][0]["row_hash"]])
            self.assertEqual(reconcile(projection, fixture)["counts"]["matched"], 1)
            with self.assertRaises(FileExistsError):
                prepare(path, dest, "a" * 32)
