"""Tests for the semantic-form snapshot bridge in form_filler (flag MK_SEMANTIC_FORMS=1)."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.forms.classifier import classify_snapshot
from core.forms.integration import audit_snapshot, semantic_forms_enabled
from core.forms.snapshot import SnapshotTracker, build_snapshot, snapshot_page

FIXTURE_FORM = Path(__file__).resolve().parent / "fixtures" / "forms" / "apply_form.html"


def _raw():
    return [
        {"tag": "input", "id": "first", "type": "text", "role": "textbox", "label": "First name *", "required": True, "has_value": False},
        {"tag": "input", "id": "email", "type": "email", "role": "textbox", "label": "Email address *", "required": True, "has_value": True, "value_length": 12},
        {"tag": "input", "id": "salary", "type": "text", "role": "textbox", "label": "Expected salary (USD)", "has_value": False},
        {"tag": "textarea", "id": "why", "role": "textbox", "label": "Why do you want to work here? *", "required": True, "has_value": False},
        {"tag": "button", "id": "submit", "role": "button", "label": "Submit application"},
    ]


class IntegrationUnitTests(unittest.TestCase):
    def test_flag_parsing(self):
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FORMS": "1"}):
            self.assertTrue(semantic_forms_enabled())
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FORMS": "0"}):
            self.assertFalse(semantic_forms_enabled())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MK_SEMANTIC_FORMS", None)
            self.assertFalse(semantic_forms_enabled())

    def test_audit_snapshot_summarizes_required_unknown_sensitive(self):
        snap = build_snapshot(_raw(), url="https://example.com/apply")
        summary = audit_snapshot(snap)
        self.assertEqual(summary["elements"], 4)  # button excluded
        unfilled = {r["label"] for r in summary["unfilled_required"]}
        self.assertEqual(unfilled, {"First name *", "Why do you want to work here? *"})
        sensitive = {r["label"] for r in summary["sensitive"]}
        self.assertIn("Expected salary (USD)", sensitive)
        unknown = {r["label"] for r in summary["unknown"]}
        self.assertIn("Why do you want to work here? *", unknown)
        # values are never part of the summary
        self.assertNotIn("Musharraf", json.dumps(summary))

    def test_fill_form_fields_flag_off_skips_snapshot(self):
        import core.common.form_filler as ff

        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=(True, 2, "")) as impl, \
             mock.patch("core.forms.integration.capture") as cap:
            os.environ.pop("MK_SEMANTIC_FORMS", None)
            res = ff.fill_form_fields(None, None, {}, {})
            self.assertEqual(res, (True, 2, ""))
            impl.assert_called_once()
            cap.assert_not_called()

    def test_fill_form_fields_flag_on_audits_and_preserves_result(self):
        import core.common.form_filler as ff

        tracker = SnapshotTracker()
        snap = build_snapshot(_raw(), url="https://example.com/apply", tracker=tracker)
        expected = (False, 1, "unanswered_required_question: Why do you want to work here? *")
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FORMS": "1"}), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=expected) as impl, \
             mock.patch("core.forms.integration.capture", return_value=(tracker, snap)) as cap, \
             mock.patch("core.forms.integration.finish_audit") as fin:
            res = ff.fill_form_fields(None, None, {}, {}, job_title="AI Engineer", company="Acme")
        self.assertEqual(res, expected)  # behaviour unchanged even on early-return failure
        impl.assert_called_once()
        cap.assert_called_once()
        fin.assert_called_once()
        kwargs = fin.call_args.kwargs
        self.assertEqual(kwargs["outcome"], expected)
        self.assertEqual(kwargs["job_title"], "AI Engineer")

    def test_audit_failure_never_breaks_fill(self):
        import core.common.form_filler as ff

        tracker = SnapshotTracker()
        snap = build_snapshot(_raw(), url="https://example.com/apply", tracker=tracker)
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FORMS": "1"}), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=(True, 3, "")), \
             mock.patch("core.forms.integration.capture", return_value=(tracker, snap)), \
             mock.patch("core.forms.integration.finish_audit", side_effect=RuntimeError("boom")):
            res = ff.fill_form_fields(None, None, {}, {})
        self.assertEqual(res, (True, 3, ""))


class RealDomSemanticFormTests(unittest.TestCase):
    """Real Chromium DOM validation against a local fixture form (no network, no portal, no submit)."""

    def _launch(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # pragma: no cover - optional
            self.skipTest(f"playwright unavailable: {exc}")
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception as exc:  # pragma: no cover - optional browser
            pw.stop()
            self.skipTest(f"chromium unavailable: {exc}")
        return pw, browser

    def test_snapshot_classify_fill_and_audit_on_real_dom(self):
        from core.common.form_filler import fill_form_fields

        pw, browser = self._launch()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        try:
            page = browser.new_page()
            page.goto(FIXTURE_FORM.as_uri())
            # 1) semantic snapshot on real DOM
            tracker = SnapshotTracker()
            snap = snapshot_page(page, tracker=tracker)
            labels = {(e.label or e.name).strip(): e for e in snap.elements}
            for expected in ("First name *", "Email address *", "Country *", "Upload resume *",
                             "Why do you want to work here? *", "Expected salary (USD)"):
                self.assertIn(expected, labels, f"missing label {expected!r} in {sorted(labels)}")
            self.assertFalse(labels["First name *"].has_value)
            self.assertTrue(labels["First name *"].required)
            self.assertEqual(labels["Upload resume *"].field_type, "file")
            # 2) deterministic classification on real DOM
            rows = classify_snapshot(snap)
            by_label = {r["label"]: r for r in rows}
            self.assertEqual(by_label["First name *"]["canonical_key"], "first_name")
            self.assertEqual(by_label["Email address *"]["canonical_key"], "email")
            self.assertEqual(by_label["LinkedIn profile"]["canonical_key"], "linkedin")
            self.assertEqual(by_label["Country *"]["canonical_key"], "country")
            self.assertEqual(by_label["Expected salary (USD)"]["canonical_key"], "salary")
            self.assertTrue(by_label["Expected salary (USD)"]["sensitive"])
            self.assertEqual(by_label["Upload resume *"]["canonical_key"], "resume")
            self.assertEqual(by_label["Are you authorized to work in the United States without visa sponsorship? *"]["canonical_key"], "work_authorization")
            self.assertEqual(by_label["Why do you want to work here? *"]["canonical_key"], "custom_question")
            self.assertTrue(by_label["Why do you want to work here? *"]["needs_review"])
            self.assertEqual(by_label["I agree to the privacy policy *"]["canonical_key"], "consent")
            # label-less react-select style combobox resolves its label from the field container
            self.assertEqual(by_label["Do you require visa sponsorship? *"]["canonical_key"], "sponsorship")
            self.assertTrue(by_label["Do you require visa sponsorship? *"]["sensitive"])

            # 3) fill with the semantic audit enabled (flag on) on the real DOM
            audit_dir = Path(tmp.name) / "audit"
            answers_path = Path(tmp.name) / "unknown_questions.json"
            answer_bank = {
                "First name": "Testfirst",
                "Last name": "Testlast",
                "Email address": "candidate@example.com",
                "Mobile phone": "9999999999",
                "LinkedIn profile": "https://linkedin.example/in/test",
                "Country": "India",
                "Expected salary (USD)": "95000",
                "Are you authorized to work in the United States without visa sponsorship?": "No",
                "I agree to the privacy policy": "Yes",
            }
            profile = {
                "firstName": "Testfirst", "lastName": "Testlast", "fullName": "Testfirst Testlast",
                "email": "candidate@example.com", "phone": "9999999999", "city": "Pune",
                "country": "India", "linkedin": "https://linkedin.example/in/test",
            }
            with mock.patch.dict(os.environ, {"MK_SEMANTIC_FORMS": "1", "MK_FORMS_AUDIT_DIR": str(audit_dir)}):
                ok, filled, reason = fill_form_fields(
                    page, page, answer_bank, profile, answers_path=str(answers_path),
                    job_title="AI Engineer", company="Acme Corp", require_all_required=False,
                )
            self.assertTrue(ok, reason)
            self.assertGreaterEqual(filled, 5)
            self.assertEqual(page.input_value("#first_name"), "Testfirst")
            self.assertEqual(page.input_value("#email"), "candidate@example.com")
            self.assertEqual(page.input_value("#country"), "in")
            self.assertTrue(page.is_checked("#consent"))
            # required resume upload had no file path → left for review; nothing submitted
            self.assertIsNone(page.get_attribute("body", "data-submitted"))
            # 4) audit record written with classified controls and unfilled required
            audit_file = audit_dir / "snapshot_audit.jsonl"
            self.assertTrue(audit_file.is_file(), "audit record missing")
            record = json.loads(audit_file.read_text(encoding="utf-8").strip().splitlines()[-1])
            self.assertEqual(record["fill_ok"], True)
            self.assertEqual(record["job_title"], "AI Engineer")
            self.assertGreaterEqual(record["elements"], 8)
            self.assertIn("Upload resume *", record["unfilled_required"])
            self.assertIn("Expected salary (USD)", record["sensitive"])
            # post-snapshot reflects the values that were actually filled
            post = snapshot_page(page)
            post_labels = {(e.label or e.name).strip(): e for e in post.elements}
            self.assertTrue(post_labels["First name *"].has_value)
            self.assertTrue(post_labels["Country *"].has_value)
            self.assertFalse(post_labels["Upload resume *"].has_value)
            # no personal values stored in audit/snapshot output
            self.assertNotIn("Testfirst", audit_file.read_text(encoding="utf-8"))
        finally:
            browser.close()
            pw.stop()


if __name__ == "__main__":
    unittest.main()
