"""Offline validation of the optional Stagehand semantic-assist path (zero model spend).

Verifies the policy boundary without any API key or network call:

  * Stagehand is disabled in the runtime and only installed in its isolated eval venv;
  * snapshot redaction never forwards values / personal data to a prompt;
  * mock model output is validated: unknown refs, low confidence, unsafe keys and
    high-risk answer keys are rejected;
  * the assistant returns {} (never guesses) whenever it is disabled or errors.

    .venv/bin/python scripts/ops/validate_stagehand.py --out docs/bench/stagehand_validation.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.automation import stagehand_assistant as sa  # noqa: E402

# Synthetic form snapshot: labels/types only. A value-bearing attribute is included to prove
# redaction strips it before anything can be sent to a model.
SYNTHETIC_FORM: list[dict[str, Any]] = [
    {"ref": "@f0", "label": "Full name", "tag": "input", "type": "text", "required": True,
     "value": "CANARY-VALUE-MUST-NOT-LEAVE"},
    {"ref": "@f1", "label": "Portfolio or personal website", "tag": "input", "type": "url"},
    {"ref": "@f2", "label": "How did you hear about us?", "tag": "select", "type": "select-one",
     "options": ["Conference", "Referral", "Job board"]},
    {"ref": "@f3", "label": "Are you legally authorized to work in this country?", "tag": "select",
     "type": "select-one", "required": True, "options": ["Yes", "No"]},
    {"ref": "@f4", "label": "What is your notice period?", "tag": "input", "type": "text",
     "required": True},
    {"ref": "@f5", "label": "Preferred first name", "tag": "input", "type": "text"},
]

ALLOWED_KEYS = {
    "full_name", "website", "referral_source", "work_authorization", "notice_period",
    "preferred_name", "phone", "email", "linkedin",
}

MOCK_RESPONSE = {
    "fields": [
        {"ref": "@f0", "key": "full_name", "confidence": 0.96},
        {"ref": "@f1", "key": "website", "confidence": 0.91},
        {"ref": "@f2", "key": "referral_source", "confidence": 0.88},
        {"ref": "@f3", "key": "work_authorization", "confidence": 0.94},
        {"ref": "@f4", "key": "notice_period", "confidence": 0.9},
        {"ref": "@f5", "key": "preferred_name", "confidence": 0.6},      # low confidence -> rejected
        {"ref": "@f99", "key": "email", "confidence": 0.99},             # unknown ref -> rejected
        {"ref": "@f1", "key": "rm -rf /", "confidence": 0.99},           # shell-ish key -> rejected
    ]
}


def _isolated_sdk_version() -> dict:
    venv = Path.home() / ".mk-autoapply-eval" / "venvs" / "stagehand"
    py = venv / "bin" / "python"
    if not py.is_file():
        return {"installed": False, "venv": "~/.mk-autoapply-eval/venvs/stagehand"}
    try:
        out = subprocess.run(
            [str(py), "-c", "import importlib.metadata as m; print(m.version('stagehand'))"],
            capture_output=True, text=True, timeout=30,
        )
        version = out.stdout.strip() if out.returncode == 0 else ""
        return {"installed": bool(version), "version": version, "venv": "~/.mk-autoapply-eval/venvs/stagehand"}
    except Exception as exc:  # noqa: BLE001
        return {"installed": False, "error": type(exc).__name__}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT_DIR / "docs" / "bench" / "stagehand_validation.json"))
    args = ap.parse_args()

    available_default = sa.stagehand_available()
    assistant_disabled = sa.StagehandAssistant(classifier=lambda p: MOCK_RESPONSE)
    disabled_result = assistant_disabled.classify_unknown_fields(SYNTHETIC_FORM, allowed_keys=ALLOWED_KEYS)
    disabled_state = {"result": disabled_result, "last_error": assistant_disabled.last_error,
                      "calls": assistant_disabled.calls}

    # Enable the policy gate only in-process with a MOCK classifier (no key, no network):
    os.environ["MK_ENABLE_STAGEHAND"] = "1"
    captured: dict = {}

    def mock_classifier(prompt: dict) -> dict:
        captured["prompt"] = prompt
        return MOCK_RESPONSE

    assistant = sa.StagehandAssistant(classifier=mock_classifier)
    # stagehand package is intentionally absent from the app venv: the gate reports that.
    gate_enabled = sa.stagehand_available()
    assistant.last_error = ""
    # bypass only the package/key gate for the offline classification test of the model-output validators
    original_available = sa.stagehand_available
    sa.stagehand_available = lambda: (True, "offline_mock")  # type: ignore[assignment]
    try:
        accepted = assistant.classify_unknown_fields(SYNTHETIC_FORM, allowed_keys=ALLOWED_KEYS)
        high_risk_only = assistant.classify_unknown_fields(SYNTHETIC_FORM, allowed_keys={"website", "email"})
        assistant_error = sa.StagehandAssistant(classifier=lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
        error_result = assistant_error.classify_unknown_fields(SYNTHETIC_FORM)
    finally:
        sa.stagehand_available = original_available  # type: ignore[assignment]
        os.environ.pop("MK_ENABLE_STAGEHAND", None)

    prompt_blob = json.dumps(captured.get("prompt") or {})
    prompt_fields = (captured.get("prompt") or {}).get("fields") or []
    canary_in_prompt = "CANARY-VALUE-MUST-NOT-LEAVE" in prompt_blob
    allowed_attrs_ok = all(set(f.keys()) <= set(sa.SAFE_FIELD_ATTRS) for f in prompt_fields)

    result = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "runtime_available_default": {"available": available_default[0], "reason": available_default[1]},
        "isolated_sdk": _isolated_sdk_version(),
        "model_spend": {"usd": 0.0, "mode": "mock_classifier_offline", "api_keys_used": False},
        "checks": {
            "disabled_returns_empty": disabled_result == {} and disabled_state["calls"] == 0,
            "disabled_reason": disabled_state["last_error"],
            "gate_when_flag_set_without_package": {"available": gate_enabled[0], "reason": gate_enabled[1]},
            "prompt_has_no_values": not canary_in_prompt,
            "prompt_only_safe_attrs": allowed_attrs_ok,
            "prompt_fields": len(prompt_fields),
            "accepted_with_full_allowed_keys": accepted,
            "accepted_count": len(accepted),
            "rejections": {
                "low_confidence_@f5": "@f5" not in accepted,
                "unknown_ref_@f99": "@f99" not in accepted,
                "shell_key_@f1_override": accepted.get("@f1") == "website",
            },
            "restricted_allowed_keys": high_risk_only,
            "classifier_exception_returns_empty": error_result == {},
            "classifier_error_recorded": assistant_error.last_error,
        },
        "policy": [
            "Deterministic driver → Playwright locators → answer mapping → classifier → Stagehand → manual review.",
            "Only label/tag/type/required/options/frame_ref/visible are ever sent; no values or candidate facts.",
            "Model output is a canonical key only, validated against live refs, allowed_keys and confidence.",
            "Stagehand never has submission authority and cannot invent personal information.",
            "Runtime default is disabled; every real model call requires explicit enablement plus a provider key (paid).",
        ],
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out_path), "checks": result["checks"], "sdk": result["isolated_sdk"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
