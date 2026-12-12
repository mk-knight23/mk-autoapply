"""Tests for the country layer and the aggregator portal drivers."""

from __future__ import annotations

import unittest

from core.geo.countries import COUNTRIES, country_from_url, salary_for_country, work_auth_keys
from core.platforms.aggregator.driver import PORTALS, build_search_url, normalise


class TestCountries(unittest.TestCase):
    def test_all_eight_markets_configured(self):
        self.assertEqual(
            {c.code for c in COUNTRIES.values()}, {"IN", "AE", "SG", "GB", "CA", "US", "NZ", "FR"}
        )

    def test_each_market_has_its_own_currency(self):
        self.assertEqual(COUNTRIES["GB"].currency, "GBP")
        self.assertEqual(COUNTRIES["AE"].currency, "AED")
        self.assertEqual(COUNTRIES["FR"].currency, "EUR")
        # A market must never inherit another's currency.
        self.assertEqual(len({c.currency for c in COUNTRIES.values()}), 8)

    def test_uae_and_singapore_quote_monthly(self):
        # Getting this wrong inflates a monthly salary into an absurd annual figure.
        self.assertEqual(COUNTRIES["AE"].salary_period, "monthly")
        self.assertEqual(COUNTRIES["SG"].salary_period, "monthly")
        self.assertEqual(COUNTRIES["GB"].salary_period, "annual")

    def test_country_from_regional_hosts(self):
        self.assertEqual(country_from_url("https://in.indeed.com/viewjob?jk=abc").code, "IN")
        self.assertEqual(country_from_url("https://uk.indeed.com/viewjob?jk=abc").code, "GB")
        self.assertEqual(country_from_url("https://www.glassdoor.co.uk/job-listing/x").code, "GB")
        self.assertEqual(country_from_url("https://www.glassdoor.fr/job-listing/x").code, "FR")
        self.assertEqual(country_from_url("https://www.simplyhired.ca/job/x").code, "CA")
        self.assertIsNone(country_from_url("https://example.com/job/1"))

    def test_salary_renders_in_local_currency(self):
        gbp = salary_for_country(120_000, COUNTRIES["GB"])
        self.assertIn("£", gbp)
        self.assertIn("per year", gbp)
        aed = salary_for_country(120_000, COUNTRIES["AE"])
        self.assertIn("AED", aed)
        self.assertIn("per month", aed)   # UAE salaries are monthly
        self.assertNotIn("per year", aed)

    def test_work_auth_keys_are_country_specific(self):
        self.assertTrue(any("uk" in k for k in work_auth_keys(COUNTRIES["GB"])))
        self.assertTrue(any("uae" in k for k in work_auth_keys(COUNTRIES["AE"])))
        self.assertFalse(
            set(work_auth_keys(COUNTRIES["GB"])) & set(work_auth_keys(COUNTRIES["US"]))
        )


class TestAggregator(unittest.TestCase):
    def test_search_urls_are_country_specific(self):
        gb = build_search_url("glassdoor", "GB", "AI Engineer")
        fr = build_search_url("glassdoor", "FR", "AI Engineer")
        self.assertIn("glassdoor.co.uk", gb)
        self.assertIn("glassdoor.fr", fr)
        self.assertIn("KO0,11", gb)          # "ai-engineer" is 11 characters

        ca = build_search_url("simplyhired", "CA", "AI Engineer", "Remote")
        self.assertIn("simplyhired.ca", ca)
        self.assertIn("q=AI+Engineer", ca)
        self.assertIn("l=Remote", ca)

    def test_unsupported_country_raises(self):
        with self.assertRaises(ValueError):
            build_search_url("simplyhired", "FR", "AI Engineer")

    def test_portals_cover_the_required_entries(self):
        # Glassdoor is host-parameterised, so adding a market is a data change. Assert the
        # markets we actually run rather than freezing the original three.
        glassdoor = set(PORTALS["glassdoor"]["hosts"])
        self.assertTrue({"GB", "US", "CA", "AU", "IE", "DE", "IN", "SG", "NZ", "FR"} <= glassdoor)
        self.assertTrue({"US", "CA", "GB"} <= set(PORTALS["simplyhired"]["hosts"]))
        # Every configured host must be buildable, so a queue cannot exist for a dead market.
        for cc in glassdoor:
            self.assertIn("glassdoor", build_search_url("glassdoor", cc, "AI Engineer", ""))

    def test_normalise_marks_indeed_destination(self):
        rec = normalise("simplyhired", {"title": "AI Engineer", "url": "https://ca.indeed.com/viewjob?jk=1"}, "CA")
        self.assertEqual(rec["apply_destination"], "indeed")
        self.assertEqual(rec["country"], "CA")
        self.assertEqual(rec["currency"], "CAD")

    def test_normalise_does_not_invent_a_destination(self):
        # A Glassdoor job page still has to be resolved to indeed-or-employer later.
        rec = normalise("glassdoor", {"title": "AI Engineer",
                                      "url": "https://www.glassdoor.co.uk/job-listing/x.htm"}, "GB")
        self.assertEqual(rec["apply_destination"], "glassdoor_job_page")

    def test_job_ids_are_stable_and_scoped(self):
        a = normalise("glassdoor", {"title": "AI Engineer", "url": "https://www.glassdoor.co.uk/job-listing/a.htm"}, "GB")
        b = normalise("glassdoor", {"title": "AI Engineer", "url": "https://www.glassdoor.co.uk/job-listing/a.htm"}, "GB")
        c = normalise("glassdoor", {"title": "AI Engineer", "url": "https://www.glassdoor.co.uk/job-listing/a.htm"}, "NZ")
        self.assertEqual(a["job_id"], b["job_id"])
        self.assertNotEqual(a["job_id"], c["job_id"])   # same job in two markets is two records


if __name__ == "__main__":
    unittest.main()
