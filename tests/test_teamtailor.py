"""Teamtailor jobs.json feed parsing."""

import unittest

from core.platforms.teamtailor.client import feed_url, parse_feed

SAMPLE = {
    "version": "https://jsonfeed.org/version/1.1",
    "title": "Acme AB",
    "items": [
        {
            "id": "uuid-1",
            "title": "Senior AI Engineer",
            "url": "https://acme.teamtailor.com/jobs/8802482-senior-ai-engineer",
            "date_published": "2026-12-14T10:00:00+00:00",
            "content_html": "<p>...</p>",
            "_jobposting": {
                "identifier": {"value": "8802482"},
                "datePosted": "2026-12-14T10:00:00+00:00",
                "validThrough": "2027-01-14T10:00:00+00:00",
                "hiringOrganization": {"name": "Acme"},
                "jobLocation": [{"address": {"addressLocality": "Stockholm",
                                             "addressCountry": "SE"}}],
            },
        },
        {"id": "broken-no-title", "url": "https://acme.teamtailor.com/jobs/1-x"},
    ],
}


class TestTeamtailor(unittest.TestCase):
    def test_feed_url_from_host_or_url(self):
        self.assertEqual(feed_url("acme.teamtailor.com"), "https://acme.teamtailor.com/jobs.json")
        self.assertEqual(feed_url("https://acme.teamtailor.com/jobs/123-x"),
                         "https://acme.teamtailor.com/jobs.json")
        with self.assertRaises(ValueError):
            feed_url("")

    def test_parse_takes_numeric_identifier(self):
        rows = parse_feed(SAMPLE)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["job_id"], "8802482")       # numeric id, not the UUID
        self.assertEqual(r["title"], "Senior AI Engineer")
        self.assertEqual(r["company"], "Acme")
        self.assertEqual(r["ats"], "teamtailor")
        self.assertEqual(r["posted_at"][:10], "2026-12-14")
        self.assertIn("Stockholm", r["location"])

    def test_parse_skips_incomplete_items(self):
        self.assertEqual(parse_feed({"items": [{"title": "x"}]}), [])


if __name__ == "__main__":
    unittest.main()
