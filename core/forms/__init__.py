"""Semantic form snapshots and deterministic field classification."""

from core.forms.classifier import CANONICAL_KEYS, Classification, classify_field, classify_snapshot
from core.forms.integration import audit_snapshot, capture, finish_audit, semantic_forms_enabled
from core.forms.snapshot import (
    ElementSnapshot,
    FormSnapshot,
    SnapshotTracker,
    build_snapshot,
    refresh_needed,
    snapshot_page,
)

__all__ = [
    "CANONICAL_KEYS",
    "Classification",
    "ElementSnapshot",
    "FormSnapshot",
    "SnapshotTracker",
    "audit_snapshot",
    "build_snapshot",
    "capture",
    "classify_field",
    "classify_snapshot",
    "finish_audit",
    "refresh_needed",
    "semantic_forms_enabled",
    "snapshot_page",
]
