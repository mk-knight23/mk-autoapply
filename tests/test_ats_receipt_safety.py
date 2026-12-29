"""Synthetic post-click responses, with no network or ledger writes."""
import unittest
from unittest.mock import MagicMock, patch

from playwright.sync_api import Error
from core.common import lifecycle
from core.platforms.ats import greenhouse


class ReceiptSafety(unittest.TestCase):
    def check_result(self, path, body="", error="", host="fixture.invalid"):
        page = MagicMock()
        page.url = f"https://{host}/{path}"
        page.locator.return_value.inner_text.return_value = body
        baseline = lifecycle.SubmissionBaseline("/application", origin="https://fixture.invalid")
        with patch.object(lifecycle, "is_visible_captcha", return_value=False), \
             patch.object(lifecycle, "extract_visible_validation_error", return_value=error):
            return lifecycle._verify_post_submit_outcome_impl(
                page, page, baseline, platform="greenhouse", confirm_re=greenhouse._CONFIRM_RE,
                poll_attempts=1,
            )

    def test_cross_origin_redirect(self):
        self.assertEqual(self.check_result("confirmation", host="elsewhere.invalid")[0], "submission_unknown")

    def test_www_and_scheme_hop_is_same_site(self):
        # A www./https hop on the same host is not a cross-origin redirect.
        for host in ("www.fixture.invalid", "fixture.invalid"):
            res = self.check_result("confirmation", body="Thank you for applying", host=host)
            self.assertEqual(res[0], "submitted", (host, res))

    def test_subdomain_hop_is_same_site(self):
        res = self.check_result("confirmation", body="Thank you for applying", host="jobs.fixture.invalid")
        self.assertEqual(res[0], "submitted", res)

    def test_cross_origin_with_fresh_receipt_stays_unknown(self):
        res = self.check_result("confirmation", body="Thank you for applying", host="partner.invalid")
        self.assertEqual(res[0], "submission_unknown")
        self.assertTrue(res[1].endswith("redirect_requires_review"))

    def test_click_interrupted_reason(self):
        page = MagicMock()
        page.wait_for_timeout.side_effect = Error("connection closed")
        with patch.object(lifecycle, "extract_visible_validation_error", return_value=""):
            result = lifecycle._verify_post_submit_outcome_impl(
                page, page, lifecycle.SubmissionBaseline("/application", origin="https://fixture.invalid"), platform="greenhouse")
        self.assertEqual(result[0], "submission_unknown")
        self.assertTrue(result[1].endswith("no_confirmation"), result[1])

    def test_intermediate(self):
        for path in ("confirmation-pending", "confirmation/verify", "review"):
            self.assertEqual(self.check_result(path)[0], "submission_unknown")

    def test_conflicting_receipt(self):
        self.assertEqual(self.check_result("confirmation", "Thank you for applying", "Invalid city")[0],
                         "submission_unknown")

    def test_closed_and_duplicate(self):
        for text in ("This job is no longer available", "You have already applied"):
            self.assertEqual(self.check_result("confirmation", text)[0], "submission_unknown")

    def test_unambiguous_validation(self):
        self.assertEqual(self.check_result("application", error="Invalid city")[0], "failed")

    def test_click_interrupted(self):
        page = MagicMock()
        page.wait_for_timeout.side_effect = Error("connection closed")
        with patch.object(lifecycle, "extract_visible_validation_error", return_value=""):
            result = lifecycle._verify_post_submit_outcome_impl(
                page, page, lifecycle.SubmissionBaseline("/application", origin="https://fixture.invalid"), platform="greenhouse")
        self.assertEqual(result[0], "submission_unknown")
