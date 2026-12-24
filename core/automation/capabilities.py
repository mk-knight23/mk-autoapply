"""Browser/automation engine capability descriptors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Task kinds the router understands.
TASK_DISCOVER = "discover"
TASK_PREPARE = "prepare_application"
TASK_SUBMIT = "submit_application"

# Error categories where switching engines would mean evading a site restriction.
EVASION_CATEGORIES = frozenset(
    {"captcha", "rate_limit", "access_restricted", "auth_wall", "account_restricted", "bot_wall"}
)


@dataclass(frozen=True)
class EngineCapabilities:
    name: str
    kind: str  # api | http | html | browser | browser_cdp | cli | external | human
    discovery: bool = False
    application: bool = False
    requires_browser: bool = False
    requires_auth: bool = False
    requires_external_credentials: bool = False
    isolation: str = "n/a"  # per_candidate_profile | shared_context | none
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "discovery": self.discovery,
            "application": self.application,
            "requires_browser": self.requires_browser,
            "requires_auth": self.requires_auth,
            "requires_external_credentials": self.requires_external_credentials,
            "isolation": self.isolation,
            "notes": self.notes,
        }


ENGINE_CATALOG: dict[str, EngineCapabilities] = {
    "official_ats": EngineCapabilities("official_ats", "api", discovery=True, notes="Public Greenhouse/Lever/Ashby board JSON"),
    "httpx": EngineCapabilities("httpx", "http", discovery=True, notes="Public JSON feeds over httpx"),
    "scrapling": EngineCapabilities("scrapling", "html", discovery=True, notes="Browserless HTML listing extraction + adaptive relocation"),
    "crawl4ai": EngineCapabilities("crawl4ai", "html", discovery=True, notes="Optional multi-page crawl via local adaptive dispatcher"),
    # Lightweight engines: public discovery only until benchmark qualification promotes them.
    # Application capabilities are False regardless of CDP compatibility (policy: core/automation/engines).
    "lightpanda": EngineCapabilities("lightpanda", "browser_cdp", discovery=True, requires_browser=True, isolation="shared_context",
                                     notes="Lightweight Zig/V8 headless browser over CDP; public discovery only; benchmark-required"),
    "obscura": EngineCapabilities("obscura", "browser_cdp", discovery=True, requires_browser=True, isolation="shared_context",
                                  notes="Lightweight Rust engine with native rendering over CDP; public discovery + visual inspection; benchmark-required"),
    "moli": EngineCapabilities("moli", "browser_cdp", discovery=True, requires_browser=True, isolation="shared_context",
                               notes="Lightweight Rust runtime (CDP/WebDriver BiDi); compatibility candidate; benchmark-required"),
    "firefox": EngineCapabilities("firefox", "browser", discovery=True, application=True, requires_browser=True,
                                  isolation="per_candidate_profile",
                                  notes="Playwright-managed Firefox; independent engine family; benchmark-required"),
    "webkit": EngineCapabilities("webkit", "browser", discovery=True, application=True, requires_browser=True,
                                 isolation="per_candidate_profile",
                                 notes="Playwright-managed WebKit; independent engine family; benchmark-required"),
    "playwright_chromium": EngineCapabilities("playwright_chromium", "browser", discovery=True, application=True,
                                              requires_browser=True, isolation="per_candidate_profile",
                                              notes="Playwright-managed Chromium (not Google Chrome); isolated profile"),
    "chrome_headless": EngineCapabilities("chrome_headless", "browser", discovery=True, requires_browser=True,
                                          isolation="shared_context",
                                          notes="Isolated headless Google Chrome baseline (benchmark only)"),
    "official_api": EngineCapabilities("official_api", "api", application=True, requires_auth=True, isolation="per_candidate_profile"),
    "verified_driver": EngineCapabilities("verified_driver", "browser", application=True, requires_browser=True, isolation="per_candidate_profile"),
    "playwright_native": EngineCapabilities("playwright_native", "browser", discovery=True, application=True, requires_browser=True, isolation="per_candidate_profile", notes="Playwright-managed persistent candidate profile"),
    "playwright_cdp": EngineCapabilities("playwright_cdp", "browser_cdp", discovery=True, application=True, requires_browser=True, requires_auth=True, isolation="per_candidate_profile", notes="Attach to an existing authorized candidate Chrome over CDP"),
    "selenium": EngineCapabilities("selenium", "browser", application=True, requires_browser=True, isolation="per_candidate_profile"),
    "agent_browser": EngineCapabilities("agent_browser", "cli", application=True, requires_browser=True, isolation="shared_context", notes="Optional CLI adapter (semantic snapshots)"),
    "browser_skill": EngineCapabilities("browser_skill", "browser", application=True, requires_browser=True, requires_auth=True, isolation="per_candidate_profile", notes="Experimental assisted authenticated connector"),
    "firecrawl": EngineCapabilities("firecrawl", "external", discovery=True, requires_external_credentials=True, notes="Optional hosted career-page mapping; disabled by default"),
    "human_review": EngineCapabilities("human_review", "human", discovery=True, application=True, notes="Manual review / assisted handoff"),
}
