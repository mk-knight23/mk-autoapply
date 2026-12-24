"""Browser lifecycle package: centralized tab manager for MK AutoApply V1."""

from .tab_manager import (
    LEASE_SECONDS,
    TabLimitExceeded,
    TabLimits,
    TabManager,
    TabRecord,
    TabState,
    chrome_memory_mb,
    cdp_list_targets,
    get_tab_manager,
    redact_url,
)

__all__ = [
    "LEASE_SECONDS",
    "TabLimitExceeded",
    "TabLimits",
    "TabManager",
    "TabRecord",
    "TabState",
    "chrome_memory_mb",
    "cdp_list_targets",
    "get_tab_manager",
    "redact_url",
]
