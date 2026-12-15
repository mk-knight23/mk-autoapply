"""Parsers for the secondary ATS public feeds (no network: _get is patched)."""

import unittest
from unittest import mock

from core.platforms import ats_secondary
from core.platforms.ats_secondary.client import bamboohr_feed, breezy_feed, smartrecruiters_feed


class TestSecondaryFeeds(unittest.TestCase):
    def test_breezy(self):
        fake = [{"id": "abc", "name": "AI Engineer", "url": "https://x.breezy.hr/p/abc",
                 "published_date": "2026-12-11T00:21:52.548Z",
                 "location": {"name": "Remote"}, "company": {"name": "X"}}]
        with mock.patch.object(ats_secondary.client, "_get", return_value=fake):
            rows = breezy_feed("x")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ats"], "breezy")
        self.assertEqual(rows[0]["title"], "AI Engineer")
        self.assertEqual(rows[0]["posted_at"][:10], "2026-12-11")

    def test_smartrecruiters(self):
        fake = {"totalFound": 1, "content": [{
            "id": "744000", "name": "Senior ML Engineer", "releasedDate": "2026-12-13T09:00:00Z",
            "location": {"city": "Berlin", "country": "de"}, "company": {"name": "ACME"},
            "ref": "https://api.smartrecruiters.com/v1/companies/ACME/postings/744000"}]}
        with mock.patch.object(ats_secondary.client, "_get", return_value=fake):
            rows = smartrecruiters_feed("ACME")
        self.assertEqual(rows[0]["job_id"], "744000")
        self.assertEqual(rows[0]["posted_at"][:10], "2026-12-13")
        self.assertIn("Berlin", rows[0]["location"])

    def test_bamboohr_builds_url(self):
        fake = {"result": [{"id": "22", "jobOpeningName": "AI Product Manager",
                            "location": {"city": "London", "state": ""}}]}
        with mock.patch.object(ats_secondary.client, "_get", return_value=fake):
            rows = bamboohr_feed("wheel")
        self.assertEqual(rows[0]["url"], "https://wheel.bamboohr.com/careers/22")
        self.assertEqual(rows[0]["ats"], "bamboohr")

    def test_non_json_returns_empty(self):
        with mock.patch.object(ats_secondary.client, "_get", return_value=None):
            self.assertEqual(breezy_feed("x"), [])
            self.assertEqual(smartrecruiters_feed("ACME"), [])
            self.assertEqual(bamboohr_feed("wall"), [])


if __name__ == "__main__":
    unittest.main()
