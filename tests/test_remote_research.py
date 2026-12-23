from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from scripts.tools.remote_research import research


class ResearchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        (self.folder / "platforms.csv").write_text(
            "id,name,category,summary\np,Sample,Board,Remote jobs\nq,Other,Board,Other jobs\n"
        )
        (self.folder / "claims.csv").write_text(
            "id,platform_id,dimension,text,status,confidence,source_url,retrieved_at\nc,p,Geography,Restricted,single-source,medium,https://example.org,2025-01-01\n"
        )
        (self.folder / "pricing.csv").write_text(
            "id,platform_id,audience,plan_name,amount,currency,currency_display,billing_period,conditions,observed_at,source_url\na,p,candidate,Basic,0,USD,$,month,Limits,2025-05-01T12:00:00Z,https://example.org\nb,p,employer,Business,500,USD,$,month,,2025-05-01,https://example.org\n"
        )

    def test_pricing_and_freshness(self):
        empty, board = research(self.folder, date(2025, 5, 15))
        self.assertEqual(empty["geo"], [])
        self.assertEqual(empty["prices"], [])
        self.assertEqual([r["amount"] for r in board["prices"]], ["0"])
        self.assertTrue(board["geo"][0]["review"])
        self.assertFalse(board["prices"][0]["review"])

    def test_broken_source(self):
        path = self.folder / "claims.csv"
        initial = path.read_text()
        for bad in (
            initial.replace("https://", "file://"),
            initial.replace("c,p,", "c,x,"),
            initial + initial.splitlines()[1],
            initial.replace("2025", "2028"),
        ):
            path.write_text(bad)
            with self.assertRaises(ValueError):
                research(self.folder, date(2025, 5, 15))

    def test_explicit_geography_and_conflicts(self):
        import json
        from scripts.tools.remote_research import geography

        self.assertEqual(geography("IN", [], [], False), "unknown")
        self.assertEqual(geography("IN", ["US"], [], False), "excluded")
        self.assertEqual(geography("IN", [], ["IN"], True), "excluded")
        self.assertEqual(geography("IN", ["IN"], ["IN"], False), "conflicting")
        self.assertEqual(geography("IN", ["IN"], [], False), "location_match")
        (self.folder / "claim-conflicts.json").write_text(
            json.dumps(
                {"version": 1, "conflicts": [dict(platform_id="p", title="Inconsistent terms", status="unresolved")]}
            )
        )
        job = dict(
            platform_id="p",
            title="AI Engineer",
            checked_at="2025-04-01",
            allowed=["IN"],
            source_url="https://example.org/job",
        )
        (self.folder / "listing-regions.json").write_text(json.dumps(dict(country="IN", jobs=[job])))
        board = research(self.folder, date(2025, 5, 15))[1]
        self.assertEqual(board["conflicts"], ["Inconsistent terms"])
        self.assertEqual(board["listings"][0]["decision"], "stale")
