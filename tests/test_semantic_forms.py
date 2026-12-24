"""Tests for semantic form snapshots and deterministic classification."""

from __future__ import annotations

import unittest

from core.forms.classifier import CANONICAL_KEYS, classify_field, classify_snapshot
from core.forms.snapshot import (
    SnapshotTracker,
    build_snapshot,
    refresh_needed,
    snapshot_page,
)


def _raw_elements():
    return [
        {"tag": "input", "id": "first", "type": "text", "label": "First name", "required": True, "has_value": True, "value_length": 5, "visible": True, "enabled": True},
        {"tag": "input", "id": "email", "type": "email", "label": "Email address", "autocomplete": "email", "has_value": False},
        {"tag": "input", "id": "cv", "type": "file", "label": "Upload resume", "required": True},
        {"tag": "select", "id": "country", "label": "Country", "options": ["India", "United States"], "required": True},
        {"tag": "textarea", "id": "q1", "label": "Why do you want to work here?", "required": False},
        {"tag": "button", "id": "submit", "role": "button", "aria_name": "Submit application"},
        {"tag": "input", "id": "hidden", "type": "hidden"},
    ]


class SnapshotTests(unittest.TestCase):
    def test_build_snapshot_refs_and_privacy(self):
        tracker = SnapshotTracker()
        snap = build_snapshot(_raw_elements(), url="https://boards.greenhouse.io/acme/jobs/1", tracker=tracker)
        refs = [e.ref for e in snap.elements]
        self.assertEqual(refs, ["@e1", "@e2", "@e3", "@e4", "@e5", "@e6", "@e7"])
        first = snap.resolve("@e1")
        self.assertIsNotNone(first)
        self.assertTrue(first.required)
        self.assertTrue(first.has_value)
        self.assertEqual(first.value_length, 5)
        # snapshots never carry raw personal values
        dumped = str(snap.to_dict())
        self.assertNotIn("'value':", dumped)
        self.assertNotIn('"value":', dumped)
        self.assertEqual(snap.resolve("@e99"), None)
        self.assertEqual(snap.generation, 0)
        self.assertTrue(tracker.is_current(snap))

    def test_tracker_invalidates_on_navigation_reload_modal_frame(self):
        tracker = SnapshotTracker()
        snap = build_snapshot(_raw_elements(), url="https://example.com/apply", tracker=tracker)
        for event in (tracker.on_navigation, tracker.on_reload, tracker.on_dom_mutation, tracker.on_modal, tracker.on_frame_change, tracker.on_conditional_field):
            tracker2 = SnapshotTracker()
            tracker2.adopt(snap)
            event()
            tracker = tracker2
        tracker.on_navigation()
        self.assertFalse(snap.valid)
        self.assertEqual(snap.invalidation_reason, "navigation")
        self.assertIsNone(snap.resolve("@e1"))
        self.assertFalse(tracker.is_current(snap))
        self.assertTrue(refresh_needed(snap, tracker))
        fresh = build_snapshot(_raw_elements(), url="https://example.com/step-2", tracker=tracker)
        self.assertGreater(fresh.generation, snap.generation)
        self.assertNotEqual(fresh.token, snap.token)
        self.assertTrue(tracker.is_current(fresh))
        self.assertFalse(refresh_needed(fresh, tracker))

    def test_snapshot_page_uses_page_evaluate(self):
        class FakePage:
            url = "https://jobs.example.com/apply"

            def evaluate(self, js):
                self.js = js
                return _raw_elements()

        page = FakePage()
        snap = snapshot_page(page)
        self.assertEqual(snap.url, "https://jobs.example.com/apply")
        self.assertEqual(len(snap.elements), 7)
        self.assertIn("aria-label", page.js)  # real JS extractor used

    def test_classifier_maps_canonical_fields(self):
        snap = build_snapshot(_raw_elements(), url="https://example.com/apply")
        rows = {r["ref"]: r for r in classify_snapshot(snap)}
        self.assertEqual(rows["@e1"]["canonical_key"], "first_name")
        self.assertEqual(rows["@e2"]["canonical_key"], "email")
        self.assertEqual(rows["@e3"]["canonical_key"], "resume")
        self.assertEqual(rows["@e4"]["canonical_key"], "country")
        self.assertEqual(rows["@e5"]["canonical_key"], "custom_question")
        self.assertTrue(rows["@e5"]["needs_review"])
        # buttons are not classified as answer fields; hidden inputs excluded
        self.assertNotIn("@e6", rows)
        self.assertNotIn("@e7", rows)

    def test_classifier_sensitive_flags(self):
        cases = {
            "Expected salary (USD)": "salary",
            "What is your notice period?": "notice_period",
            "Will you require visa sponsorship?": "sponsorship",
            "Are you authorized to work in the United States?": "work_authorization",
            "I consent to the privacy policy": "consent",
            "LinkedIn profile URL": "linkedin",
            "GitHub username": "github",
            "Full name": "full_name",
            "Last name": "last_name",
            "Mobile phone": "phone",
        }
        for label, expected in cases.items():
            el = {"label": label, "field_type": "text"}
            cls = classify_field(el)
            self.assertEqual(cls.canonical_key, expected, label)
            self.assertIn(cls.canonical_key, CANONICAL_KEYS)
            if expected in {"salary", "notice_period", "sponsorship", "work_authorization", "consent"}:
                self.assertTrue(cls.sensitive, label)
        unknown = classify_field({"label": "Describe your favourite colour", "field_type": "text"})
        self.assertEqual(unknown.canonical_key, "custom_question")
        self.assertTrue(unknown.needs_review)
        by_type = classify_field({"label": "Contact", "field_type": "tel"})
        self.assertEqual(by_type.canonical_key, "phone")
        by_ac = classify_field({"label": "Your name", "autocomplete": "given-name"})
        self.assertEqual(by_ac.canonical_key, "first_name")


if __name__ == "__main__":
    unittest.main()
