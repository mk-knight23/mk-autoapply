"""Tests for the optional Stagehand assistant: privacy redaction, validation, disabled default."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from core.automation import stagehand_assistant as sa


class StagehandPolicyTests(unittest.TestCase):
    def test_disabled_by_default(self):
        env = {k: v for k, v in os.environ.items() if k != "MK_ENABLE_STAGEHAND"}
        with mock.patch.dict(os.environ, env, clear=True):
            ok, reason = sa.stagehand_available()
            self.assertFalse(ok)
            self.assertEqual(reason, "disabled_by_default")

    def test_redaction_strips_values(self):
        elements = [
            {"ref": "@e1", "label": "Email *", "tag": "input", "type": "email", "required": True,
             "value": "candidate@example.com", "options": ["a"]},
            {"ref": "@e2", "label": "Why us?", "tag": "textarea", "type": "textarea", "value": "My essay"},
        ]
        outline = sa.redact_snapshot(elements)
        prompt = sa.build_classification_prompt(outline)
        blob = json.dumps(prompt)
        self.assertNotIn("candidate@example.com", blob)
        self.assertNotIn("My essay", blob)
        self.assertEqual(prompt["task"], "classify_form_fields")
        self.assertEqual(len(prompt["fields"]), 2)
        self.assertEqual(set(prompt["fields"][0].keys()), {"ref", "label", "tag", "type", "required", "options", "frame_ref", "visible"})

    def test_validate_classification_filters(self):
        outline = [sa.FormFieldOutline(ref="@e1", label="Email"), sa.FormFieldOutline(ref="@e2", label="Country")]
        response = {"fields": [
            {"ref": "@e1", "key": "Email", "confidence": 0.95},
            {"ref": "@e2", "key": "Country", "confidence": 0.5},      # too low
            {"ref": "@e9", "key": "Email", "confidence": 0.99},       # not in snapshot
            {"ref": "@e2", "key": "rm -rf /", "confidence": 0.99},    # invalid key chars
        ]}
        accepted = sa.validate_classification(response, outline)
        self.assertEqual(accepted, {"@e1": "Email"})

    def test_validate_classification_respects_allowed_keys(self):
        outline = [sa.FormFieldOutline(ref="@e1", label="First name")]
        response = {"fields": [{"ref": "@e1", "key": "SomeOtherKey", "confidence": 0.9}]}
        self.assertEqual(sa.validate_classification(response, outline, allowed_keys={"First name"}), {})
        self.assertEqual(sa.validate_classification(response, outline, allowed_keys={"SomeOtherKey"}), {"@e1": "SomeOtherKey"})

    def test_assistant_returns_empty_when_disabled(self):
        assistant = sa.StagehandAssistant(classifier=lambda prompt: {"fields": []})
        elements = [{"ref": "@e1", "label": "Email"}]
        env = {k: v for k, v in os.environ.items() if k != "MK_ENABLE_STAGEHAND"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(assistant.classify_unknown_fields(elements), {})
            self.assertEqual(assistant.calls, 0)
            self.assertEqual(assistant.last_error, "disabled_by_default")

    def test_assistant_validates_classifier_output(self):
        assistant = sa.StagehandAssistant(
            classifier=lambda prompt: {"fields": [{"ref": "@e1", "key": "Email", "confidence": 0.9}]}
        )
        elements = [{"ref": "@e1", "label": "Email address *", "tag": "input", "type": "email"}]
        with mock.patch.object(sa, "stagehand_available", return_value=(True, "enabled")):
            result = assistant.classify_unknown_fields(elements, allowed_keys={"Email"})
        self.assertEqual(result, {"@e1": "Email"})
        self.assertEqual(assistant.calls, 1)

    def test_classifier_exception_does_not_propagate(self):
        assistant = sa.StagehandAssistant(classifier=lambda prompt: (_ for _ in ()).throw(RuntimeError("boom")))
        with mock.patch.object(sa, "stagehand_available", return_value=(True, "enabled")):
            result = assistant.classify_unknown_fields([{"ref": "@e1", "label": "X"}])
        self.assertEqual(result, {})
        self.assertIn("classifier_error", assistant.last_error)


if __name__ == "__main__":
    unittest.main()
