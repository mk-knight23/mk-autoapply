"""Tests for P3 semantic classification-assisted filling (flag MK_SEMANTIC_FILL=1)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.forms.assist import (
    CANONICAL_QUESTION,
    ELEMENT_INDEX_JS,
    element_for,
    question_for,
    semantic_fill_enabled,
)
from core.forms.snapshot import build_snapshot

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "forms" / "labelless_form.html"

PROFILE = {
    "candidateId": "MK-0003",
    "firstName": "Owais",
    "lastName": "Qazi",
    "fullName": "Owais Qazi",
    "email": "owais@example.com",
    "phone": "9876543210",
    "city": "Pune",
    "country": "India",
    "yearsOfExperience": "3",
    "degree": "B.Tech",
    "skills": ["Python"],
    "linkedin": "https://linkedin.com/in/owais",
    "github": "https://github.com/owais",
    "website": "https://owais.example",
    "expectedSalary": "1500000",
    "noticePeriod": "30 days",
    "requiresSponsorship": True,
    "authorizedCountries": ["India"],
}


class FakeField:
    """Minimal Locator double: returns a DOM index for the snapshot selector JS."""

    def __init__(self, index: int, tag: str = "input"):
        self.index = index
        self.tag = tag

    def evaluate(self, js: str):
        if "indexOf" in js:
            return self.index
        return self.tag


def _snapshot_raw():
    return [
        {"tag": "input", "id": "x_given", "type": "text", "role": "textbox", "label": "",
         "autocomplete": "given-name", "required": True, "has_value": False, "visible": True, "enabled": True},
        {"tag": "input", "id": "x_email", "type": "email", "role": "textbox", "label": "Email address *",
         "autocomplete": "email", "required": True, "has_value": False, "visible": True, "enabled": True},
        {"tag": "input", "id": "x_unknown", "type": "text", "role": "textbox", "label": "",
         "has_value": False, "visible": True, "enabled": True},
        {"tag": "input", "id": "hidden_field", "type": "text", "role": "textbox", "label": "First name",
         "autocomplete": "given-name", "visible": False, "enabled": True},
    ]


class AssistUnitTests(unittest.TestCase):
    def test_flag_parsing(self):
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FILL": "1"}):
            self.assertTrue(semantic_fill_enabled())
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FILL": "0"}):
            self.assertFalse(semantic_fill_enabled())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MK_SEMANTIC_FILL", None)
            self.assertFalse(semantic_fill_enabled())

    def test_wrapper_flag_off_skips_snapshot(self):
        import core.common.form_filler as ff

        with mock.patch.dict(os.environ, {}, clear=False), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=(True, 1, "")) as impl, \
             mock.patch("core.forms.integration.capture") as cap:
            os.environ.pop("MK_SEMANTIC_FILL", None)
            os.environ.pop("MK_SEMANTIC_FORMS", None)
            ff.fill_form_fields(None, None, {}, {})
            impl.assert_called_once()
            self.assertIsNone(impl.call_args.kwargs.get("semantic_snapshot"))
            cap.assert_not_called()

    def test_semantic_fill_flag_passes_snapshot_without_audit(self):
        import core.common.form_filler as ff
        from core.forms.snapshot import SnapshotTracker

        snap = build_snapshot(_snapshot_raw(), url="https://example.com/apply")
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FILL": "1"}, clear=False), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=(True, 2, "")) as impl, \
             mock.patch("core.forms.integration.capture", return_value=(SnapshotTracker(), snap)) as cap, \
             mock.patch("core.forms.integration.finish_audit") as fin:
            os.environ.pop("MK_SEMANTIC_FORMS", None)
            res = ff.fill_form_fields(None, None, {}, {})
        self.assertEqual(res, (True, 2, ""))
        cap.assert_called_once()
        self.assertIs(impl.call_args.kwargs["semantic_snapshot"], snap)
        fin.assert_not_called()

    def test_both_flags_capture_pass_and_audit(self):
        import core.common.form_filler as ff
        from core.forms.snapshot import SnapshotTracker

        snap = build_snapshot(_snapshot_raw(), url="https://example.com/apply")
        with mock.patch.dict(os.environ, {"MK_SEMANTIC_FILL": "1", "MK_SEMANTIC_FORMS": "1"}, clear=False), \
             mock.patch.object(ff, "_fill_form_fields_impl", return_value=(True, 1, "")) as impl, \
             mock.patch("core.forms.integration.capture", return_value=(SnapshotTracker(), snap)), \
             mock.patch("core.forms.integration.finish_audit") as fin:
            ff.fill_form_fields(None, None, {}, {})
        self.assertIs(impl.call_args.kwargs["semantic_snapshot"], snap)
        fin.assert_called_once()

    def test_question_for_confident_and_unknown(self):
        snap = build_snapshot(_snapshot_raw(), url="https://example.com/apply")
        self.assertEqual(question_for(snap, FakeField(0)), "First name")
        self.assertEqual(question_for(snap, FakeField(1)), "Email address")
        self.assertIsNone(question_for(snap, FakeField(2)), "unmatched field must stay unmapped")
        self.assertIsNone(question_for(snap, FakeField(3)), "invisible field must be rejected")
        self.assertIsNone(question_for(snap, FakeField(99)), "out-of-range index")
        self.assertIsNone(question_for(None, FakeField(0)))

    def test_stale_dom_rejected_on_tag_or_validity(self):
        snap = build_snapshot(_snapshot_raw(), url="https://example.com/apply")
        self.assertIsNotNone(element_for(snap, FakeField(0, tag="input")))
        self.assertIsNone(element_for(snap, FakeField(0, tag="textarea")), "tag mismatch => DOM shifted")
        self.assertIsNone(element_for(snap, FakeField(0, tag="")), "unknown live tag rejected")
        snap.invalidate("dom_mutation")
        self.assertIsNone(element_for(snap, FakeField(0)))

    def test_canonical_phrases_resolve_from_profile_and_never_fabricate(self):
        from core.common.form_filler import resolve_field_answer

        for key, question in CANONICAL_QUESTION.items():
            with self.subTest(key=key):
                # With a real profile/answer the phrase resolves via the existing pipeline.
                val = resolve_field_answer(question, {}, PROFILE)
                self.assertIsNotNone(val, f"{key} did not resolve for profile")
                # With an empty non-owner profile nothing is fabricated (consent is an existing
                # blanket privacy-policy rule, not a candidate fact).
                if key == "consent":
                    continue
                self.assertIsNone(resolve_field_answer(question, {}, {"candidateId": "MK-0003"}),
                                  f"{key} fabricated a value without profile data")

    def test_element_index_js_matches_snapshot_selector(self):
        from core.forms.snapshot import SNAPSHOT_JS

        self.assertIn("Array.prototype.indexOf", ELEMENT_INDEX_JS)
        for token in ("input:not([type=\"hidden\"])", "select", "textarea", "[role=\"combobox\"]", "[contenteditable=\"true\"]"):
            self.assertIn(token, SNAPSHOT_JS)


class RealDomAssistTests(unittest.TestCase):
    """Real headless Chromium against tests/fixtures/forms/labelless_form.html (no network)."""

    def _launch(self):
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:  # pragma: no cover
            self.skipTest(f"playwright unavailable: {exc}")
        pw = sync_playwright().start()
        try:
            browser = pw.chromium.launch(headless=True)
        except Exception:
            # Bundled Chromium may not be installed; fall back to local Chrome if present.
            chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
            try:
                browser = pw.chromium.launch(executable_path=chrome, headless=True)
            except Exception as exc:  # pragma: no cover
                pw.stop()
                self.skipTest(f"chromium unavailable: {exc}")
        return pw, browser

    def _fill(self, page, tmpdir, flag_on: bool):
        from core.common.form_filler import fill_form_fields

        env = {"MK_FORMS_AUDIT_DIR": tmpdir}
        if flag_on:
            env["MK_SEMANTIC_FILL"] = "1"
        page.goto(FIXTURE.as_uri())
        with mock.patch.dict(os.environ, env, clear=False):
            if flag_on:
                os.environ.pop("MK_SEMANTIC_FORMS", None)
            return fill_form_fields(page, page, {}, PROFILE, answers_path=str(Path(tmpdir) / "unknown.json"))

    def test_labelless_control_filled_only_with_flag(self):
        pw, browser = self._launch()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        try:
            page = browser.new_page()
            # Flag off: label-less control is skipped (pre-existing behaviour), labelled email filled.
            result_off = self._fill(page, tmp.name, flag_on=False)
            self.assertEqual(page.input_value("#x_given"), "")
            self.assertEqual(page.input_value("#x_email"), "owais@example.com")
            self.assertIs(result_off[0], True)

            # Flag on: classification supplies "First name" -> resolved from profile -> filled.
            result_on = self._fill(page, tmp.name, flag_on=True)
            self.assertEqual(page.input_value("#x_given"), "Owais")
            self.assertEqual(page.input_value("#x_email"), "owais@example.com")
            # Unresolvable label-less control stays empty and is NOT recorded as an unknown question.
            self.assertEqual(page.input_value("#x_unknown"), "")
            unknown_path = Path(tmp.name) / "unknown.json"
            if unknown_path.is_file():
                self.assertNotIn("First name", unknown_path.read_text(encoding="utf-8"))
                self.assertNotIn("Full name", unknown_path.read_text(encoding="utf-8"))
            self.assertTrue(result_on[0], result_on)
            self.assertGreaterEqual(result_on[1], 2)
            # Never submitted.
            self.assertEqual(page.evaluate("document.body.dataset.submitted || ''"), "")
        finally:
            browser.close()
            pw.stop()


if __name__ == "__main__":
    unittest.main()
