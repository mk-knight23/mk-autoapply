"""Configurable concurrency controls for the campaign supervisor (``execution:``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

MAX_DISCOVERY_CONCURRENCY = 16
MAX_APPLICATION_TABS = 8


@dataclass
class ExecutionConfig:
    mode: str = "parallel"
    independent_platform_workers: bool = True
    discovery_concurrency: int = 8
    application_tab_concurrency: int = 4
    max_active_application_tabs: int = 4
    per_origin_submission_concurrency: int = 1
    preserve_session: bool = True
    checkpoint_enabled: bool = True
    fail_independently: bool = True
    worker_restart_limit: int = 2
    reconcile_interval_sec: int = 300
    apply_priority: list[str] = field(default_factory=list)
    enabled_workers: list[str] = field(default_factory=list)
    targets: dict[str, int] = field(default_factory=dict)
    # Adaptive resource governor (host memory/load + MK AutoApply RSS).
    resource_guard: bool = True
    resource_poll_interval_sec: int = 15
    automation_memory_soft_limit_mb: int = 6000
    automation_memory_hard_limit_mb: int = 8000
    resource_recovery_stable_samples: int = 3

    @classmethod
    def from_config(cls, config: dict[str, Any] | None) -> "ExecutionConfig":
        raw = dict((config or {}).get("execution") or {})
        cfg = cls(
            mode=str(raw.get("mode") or "parallel").strip().lower(),
            independent_platform_workers=bool(raw.get("independent_platform_workers", True)),
            discovery_concurrency=int(raw.get("discovery_concurrency", 8) or 8),
            application_tab_concurrency=int(raw.get("application_tab_concurrency", 4) or 4),
            max_active_application_tabs=int(raw.get("max_active_application_tabs", 4) or 4),
            per_origin_submission_concurrency=int(raw.get("per_origin_submission_concurrency", 1) or 1),
            preserve_session=bool(raw.get("preserve_session", True)),
            checkpoint_enabled=bool(raw.get("checkpoint_enabled", True)),
            fail_independently=bool(raw.get("fail_independently", True)),
            worker_restart_limit=int(raw.get("worker_restart_limit", 2)),
            reconcile_interval_sec=int(raw.get("reconcile_interval_sec", 300) or 300),
            apply_priority=[str(x) for x in (raw.get("apply_priority") or []) if str(x).strip()],
            enabled_workers=[str(x) for x in (raw.get("enabled_workers") or []) if str(x).strip()],
            targets={
                str(k): int(v)
                for k, v in (raw.get("targets") or {}).items()
                if isinstance(v, (int, float)) or str(v).isdigit()
            },
            resource_guard=bool(raw.get("resource_guard", True)),
            resource_poll_interval_sec=int(raw.get("resource_poll_interval_sec", 15) or 15),
            automation_memory_soft_limit_mb=int(raw.get("automation_memory_soft_limit_mb", 6000) or 6000),
            automation_memory_hard_limit_mb=int(raw.get("automation_memory_hard_limit_mb", 8000) or 8000),
            resource_recovery_stable_samples=int(raw["resource_recovery_stable_samples"] if raw.get("resource_recovery_stable_samples") is not None else 3),
        )
        return cfg.validate()

    def validate(self) -> "ExecutionConfig":
        """Clamp unsafe values; deterministic and unit-testable."""
        if self.mode not in ("parallel", "sequential"):
            self.mode = "parallel"
        self.discovery_concurrency = max(1, min(MAX_DISCOVERY_CONCURRENCY, int(self.discovery_concurrency)))
        self.application_tab_concurrency = max(1, min(MAX_APPLICATION_TABS, int(self.application_tab_concurrency)))
        self.max_active_application_tabs = max(1, min(MAX_APPLICATION_TABS, int(self.max_active_application_tabs)))
        # never let the tab cap exceed the configured max active tabs
        self.application_tab_concurrency = min(self.application_tab_concurrency,
                                               self.max_active_application_tabs)
        self.per_origin_submission_concurrency = max(1, int(self.per_origin_submission_concurrency))
        self.worker_restart_limit = max(0, min(10, int(self.worker_restart_limit)))
        self.reconcile_interval_sec = max(30, int(self.reconcile_interval_sec))
        self.resource_poll_interval_sec = max(5, min(300, int(self.resource_poll_interval_sec)))
        self.automation_memory_soft_limit_mb = max(500, int(self.automation_memory_soft_limit_mb))
        self.automation_memory_hard_limit_mb = max(
            self.automation_memory_soft_limit_mb + 500, int(self.automation_memory_hard_limit_mb)
        )
        self.resource_recovery_stable_samples = max(1, min(20, int(self.resource_recovery_stable_samples)))
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "independent_platform_workers": self.independent_platform_workers,
            "discovery_concurrency": self.discovery_concurrency,
            "application_tab_concurrency": self.application_tab_concurrency,
            "max_active_application_tabs": self.max_active_application_tabs,
            "per_origin_submission_concurrency": self.per_origin_submission_concurrency,
            "preserve_session": self.preserve_session,
            "checkpoint_enabled": self.checkpoint_enabled,
            "fail_independently": self.fail_independently,
            "worker_restart_limit": self.worker_restart_limit,
            "reconcile_interval_sec": self.reconcile_interval_sec,
            "apply_priority": list(self.apply_priority),
            "enabled_workers": list(self.enabled_workers),
            "targets": dict(self.targets),
            "resource_guard": self.resource_guard,
            "resource_poll_interval_sec": self.resource_poll_interval_sec,
            "automation_memory_soft_limit_mb": self.automation_memory_soft_limit_mb,
            "automation_memory_hard_limit_mb": self.automation_memory_hard_limit_mb,
            "resource_recovery_stable_samples": self.resource_recovery_stable_samples,
        }
