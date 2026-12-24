"""Common browser-engine contract and capability model for MK AutoApply.

Every engine (Playwright-managed Chromium, Lightpanda, Obscura, Moli, ...) exposes the same
operations. Optional operations are **explicitly capability-gated**: calling an unsupported
method raises :class:`CapabilityError` — engines never silently emulate a capability they do
not verify. High-risk capabilities (authenticated sessions, file upload, final submission)
stay ``False`` unless a documented verification exists (see ``core.automation.engines``).
"""

from __future__ import annotations

from abc import ABC
from dataclasses import asdict, dataclass, field
from typing import Any


class CapabilityError(NotImplementedError):
    """Raised when an engine does not support a requested operation."""

    def __init__(self, engine: str, capability: str, detail: str = ""):
        self.engine = engine
        self.capability = capability
        msg = f"engine {engine!r} does not support {capability!r}"
        if detail:
            msg = f"{msg} ({detail})"
        super().__init__(msg)


@dataclass(frozen=True)
class EngineCapability:
    """Capability flags measured/verified for one engine build."""

    engine: str
    version: str = ""
    # core execution
    supports_javascript: bool = False
    supports_cdp: bool = False
    supports_browser_contexts: bool = False
    supports_persistent_profiles: bool = False
    supports_cookies: bool = False
    supports_local_storage: bool = False
    supports_indexeddb: bool = False
    supports_iframes: bool = False
    supports_shadow_dom: bool = False
    supports_network_events: bool = False
    supports_parallel_pages: bool = False
    # extraction
    supports_markdown: bool = False
    supports_screenshots: bool = False
    supports_visual_layout: bool = False
    # application capabilities: default False, never inferred from CDP claims
    supports_file_upload: bool = False
    supports_dynamic_forms: bool = False
    supports_authenticated_sessions: bool = False
    supports_final_submission: bool = False
    supports_mcp: bool = False
    # policy gates
    discovery_allowed: bool = False
    application_allowed: bool = False
    notes: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def supports(self, capability: str) -> bool:
        return bool(getattr(self, capability, False))


@dataclass
class PageSnapshot:
    """Minimal page snapshot shared by all engines."""

    url: str
    title: str
    html: str = ""
    text: str = ""
    markdown: str = ""
    ready_flag: bool | None = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["html"] = out["html"][:200_000]
        out["text"] = out["text"][:200_000]
        return out


