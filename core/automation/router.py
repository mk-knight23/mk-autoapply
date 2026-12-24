"""Unified automation router: picks the cheapest reliable engine per task and records why."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.automation.capabilities import (
    ENGINE_CATALOG,
    TASK_DISCOVER,
    TASK_PREPARE,
    TASK_SUBMIT,
)
from core.automation.policies import may_fallback
from core.automation.registry import EngineRegistry

DISCOVERY_PRIORITY: tuple[str, ...] = (
    "official_ats",
    "httpx",
    "scrapling",
    "crawl4ai",
    "lightpanda",
    "obscura",
    "moli",
    "playwright_native",
    "playwright_cdp",
    "firecrawl",
    "human_review",
)

APPLICATION_PRIORITY: tuple[str, ...] = (
    "official_api",
    "verified_driver",
    "playwright_native",
    "playwright_cdp",
    "selenium",
    "agent_browser",
    "browser_skill",
    "human_review",
)


@dataclass
class RouteDecision:
    task_kind: str
    engine: str
    reason: str
    priority_index: int = 0
    fallbacks_tried: list[str] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    irreversible: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AutomationRouter:
    """Deterministic engine selection with persisted reasons and safe fallback."""

    def __init__(
        self,
        engines: EngineRegistry | None = None,
        *,
        decision_log: str | Path | None = None,
        discovery_priority: tuple[str, ...] = DISCOVERY_PRIORITY,
        application_priority: tuple[str, ...] = APPLICATION_PRIORITY,
    ):
        self.engines = engines or EngineRegistry()
        self.decision_log = Path(decision_log) if decision_log else None
        self.discovery_priority = tuple(discovery_priority)
        self.application_priority = tuple(application_priority)

    def _priority(self, task_kind: str) -> tuple[str, ...]:
        if task_kind == TASK_DISCOVER:
            return self.discovery_priority
        if task_kind in (TASK_PREPARE, TASK_SUBMIT, "apply"):
            return self.application_priority
        return self.discovery_priority

    def _allowed(self, engine: str, task_kind: str, context: dict[str, Any]) -> tuple[bool, str]:
        caps = ENGINE_CATALOG.get(engine)
        if caps is None:
            return False, "unknown_engine"
        if task_kind == TASK_DISCOVER and not caps.discovery:
            return False, "engine_not_discovery_capable"
        if task_kind in (TASK_PREPARE, TASK_SUBMIT, "apply") and not caps.application:
            return False, "engine_not_application_capable"
        if caps.requires_browser and not context.get("browser_allowed", True):
            return False, "browser_not_allowed"
        if caps.requires_external_credentials and not context.get("external_allowed", False):
            return False, "external_provider_not_allowed"
        if context.get("memory_pressure") in {"orange", "red"} and caps.requires_browser:
            return False, f"memory_pressure:{context.get('memory_pressure')}"
        if engine == "official_api" and not context.get("platform_api_available", False):
            return False, "platform_api_unavailable"
        if engine == "verified_driver" and not context.get("platform_driver_available", False):
            return False, "platform_driver_unavailable"
        if engine in {"playwright_cdp", "browser_skill"} and context.get("candidate_id") is None and context.get("require_candidate_owner", True):
            return False, "candidate_ownership_required"
        if engine == "firecrawl" and not context.get("external_allowed", False):
            return False, "external_provider_not_allowed"
        ok, reason = self.engines.status(engine).available, self.engines.status(engine).reason
        if not ok:
            return False, reason
        return True, "available"

    def route(self, task_kind: str, context: dict[str, Any] | None = None) -> RouteDecision:
        ctx = dict(context or {})
        irreversible = bool(ctx.get("irreversible") or ctx.get("after_submit_intent"))
        if task_kind == TASK_SUBMIT and not ctx.get("live_submission_allowed", False):
            decision = RouteDecision(
                task_kind=task_kind,
                engine="human_review",
                reason="live_submission_not_authorized",
                priority_index=self._priority(task_kind).index("human_review") if "human_review" in self._priority(task_kind) else 0,
                context=ctx,
                irreversible=True,
            )
            self._log(decision)
            return decision
        tried: list[str] = []
        for idx, engine in enumerate(self._priority(task_kind)):
            ok, reason = self._allowed(engine, task_kind, ctx)
            tried.append(f"{engine}:{'ok' if ok else reason}")
            if ok:
                decision = RouteDecision(
                    task_kind=task_kind,
                    engine=engine,
                    reason="; ".join(tried),
                    priority_index=idx,
                    fallbacks_tried=tried[:-1],
                    context=ctx,
                    irreversible=irreversible,
                )
                self._log(decision)
                return decision
        decision = RouteDecision(task_kind=task_kind, engine="human_review", reason="no_available_engine: " + "; ".join(tried),
                                 fallbacks_tried=tried, context=ctx, irreversible=irreversible)
        self._log(decision)
        return decision

    def fallback(self, decision: RouteDecision, error_category: str) -> tuple[RouteDecision | None, str]:
        """Next engine after a *safe* failure; refuses restriction-evasion and post-intent switches."""
        allowed, why = may_fallback(error_category, irreversible=decision.irreversible)
        if not allowed:
            return None, why
        priority = self._priority(decision.task_kind)
        try:
            start = priority.index(decision.engine) + 1
        except ValueError:
            start = 0
        tried = list(decision.fallbacks_tried) + [decision.engine]
        for engine in priority[start:]:
            ok, reason = self._allowed(engine, decision.task_kind, decision.context)
            tried.append(f"{engine}:{'ok' if ok else reason}")
            if ok:
                new = RouteDecision(
                    task_kind=decision.task_kind,
                    engine=engine,
                    reason=f"fallback_after:{error_category}; " + "; ".join(tried),
                    priority_index=priority.index(engine),
                    fallbacks_tried=tried[:-1],
                    context=decision.context,
                    irreversible=decision.irreversible,
                )
                self._log(new)
                return new, "fell_back"
        return None, "no_further_engine"

    def _log(self, decision: RouteDecision) -> None:
        if not self.decision_log:
            return
        try:
            self.decision_log.parent.mkdir(parents=True, exist_ok=True)
            safe = decision.to_dict()
            # never persist personal data from context — keep only decision keys
            safe["context"] = {k: v for k, v in decision.context.items() if k in {
                "candidate_id", "platform", "task", "memory_pressure", "browser_allowed",
                "external_allowed", "platform_driver_available", "platform_api_available",
                "live_submission_allowed", "irreversible",
            }}
            with self.decision_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(safe, ensure_ascii=False, sort_keys=True) + "\n")
        except OSError:
            pass
