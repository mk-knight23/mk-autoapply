"""Concurrent campaign orchestration for MK AutoApply.

Independent platform workers as separate OS processes (Playwright sync objects
are not cross-thread safe), bounded apply concurrency on the shared Chrome
CDP session, per-worker state/logs, a live dashboard and file-based controls.
"""

from core.orchestration.config import ExecutionConfig
from core.orchestration.workers import WorkerSpec, build_workers

__all__ = ["ExecutionConfig", "WorkerSpec", "build_workers"]
