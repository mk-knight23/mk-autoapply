"""Profile adapter base types."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProfileStatus:
    """Result of verifying or populating a platform profile."""

    platform: str
    status: str  # ready | incomplete | needs_login | blocked | unsupported | error | not_applicable
    url: str = ""
    missing: list[str] = field(default_factory=list)
    filled: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    saved: bool = False
    fingerprint: str = ""
    checked_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S"))

    def ready(self) -> bool:
        return self.status in ("ready", "not_applicable")

    def to_dict(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "status": self.status,
            "url": self.url,
            "missing": self.missing,
            "filled": self.filled,
            "notes": self.notes,
            "saved": self.saved,
            "fingerprint": self.fingerprint,
            "checked_at": self.checked_at,
        }

    def summary(self) -> str:
        bits = [f"{self.platform}: {self.status}"]
        if self.url:
            bits.append(self.url)
        if self.missing:
            bits.append("missing=" + ",".join(self.missing[:8]))
        if self.filled:
            bits.append("filled=" + ",".join(self.filled[:8]))
        if self.notes:
            bits.append("notes=" + "; ".join(self.notes[:3]))
        return " | ".join(bits)


def is_login_wall(page: Any) -> bool:
    """True when the current page is a sign-in screen rather than the profile."""
    try:
        url = (page.url or "").lower()
    except Exception:
        url = ""
    if any(k in url for k in ("/login", "/signin", "/sign-in", "/auth", "secure.indeed.com")):
        return True
    try:
        if page.locator('input[type="password"]:visible').count() > 0:
            return True
    except Exception:
        pass
    return False


class ProfileAdapter:
    """Interface every platform profile adapter implements."""

    platform: str = ""
    url: str = ""

    def verify(self, page: Any, payload: dict[str, Any]) -> ProfileStatus:  # pragma: no cover - interface
        raise NotImplementedError

    def populate(self, page: Any, payload: dict[str, Any], answers: dict[str, str] | None = None, send: bool = False) -> ProfileStatus:
        raise NotImplementedError
