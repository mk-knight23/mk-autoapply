"""NaukriGulf discovery card parser + UAE queue checks."""

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path

_SPEC = importlib.util.spec_from_file_location(
    "discover_naukrigulf", Path(__file__).parent.parent / "scripts" / "tools" / "discover_naukrigulf.py"
)
assert _SPEC and _SPEC.loader
MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(MOD)


class TestNaukriGulfDriver(unittest.TestCase):
    def test_parse_experience_and_eligibility(self) -> None:
        from core.platforms.naukrigulf.driver import eligibility_skip_reason, parse_experience_range
        body = "Experience\n\n8 - 13 Years\n\nJob Location\n\nDubai"
        self.assertEqual(parse_experience_range(body), (8, 13))
        self.assertEqual(eligibility_skip_reason(body, 3), "naukrigulf_experience_mismatch")
        self.assertEqual(eligibility_skip_reason(body, 8), "")
        self.assertEqual(eligibility_skip_reason("Experience\n\n2 - 5 Years", 3), "")
        self.assertEqual(eligibility_skip_reason("This job is no longer available", 3), "job_expired")
        self.assertIsNone(parse_experience_range("no range here"))

    def test_classify_api_result(self) -> None:
        from core.platforms.naukrigulf.driver import classify_api_result
        ok = {"status": 200, "json": {"status": 200, "layerCode": 200, "message": "You have Applied on the Job", "layerData": None, "cqData": None}}
        self.assertEqual(classify_api_result(ok), ("submitted", "naukrigulf_api_receipt"))
        for payload in (None, {}, [], {"status": 401}, {"message": "not applied"},
                        {"status": 200, "layerCode": 200, "message": "Login required"}):
            self.assertEqual(classify_api_result({"status": 200, "json": payload})[0], "submission_unknown")
        already = {"status": 200, "json": {"status": 200, "message": "You have already applied on the Job"}}
        self.assertEqual(classify_api_result(already), ("skipped", "already_applied"))
        form = {"status": 200, "json": {"status": 200, "layerCode": 201, "message": "Questions", "cqData": {"q": 1}}}
        self.assertEqual(classify_api_result(form), ("form_required", "naukrigulf_form_required"))
        err = {"status": 400, "json": {"message": "Please provide the valid App Id"}}
        self.assertTrue(classify_api_result(err)[0] == "skipped")

    def test_classify_success(self) -> None:
        from core.platforms.naukrigulf.driver import classify_apply_result
        st, r = classify_apply_result(
            "https://www.naukrigulf.com/jobseeker/simJobs?jobId=1",
            "You have successfully applied to 'Machine Learning Engineer'",
        )
        self.assertEqual(st, "submitted")
        self.assertEqual(r, "naukrigulf_success")

    def test_classify_profile_gate(self) -> None:
        from core.platforms.naukrigulf.driver import classify_apply_result
        st, r = classify_apply_result(
            "https://www.naukrigulf.com/register/page1?applyNotReady=1&applyRedirect=%2Fjob", "x"
        )
        self.assertEqual((st, r), ("gate", "profile_gate"))

    def test_classify_unconfirmed_simjobs_and_default(self) -> None:
        from core.platforms.naukrigulf.driver import classify_apply_result
        st, r = classify_apply_result("https://www.naukrigulf.com/jobseeker/simJobs?x=1", "30 Similar Jobs")
        self.assertEqual(st, "skipped")
        self.assertEqual(r, "naukrigulf_not_eligible_or_unconfirmed")
        st2, r2 = classify_apply_result("https://www.naukrigulf.com/job/abc", "some page")
        self.assertEqual((st2, r2), ("skipped", "naukrigulf_no_confirmation"))


class TestNaukriGulfDiscovery(unittest.TestCase):
    def test_parse_card_dubai(self) -> None:
        rec = MOD.parse_card(
            "https://www.naukrigulf.com/machine-learning-engineer-jobs-in-dubai-uae-in-dicetek-llc-6-to-7-years-m-cd-41691-jid-041126000127",
            "Machine Learning Engineer\n\nDicetek LLC",
        )
        self.assertIsNotNone(rec)
        self.assertEqual(rec["job_id"], "naukrigulf:041126000127")
        self.assertEqual(rec["title"], "Machine Learning Engineer")
        self.assertEqual(rec["company"], "Dicetek LLC")
        self.assertEqual(rec["location"], "Dubai")
        self.assertEqual(rec["apply_destination"], "naukrigulf_easy_apply")

    def test_parse_card_rejects_missing_jid(self) -> None:
        self.assertIsNone(MOD.parse_card("https://www.naukrigulf.com/some-job", "AI Engineer"))

    def test_build_search_url_pagination(self) -> None:
        self.assertEqual(MOD.build_search_url("machine-learning", "dubai", 1), "https://www.naukrigulf.com/machine-learning-jobs-in-dubai")
        self.assertEqual(MOD.build_search_url("machine-learning", "dubai", 2), "https://www.naukrigulf.com/machine-learning-jobs-in-dubai-2")
        self.assertEqual(MOD.build_search_url("ai-engineer", "", 1), "https://www.naukrigulf.com/ai-engineer-jobs")

    def test_ai_title_filter(self) -> None:
        self.assertTrue(MOD._AI_TITLE.search("Staff Machine Learning Engineer"))
        self.assertTrue(MOD._AI_TITLE.search("GenAI Platform Lead"))
        self.assertFalse(MOD._AI_TITLE.search("Electrical Substation Design Engineer"))


if __name__ == "__main__":
    unittest.main()
