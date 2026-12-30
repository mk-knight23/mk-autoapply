"""Word-boundary title matching (the "credit-IT" substring bug).

Evidence: MK-0003's ledger recorded submissions to roles the title filter should have
rejected because a short role phrase was matched as a bare substring:

    "it analyst"       -> "Senior Cred**it analyst**"   (Mercury)
    "it analyst"       -> "Cred**it analyst**"          (Point72)
    "it analyst"       -> "Senior IT Aud**it analyst**" (Planetlabs)
    "it operations"    -> "Aud**it operations** Lead"   (Anthropic)
    "it specialist"    -> "Cred**it specialist**"       (Xometry)

Both the ATS board scraper keyword filter and the eligibility simple-match target-role
filter now require a word boundary on each side of the phrase. Note the generic
`_SIMPLE_TECH_RE` fallback still makes "Senior Credit Analyst" eligible in volume mode
(it matches "analyst"); the scraper is the effective title gate.
"""

import os
import unittest

from core.common.eligibility import _simple_phrase_hit, evaluate_posting_eligibility


def _norm(title: str) -> str:
    return " ".join(__import__("re").sub(r"[^a-z0-9+ ]+", " ", title.lower()).split())


class TestSimplePhraseHit(unittest.TestCase):
    def test_substring_false_positives_are_not_phrase_hits(self):
        self.assertFalse(_simple_phrase_hit("IT Analyst", _norm("Senior Credit Analyst")))
        self.assertFalse(_simple_phrase_hit("IT Analyst", _norm("Credit Analyst")))
        self.assertFalse(_simple_phrase_hit("IT Analyst", _norm("Senior IT Audit Analyst")))
        self.assertFalse(_simple_phrase_hit("IT Operations", _norm("Audit Operations Lead")))
        self.assertFalse(_simple_phrase_hit("IT Specialist", _norm("Credit Specialist")))

    def test_real_phrase_hits_still_match(self):
        self.assertTrue(_simple_phrase_hit("IT Operations Analyst", _norm("IT Operations Analyst")))
        self.assertTrue(_simple_phrase_hit("Cloud Support Engineer", _norm("Senior Cloud Support Engineer (India)")))
        self.assertTrue(_simple_phrase_hit("IT Analyst", _norm("IT Analyst II")))


class TestSimpleMatchEligibilityStillWorks(unittest.TestCase):
    def setUp(self):
        self._env = os.environ.get("MK_ELIGIBILITY_SIMPLE")
        os.environ["MK_ELIGIBILITY_SIMPLE"] = "1"

    def tearDown(self):
        if self._env is None:
            os.environ.pop("MK_ELIGIBILITY_SIMPLE", None)
        else:
            os.environ["MK_ELIGIBILITY_SIMPLE"] = self._env

    def test_target_role_titles_stay_eligible(self):
        res = evaluate_posting_eligibility(
            "Cloud Support Engineer",
            "x" * 200,
            profile={"targetRoles": ["Cloud Support Engineer"]},
            preferences={},
        )
        self.assertEqual(res["decision"], "eligible")

    def test_unrelated_title_is_not_eligible(self):
        res = evaluate_posting_eligibility(
            "Head of Sales",
            "x" * 200,
            profile={"targetRoles": ["Cloud Support Engineer"]},
            preferences={},
        )
        self.assertEqual(res["decision"], "ineligible")


class TestScraperKeywordBoundaries(unittest.TestCase):
    def test_credit_analyst_is_not_an_it_analyst(self):
        try:
            from scripts.scrape.scrape_ats_boards import matches_ai_title
        except Exception as exc:  # pragma: no cover - optional deps
            self.skipTest(f"scraper import unavailable: {exc}")
        keywords = ["it analyst", "it operations", "it specialist", "it support", "ai"]
        self.assertFalse(matches_ai_title("Senior Credit Analyst", keywords))
        self.assertFalse(matches_ai_title("Credit Specialist", keywords))
        self.assertFalse(matches_ai_title("Audit Operations Lead", keywords))
        self.assertTrue(matches_ai_title("IT Analyst II", keywords))
        self.assertTrue(matches_ai_title("IT Support Engineer", keywords))
        self.assertTrue(matches_ai_title("AI Engineer", keywords))


class TestEmployerHostedCaptchaSelectors(unittest.TestCase):
    """Google's v2 checkbox is served from /recaptcha/api2/anchor?...&size=normal.

    The v1.0.55 selector list only matched `/recaptcha/api/anchor`, so careers.n-ix.com
    (which renders api2/anchor + .g-recaptcha) never reported the challenge and kept
    failing as form_not_ready.
    """

    def test_v2_anchor_iframe_selector_present(self):
        from core.platforms.ats.greenhouse import _RECAPTCHA_V2_SELECTORS

        joined = " ".join(_RECAPTCHA_V2_SELECTORS)
        self.assertIn("recaptcha/api2/anchor", joined)
        self.assertIn("size=normal", joined)
        self.assertIn(".g-recaptcha:visible", joined)


if __name__ == "__main__":
    unittest.main()
