"""Optional Stagehand-assisted form intelligence (experimental, disabled by default).

Stagehand (browserbase/stagehand, Python SDK 4.5.0 — MIT) is installed only in the isolated
evaluation venv ``~/.mk-autoapply-eval/venvs/stagehand``; it is **not** a runtime dependency of
mk-autoapply-core and the core venv does not import it.

Policy (enforced here, not left to callers):
  * deterministic path first — this assistant is only consulted for unresolved form fields;
  * only *labels/types/required/options* of a form snapshot are ever sent to a model —
    never candidate answers, résumés, cookies, tokens, emails or profile values;
  * model output is a classification (mapping a control to a canonical answer-bank key), never
    an answer value; it is validated against the live snapshot refs before use;
  * Stagehand may not decide qualifications, work authorization, salary or legal answers;
  * the application works unchanged when no API key or package is present.

Enable with ``MK_ENABLE_STAGEHAND=1`` plus a provider key (e.g. ``ANTHROPIC_API_KEY``) in the
environment where the evaluation venv runs. Default state: unavailable/disabled.
"""

from __future__ import annotations

import importlib.util
import os
import re
from dataclasses import dataclass, field
from typing import Any, Callable

HIGH_RISK_KEYS = frozenset(
    {
        "work_authorization",
        "visa_sponsorship",
        "salary",
        "expected_salary",
        "notice_period",
        "start_date",
        "gender",
        "race",
        "ethnicity",
        "veteran_status",
        "disability_status",
        "criminal_history",
        "consent",
        "signature",
    }
)

SAFE_FIELD_ATTRS = ("ref", "label", "tag", "type", "required", "options", "frame_ref", "visible")

_ANSWER_KEY_RE = re.compile(r"^[a-zA-Z0-9 _\-./?()'*]{1,120}$")
_SHELLISH_RE = re.compile(
    r"\b(rm|sudo|curl|wget|bash|sh|zsh|python3?|eval|exec|chmod|chown|kill|pkill|nc|ssh|scp|powershell|cmd)\b",
    re.I,
)


def _safe_key(key: str) -> bool:
    if not _ANSWER_KEY_RE.match(key) or not any(ch.isalpha() for ch in key):
        return False
    return not _SHELLISH_RE.search(key)


@dataclass
class FormFieldOutline:
    """Redacted view of a form control — no values, no personal data."""

    ref: str
    label: str
    tag: str = ""
    type: str = ""
    required: bool = False
    options: list[str] = field(default_factory=list)
    frame_ref: str = ""
    visible: bool = True

    def to_prompt_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "label": self.label[:160],
            "tag": self.tag,
            "type": self.type,
            "required": self.required,
            "options": [str(o)[:60] for o in self.options[:40]],
            "frame_ref": self.frame_ref,
            "visible": self.visible,
        }


def redact_snapshot(elements: list[dict[str, Any]]) -> list[FormFieldOutline]:
    """Strip any value-bearing attribute from snapshot elements (privacy guard)."""
    out: list[FormFieldOutline] = []
    for idx, el in enumerate(elements):
        ref = str(el.get("ref") or f"@f{idx}")
        out.append(
            FormFieldOutline(
                ref=ref,
                label=str(el.get("label") or el.get("accessible_name") or "")[:200],
                tag=str(el.get("tag") or el.get("role") or "")[:24],
                type=str(el.get("type") or "")[:24],
                required=bool(el.get("required")),
                options=[str(o) for o in (el.get("options") or [])][:40],
                frame_ref=str(el.get("frame_ref") or ""),
                visible=bool(el.get("visible", True)),
            )
        )
    return out


def build_classification_prompt(outline: list[FormFieldOutline]) -> dict[str, Any]:
    """Structured request: classify controls into canonical answer keys only."""
    return {
        "task": "classify_form_fields",
        "instructions": (
            "For each control, return the canonical answer-bank key it corresponds to, or null. "
            "Never return an answer value, and never invent candidate facts. "
            "Reply strictly as JSON: {\"fields\": [{\"ref\": ..., \"key\": ...|null, \"confidence\": 0..1}]}."
        ),
        "fields": [f.to_prompt_dict() for f in outline],
    }


def validate_classification(
    response: Any,
    outline: list[FormFieldOutline],
    *,
    allowed_keys: set[str] | None = None,
    min_confidence: float = 0.75,
) -> dict[str, str]:
    """Accept only refs present in the live snapshot and safe canonical keys."""
    refs = {f.ref for f in outline}
    accepted: dict[str, str] = {}
    rows = response.get("fields") if isinstance(response, dict) else None
    if not isinstance(rows, list):
        return accepted
    for row in rows:
        if not isinstance(row, dict):
            continue
        ref = str(row.get("ref") or "")
        key = row.get("key")
        try:
            conf = float(row.get("confidence", 0))
        except (TypeError, ValueError):
            conf = 0.0
        if ref not in refs or not key or conf < min_confidence:
            continue
        key_s = str(key).strip()
        if not _safe_key(key_s):
            continue
        if allowed_keys is not None and key_s not in allowed_keys:
            continue
        accepted[ref] = key_s
    return accepted


def stagehand_available() -> tuple[bool, str]:
    """Whether the optional Stagehand path is enabled in this environment."""
    if os.environ.get("MK_ENABLE_STAGEHAND", "").strip().lower() not in {"1", "true", "yes", "on"}:
        return False, "disabled_by_default"
    if importlib.util.find_spec("stagehand") is None:
        return False, "stagehand_not_installed_in_runtime"
    providers = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY", "BROWSERBASE_API_KEY")
    if not any(os.environ.get(k) for k in providers):
        return False, "no_model_provider_key"
    return True, "enabled"


class StagehandAssistant:
    """Thin, policy-bound helper. The transport is injected so tests stay offline."""

    def __init__(self, classifier: Callable[[dict[str, Any]], Any] | None = None):
        self._classifier = classifier
        self.calls: int = 0
        self.last_error: str = ""

    def classify_unknown_fields(
        self,
        elements: list[dict[str, Any]],
        *,
        allowed_keys: set[str] | None = None,
        min_confidence: float = 0.75,
    ) -> dict[str, str]:
        """Classify unresolved fields; returns {} when disabled or on any failure."""
        ok, reason = stagehand_available()
        if not ok:
            self.last_error = reason
            return {}
        if self._classifier is None:
            self.last_error = "no_classifier_configured"
            return {}
        outline = redact_snapshot(elements)
        if not outline:
            return {}
        prompt = build_classification_prompt(outline)
        self.calls += 1
        try:
            response = self._classifier(prompt)
        except Exception as exc:  # noqa: BLE001 - optional path must never break filling
            self.last_error = f"classifier_error: {type(exc).__name__}"
            return {}
        return validate_classification(response, outline, allowed_keys=allowed_keys, min_confidence=min_confidence)
