"""Unified automation engine registry, capabilities and router."""

from core.automation.capabilities import ENGINE_CATALOG, EngineCapabilities
from core.automation.registry import EngineRegistry
from core.automation.router import AutomationRouter, RouteDecision

__all__ = [
    "AutomationRouter",
    "ENGINE_CATALOG",
    "EngineCapabilities",
    "EngineRegistry",
    "RouteDecision",
]
