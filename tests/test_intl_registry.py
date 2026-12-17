"""International platform registry + The Hub discovery adapter tests."""

from __future__ import annotations

import unittest
from urllib.parse import urlparse

from core.common.platform_registry import (
    CATEGORY_LABELS,
    PLATFORMS,
    RESEARCH_DATE,
    VALID_STATUSES,
    platform_rows,
    render_markdown,
)
from core.common.target_roles import filter_records
from core.platforms.thehub.client import job_ids_from_listing, parse_job_posting, parse_listing_cards

# Every URL named in the expansion brief (normalised: no trailing slash / path index noise).
BRIEF_URLS = [
    "https://www.glassdoor.co.uk/Job/index.htm",
    "https://www.glassdoor.co.nz/Job/index.htm",
    "https://www.glassdoor.fr/Job/index.htm",
    "https://in.indeed.com/",
    "https://ae.indeed.com/",
    "https://sg.indeed.com/",
    "https://uk.indeed.com/",
    "https://www.simplyhired.ca/",
    "https://www.simplyhired.com/",
    "https://www.naukrigulf.com/mnj/userProfile/myHome",
    "https://ae.jobsora.com/",
    "https://ae.alllocaljobs.com/",
    "https://www.infojobs.net/",
    "https://www.malt.com/freelancer",
    "https://justjoin.it/",
    "https://useme.com/en/",
    "https://www.hoofdkraan.nl/",
    "https://freelancer.nl/freelancers",
    "https://www.airtasker.com/au/",
    "https://au.seek.com/",
    "https://thehub.io/",
    "https://glints.com/",
    "https://www.techinasia.com/",
    "https://www.99freelas.com.br/",
    "https://www.workana.com/",
    "https://clutch.co/",
]

_LISTING_HTML = """
<div class="card card-job-find-list">
  <div class="media-item__content">
    <div class="card-job-find-list__title">
      <span class="card-job-find-list__position">Senior AI Engineer, AI Enablement</span>
      <div class="bullet-inline-list"><span>Shine (formerly Ageras)</span> <span>Madrid</span> <span>Full-time</span></div>
    </div>
  </div>
  <a href="/jobs/6b0e0e13c98683941428c514" class="card-job-find-list__link"></a>
</div>
<div class="card card-job-find-list">
  <div class="card-job-find-list__title">
    <span class="card-job-find-list__position">Commercial Associate</span>
    <div class="bullet-inline-list"><span>Sumary</span> <span>London</span></div>
  </div>
  <a href="/jobs/6aff51cf5d235286de94f46b" class="card-job-find-list__link"></a>
</div>
"""

_JOB_HTML = """
<script data-n-head="ssr" data-hid="ldjson-schema" type="application/ld+json">
{"@context":"https://schema.org/","@type":"JobPosting","title":"AI Applied Engineer (LLM)",
 "datePosted":"2026-11-19T19:45:19.344Z",
 "description":"<h4>About the role</h4><p>Build <b>LLM</b> systems.</p>",
 "hiringOrganization":{"@type":"Organization","name":"Framna"},
 "jobLocation":{"@type":"Place","address":{"addressLocality":"Gdańsk","addressRegion":"Pomorskie","addressCountry":"PL"}}}
</script>
"""


class TestPlatformRegistry(unittest.TestCase):
    def test_every_brief_url_is_in_the_registry(self) -> None:
        registered = set()
        for p in PLATFORMS.values():
            for u in p["urls"]:
                registered.add(u.rstrip("/").lower())
        for url in BRIEF_URLS:
            self.assertIn(url.rstrip("/").lower(), registered, f"missing from registry: {url}")

    def test_entries_are_well_formed(self) -> None:
        for key, p in PLATFORMS.items():
            self.assertTrue(p["categories"], f"{key}: no categories")
            for c in p["categories"]:
                self.assertIn(c, CATEGORY_LABELS, f"{key}: bad category {c}")
            self.assertIn(p["status"], VALID_STATUSES, f"{key}: bad status {p['status']}")
            self.assertTrue(p["evidence"].strip(), f"{key}: no evidence")
            self.assertTrue(p["countries"], f"{key}: no countries")
            self.assertTrue(p["languages"], f"{key}: no languages")
            self.assertTrue(p["target"], f"{key}: no target")
        self.assertEqual(RESEARCH_DATE, "2026-12-18")

    def test_thehub_is_live_discovery_verified(self) -> None:
        hub = PLATFORMS["thehub"]
        self.assertEqual(hub["status"], "live_discovery_verified")
        self.assertIn("thehub", hub["adapter"])
        self.assertIn("B", hub["categories"])

    def test_freelance_and_directory_platforms_not_job_application(self) -> None:
        for key in ("malt", "workana", "99freelas", "hoofdkraan", "airtasker", "useme"):
            self.assertIn("D", PLATFORMS[key]["categories"], key)
        self.assertIn("F", PLATFORMS["clutch"]["categories"])
        self.assertIn("F", PLATFORMS["freelancer_nl"]["categories"])
        # a directory prospect is not an application
        self.assertEqual(PLATFORMS["clutch"]["target"], "prospects")

    def test_markdown_renders_all_rows(self) -> None:
        md = render_markdown()
        for key in PLATFORMS:
            self.assertIn(PLATFORMS[key]["name"], md)
        self.assertEqual(len(platform_rows()), len(PLATFORMS))


class TestTheHubClientParsing(unittest.TestCase):
    def test_parse_listing_cards(self) -> None:
        cards = parse_listing_cards(_LISTING_HTML)
        self.assertEqual(len(cards), 2)
        first = cards[0]
        self.assertEqual(first["job_id"], "6b0e0e13c98683941428c514")
        self.assertEqual(first["title"], "Senior AI Engineer, AI Enablement")
        self.assertEqual(first["company"], "Shine (formerly Ageras)")
        self.assertEqual(first["location"], "Madrid")
        self.assertEqual(first["url"], "https://thehub.io/jobs/6b0e0e13c98683941428c514")

    def test_job_ids_from_listing(self) -> None:
        ids = job_ids_from_listing(_LISTING_HTML)
        self.assertEqual(ids, ["6b0e0e13c98683941428c514", "6aff51cf5d235286de94f46b"])

    def test_parse_job_posting_jsonld(self) -> None:
        rec = parse_job_posting(_JOB_HTML, fallback_url="https://thehub.io/jobs/x")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["title"], "AI Applied Engineer (LLM)")
        self.assertEqual(rec["company"], "Framna")
        self.assertEqual(rec["posted_at"], "2026-11-19")
        self.assertIn("Gdańsk", rec["location"])
        self.assertIn("Build LLM systems", rec["description"])
        self.assertNotIn("<", rec["description"])

    def test_parse_job_posting_returns_none_without_jsonld(self) -> None:
        self.assertIsNone(parse_job_posting("<html><body>no data</body></html>"))

    def test_thehub_cards_filter_by_target_roles(self) -> None:
        cards = parse_listing_cards(_LISTING_HTML)
        kept = filter_records(cards)
        self.assertEqual([c["title"] for c in kept], ["Senior AI Engineer, AI Enablement"])


if __name__ == "__main__":
    unittest.main()
