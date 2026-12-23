import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path

from scripts.tools.discovery_preview import preview

FIXTURE = Path(__file__).parent / "fixtures" / "discovery_preview.json"


class DiscoveryPreviewTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(FIXTURE.read_text())
        self.entries = self.data["listings"]

    def test_board_dates_and_duplicate_reasons(self):
        result = preview(self.data)
        self.assertEqual(result["counts"], {"new": 2, "duplicate": 2})
        gh, lever, ashby, repeated = result["rows"]
        self.assertEqual(gh["reason"], "existing_catalog")
        self.assertEqual(gh["posted_at"], "2026-12-20T12:00:00+00:00")
        self.assertEqual(lever["age_days"], 1)
        self.assertIsNone(ashby["age_days"])
        self.assertEqual(repeated["first_index"], 2)
        self.assertEqual(repeated["reason"], "same_batch")

    def test_ashby_and_lever_fallbacks(self):
        self.entries[2]["posting"]["publishedAt"] = "2026-12-19T12:00:00Z"
        lever = self.entries[1]["posting"]
        lever["applyUrl"] = lever.pop("hostedUrl")
        lever["createdAt"] = str(lever["createdAt"])
        rows = preview(self.data)["rows"]
        self.assertEqual([row["age_days"] for row in rows], [1, 1, 2, None])

    def test_bad_dates_stay_unknown(self):
        for value in (None, "bad", "2026-12-20", "2027-01-01T00:00:00Z"):
            self.entries[0]["posting"].update(first_published=value, updated_at="2026-12-19T12:00:00Z")
            self.assertIsNone(preview(self.data)["rows"][0]["posted_at"])
        for value in (True, 1797768000, "NaN", -1, 10**400):
            self.entries[1]["posting"]["createdAt"] = value
            self.assertIsNone(preview(self.data)["rows"][1]["age_days"])

    def test_domain_and_requisition_beat_changed_url(self):
        self.data["catalog"] = [
            {"url": "https://example.org/old", "employer_domain": "example.org", "requisition_id": "1"}
        ]
        for entry in self.entries[:2]:
            entry["domain"] = "EXAMPLE.ORG"
        self.assertEqual([r["decision"] for r in preview(self.data)["rows"][:2]], ["duplicate", "new"])

    def test_malformed_entries_do_not_drop_valid_neighbors(self):
        self.entries.extend([None, {}, {"source": "unknown"}, deepcopy(self.entries[0])])
        self.entries[-1]["posting"]["absolute_url"] = "file:///tmp/invalid"
        self.assertEqual(preview(self.data)["counts"], {"new": 2, "duplicate": 2, "invalid": 4})

    def test_replay_without_mutating_source_or_reordering(self):
        batch = []
        for i in range(30):
            group = deepcopy(self.entries)
            for entry in group:
                posting = entry["posting"]
                posting["id"] = f"{i}-{posting['id']}"
                for key in ("absolute_url", "hostedUrl", "jobUrl", "applyUrl"):
                    if key in posting:
                        posting[key] = posting[key].replace("/jobs/", f"/jobs/{i}/")
            batch.extend(group)
        self.data["listings"] = batch
        before = deepcopy(self.data)
        first = preview(self.data)
        self.assertEqual(first, preview(self.data))
        self.assertEqual(self.data, before)
        self.assertEqual([r["index"] for r in first["rows"]], list(range(120)))
        self.assertEqual(first["counts"], {"new": 90, "duplicate": 30})

    def test_catalog_and_observation_validation(self):
        for patch in ({"catalog": [{}]}, {"observed_at": "yesterday"}, {"listings": {}}):
            with self.assertRaises(ValueError):
                preview({**self.data, **patch})

    def test_cli_matches_function(self):
        result = subprocess.check_output(
            [sys.executable, "-m", "scripts.tools.discovery_preview", str(FIXTURE)], cwd=FIXTURE.parent.parent.parent
        )
        self.assertEqual(json.loads(result), preview(self.data))
