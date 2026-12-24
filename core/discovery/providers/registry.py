"""Discovery provider registry: enablement, availability and capability reporting."""

from __future__ import annotations

import os
from typing import Any

from core.discovery.providers.base import DiscoveryProvider
from core.discovery.providers.crawl4ai_provider import Crawl4AIProvider
from core.discovery.providers.firecrawl_provider import FirecrawlProvider
from core.discovery.providers.httpx_provider import HttpxProvider
from core.discovery.providers.lightweight_browser import LightweightBrowserProvider
from core.discovery.providers.official_ats import OfficialAtsProvider
from core.discovery.providers.scrapling_provider import ScraplingProvider


def default_providers(admission=None, capacity=None) -> dict[str, DiscoveryProvider]:
    return {
        "official_ats": OfficialAtsProvider(admission=admission),
        "httpx": HttpxProvider(admission=admission),
        "scrapling": ScraplingProvider(),
        "crawl4ai": Crawl4AIProvider(admission=admission),
        "firecrawl": FirecrawlProvider(),
        # Disabled until an engine is benchmark-qualified (availability() checks the gate).
        # The governor admission predicate and capacity callback also gate engine launches.
        "lightweight_browser": LightweightBrowserProvider(admission=admission, capacity=capacity),
    }


class ProviderRegistry:
    """Holds provider instances; enablement follows each provider's own safe default."""

    def __init__(self, providers: dict[str, DiscoveryProvider] | None = None, *, admission=None,
                 capacity=None):
        self._providers: dict[str, DiscoveryProvider] = dict(
            providers or default_providers(admission=admission, capacity=capacity)
        )

    def names(self) -> list[str]:
        return list(self._providers)

    def get(self, name: str) -> DiscoveryProvider:
        key = str(name or "").strip().lower()
        if key not in self._providers:
            raise KeyError(f"unknown discovery provider: {name}")
        return self._providers[key]

    def register(self, provider: DiscoveryProvider) -> None:
        self._providers[provider.capabilities.name] = provider

    def is_available(self, name: str) -> tuple[bool, str]:
        try:
            return self.get(name).available()
        except KeyError as exc:
            return False, str(exc)

    def describe_all(self) -> list[dict[str, Any]]:
        rows = [p.describe() for p in self._providers.values()]
        rows.sort(key=lambda r: r["name"])
        return rows

    def available_names(self) -> list[str]:
        return [name for name in self._providers if self.is_available(name)[0]]


def env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}
