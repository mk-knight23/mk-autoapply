"""Read-only diagnostics and connector registry."""

from core.diagnostics.connectors import connector_rows, connector_summary
from core.diagnostics.doctor import CheckResult, redact, run_checks, run_doctor

__all__ = ["CheckResult", "connector_rows", "connector_summary", "redact", "run_checks", "run_doctor"]