class BrowserEngine(ABC):
    """Common engine interface. Unsupported operations raise :class:`CapabilityError`."""

    name: str = "browser_engine"
    capability: EngineCapability = EngineCapability(engine="browser_engine")

    # -- lifecycle -----------------------------------------------------------------
    def initialize(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def check_health(self) -> tuple[bool, str]:  # pragma: no cover - interface
        raise NotImplementedError

    def get_capabilities(self) -> EngineCapability:
        return self.capability

    def launch(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def connect(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def create_session(self) -> Any:
        self._require("supports_browser_contexts", "create_session")
        return None

    def create_context(self, **kwargs: Any) -> Any:
        self._require("supports_browser_contexts", "create_context")
        return None

    def new_page(self) -> Any:
        raise NotImplementedError

    # -- page operations -----------------------------------------------------------
    def navigate(self, page: Any, url: str, timeout: float = 15.0) -> None:  # pragma: no cover
        raise NotImplementedError

    def wait_for_ready(self, page: Any, *, timeout: float = 5.0, marker: str | None = None) -> bool:
        raise NotImplementedError

    def get_title(self, page: Any) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def get_html(self, page: Any) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def get_text(self, page: Any) -> str:  # pragma: no cover - interface
        raise NotImplementedError

    def get_markdown(self, page: Any) -> str:
        self._require("supports_markdown", "get_markdown")
        return ""

    def query_selector(self, page: Any, selector: str) -> Any:
        raise NotImplementedError

    def query_all(self, page: Any, selector: str) -> list[Any]:
        raise NotImplementedError

    def evaluate_javascript(self, page: Any, expression: str) -> Any:
        self._require("supports_javascript", "evaluate_javascript")
        return None

    def capture_snapshot(self, page: Any) -> PageSnapshot:  # pragma: no cover - interface
        raise NotImplementedError

    def capture_screenshot(self, page: Any, path: str, *, full_page: bool = False) -> str:
        self._require("supports_screenshots", "capture_screenshot")
        return path

    # -- application operations (all capability-gated) ------------------------------
    def inspect_form(self, page: Any) -> dict[str, Any]:
        self._require("supports_dynamic_forms", "inspect_form")
        return {}

    def fill_field(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "fill_field")

    def select_option(self, page: Any, selector: str, value: str) -> None:
        self._require("supports_dynamic_forms", "select_option")

    def upload_file(self, page: Any, selector: str, path: str) -> None:
        self._require("supports_file_upload", "upload_file")

    def validate_form(self, page: Any) -> tuple[bool, list[str]]:
        self._require("supports_dynamic_forms", "validate_form")
        return False, []

    def capture_evidence(self, page: Any, path: str) -> dict[str, Any]:
        self._require("supports_final_submission", "capture_evidence")
        return {}

    # -- teardown ------------------------------------------------------------------
    def close_page(self, page: Any) -> None:
        raise NotImplementedError

    def close_context(self, context: Any) -> None:
        raise NotImplementedError

    def close_session(self, session: Any) -> None:
        raise NotImplementedError

    def shutdown(self) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError

    def get_resource_usage(self) -> dict[str, Any]:
        """Per-engine process-tree memory/CPU (MB, CPU seconds). Never raises."""
        return {}

    # -- helpers -------------------------------------------------------------------
    def _require(self, capability: str, operation: str) -> None:
        if not self.capability.supports(capability):
            raise CapabilityError(self.name, operation, f"capability {capability} is false")


# JS used by benchmarks/probes to extract job cards from whatever DOM an engine rendered.
JOB_CARDS_JS = """(() => {
  const cards = Array.from(document.querySelectorAll('.job-card'));
  return {
    title: document.title,
    hydrated: window.__HYDRATED__ === true || undefined,
    fetch_done: window.__FETCH_DONE__ === true || undefined,
    page: window.__PAGE__ || undefined,
    closed: window.__CLOSED__ === true || undefined,
    href: window.location.href,
    cards: cards.map(c => ({
      job_id: c.getAttribute('data-job-id') || '',
      title: (c.querySelector('.job-title') || {}).textContent || '',
      location: (c.querySelector('.location') || {}).textContent || '',
      url: (c.querySelector('a') || {}).getAttribute ? c.querySelector('a').getAttribute('href') : '',
    })),
    vacancy_status: (document.querySelector('.vacancy') || {}).getAttribute
      ? document.querySelector('.vacancy').getAttribute('data-status') : undefined,
    closed_notice: (document.querySelector('.closed-notice') || {}).textContent || undefined,
    apply_href: (document.querySelector('.apply-link') || {}).href || undefined,
    description: (document.querySelector('.description') || {}).textContent || undefined,
  };
})()"""


# Generic public-listing extractor: anchor-based job links (for real career pages/boards whose
# DOM uses different class names than the fixture cards). Used only when JOB_CARDS_JS finds 0.
GENERIC_LISTING_JS = """(() => {
  const out = [];
  const seen = new Set();
  const anchors = Array.from(document.querySelectorAll('a[href]'));
  for (const a of anchors) {
    const href = a.href || '';
    if (!href || seen.has(href)) continue;
    if (!/(\\/jobs?\\/|\\/job\\/|\\/careers?\\/|\\/positions?\\/|\\/apply\\b|gh_jid=|jobId=|jobs\\/[a-z0-9-]+)/i.test(href)) continue;
    const text = (a.innerText || a.textContent || '').replace(/\\s+/g, ' ').trim();
    if (text.length < 6 || text.length > 140) continue;
    if (/^(apply|apply now|learn more|view job|see job|read more)$/i.test(text)) continue;
    seen.add(href);
    out.push({ title: text, url: href, location: '', job_id: '' });
    if (out.length >= 200) break;
  }
  return {
    title: document.title,
    hydrated: window.__HYDRATED__ === true || undefined,
    href: window.location.href,
    cards: out,
    vacancy_status: (document.querySelector('.vacancy') || {}).getAttribute
      ? document.querySelector('.vacancy').getAttribute('data-status') : undefined,
    closed_notice: (document.querySelector('.closed-notice') || {}).textContent || undefined,
  };
})()"""
