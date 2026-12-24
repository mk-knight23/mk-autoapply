"""Multi-provider public job discovery (shared catalog, resource-aware dispatching)."""

from __future__ import annotations

from core.discovery.dispatcher import AdaptiveDispatcher, DispatcherStats, DispatchOutcome
from core.discovery.manager import DiscoveryManager
from core.discovery.schema import NormalizedJob, normalize_job, to_shared_catalog_row, validate_job

__all__ = [
    "AdaptiveDispatcher",
    "DispatcherStats",
    "DispatchOutcome",
    "DiscoveryManager",
    "NormalizedJob",
    "normalize_job",
    "to_shared_catalog_row",
    "validate_job",
]
