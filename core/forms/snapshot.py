"""Semantic application-form snapshots (Agent Browser style, built on existing Playwright).

A snapshot is a compact, privacy-aware description of the interactive controls on a page
(role, accessible name, label, type, required, has-value boolean, options, validation state,
visibility, owning frame). It **never stores personal values** — only whether a value exists
and its length — so snapshots can be logged/reviewed safely.

References (``@e1`` …) are only valid for the snapshot generation that produced them: any
navigation, reload, DOM mutation, modal or frame change bumps the generation and invalidates
older snapshots (``SnapshotTracker``). No extra browser is launched: the JS below runs inside
the Playwright page that already owns the form.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any

SNAPSHOT_JS = r"""
(() => {
  const visible = (el) => {
    const r = el.getBoundingClientRect();
    const st = window.getComputedStyle(el);
    return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  };
  const textOf = (el) => (el.innerText || el.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 200);
  const labelFor = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (l) return textOf(l);
    }
    const wrap = el.closest('label');
    if (wrap) return textOf(wrap);
    const aria = el.getAttribute('aria-label');
    if (aria) return aria.trim();
    const labelledby = el.getAttribute('aria-labelledby');
    if (labelledby) {
      const node = document.getElementById(labelledby.split(/\s+/)[0]);
      if (node) return textOf(node);
    }
    // Container label fallback (react-select / custom widget wrappers): walk up a few levels
    // and take the nearest label/legend that is not a control wrapper itself.
    let p = el.parentElement;
    let depth = 0;
    while (p && depth < 4 && p !== document.body) {
      if (p.querySelectorAll('input, select, textarea, button').length > 4) break;
      const cand = Array.from(p.querySelectorAll('label, legend')).find(
        (l) => !l.contains(el) && !l.querySelector('input, select, textarea, [role="combobox"]')
          && (l.tagName.toLowerCase() === 'legend' || !l.getAttribute('for') || (el.id && l.getAttribute('for') === el.id))
      );
      if (cand) {
        const t = textOf(cand);
        if (t) return t.slice(0, 160);
      }
      p = p.parentElement;
      depth++;
    }
    return '';
  };
  const roleOf = (el) => {
    const explicit = el.getAttribute('role');
    if (explicit) return explicit;
    const tag = el.tagName.toLowerCase();
    if (tag === 'select') return 'combobox';
    if (tag === 'textarea') return 'textbox';
    if (tag === 'button') return 'button';
    if (tag === 'a') return 'link';
    if (tag === 'input') {
      const t = (el.getAttribute('type') || 'text').toLowerCase();
      if (t === 'checkbox') return 'checkbox';
      if (t === 'radio') return 'radio';
      if (t === 'file') return 'file';
      if (t === 'submit' || t === 'button') return 'button';
      return 'textbox';
    }
    return '';
  };
  const TYPE_ATTRS = ['type', 'autocomplete', 'name', 'id', 'placeholder', 'inputmode'];
  const nodes = document.querySelectorAll(
    'input:not([type="hidden"]), select, textarea, button, [role="combobox"], [role="textbox"], [role="checkbox"], [role="radio"], [role="button"], [role="listbox"], [contenteditable="true"]'
  );
  const out = [];
  for (const el of nodes) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'select' ? 'select' : tag === 'textarea' ? 'textarea' : '')).toLowerCase();
    const value = ('value' in el && typeof el.value === 'string') ? el.value : '';
    let options = [];
    if (tag === 'select') {
      options = Array.from(el.options || []).map(o => (o.textContent || '').trim()).filter(Boolean).slice(0, 60);
    } else {
      const own = document.getElementById(el.getAttribute('aria-owns') || el.getAttribute('aria-controls') || '');
      if (own) options = Array.from(own.querySelectorAll('[role="option"]')).map(o => textOf(o)).filter(Boolean).slice(0, 60);
    }
    out.push({
      tag,
      id: el.id || '',
      role: roleOf(el) || tag,
      label: labelFor(el),
      name_attr: el.getAttribute('name') || '',
      placeholder: el.getAttribute('placeholder') || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      type,
      required: !!(el.required || el.getAttribute('aria-required') === 'true'),
      has_value: (
        el.type === 'radio' ? !!el.checked :
        el.type === 'checkbox' ? !!el.checked :
        el.isContentEditable ? (el.innerText || '').trim().length > 0 :
        (value.length > 0 || el.getAttribute('aria-expanded') === 'true' ||
         !!(el.closest('.select__control')?.querySelector('.select__single-value, .select__multi-value__label')?.innerText || '').trim())
      ),
      value_length: value.length,
      options,
      validation_message: (el.validationMessage || '').slice(0, 200),
      aria_invalid: el.getAttribute('aria-invalid') === 'true',
      visible: visible(el),
      enabled: !el.disabled && el.getAttribute('aria-disabled') !== 'true',
      frame: window === window.top ? 'main' : 'child',
    });
  }
  return out;
})()
"""


@dataclass
class ElementSnapshot:
    ref: str
    role: str = ""
    name: str = ""
    label: str = ""
    field_type: str = ""
    tag: str = ""
    required: bool = False
    has_value: bool = False
    value_length: int = 0
    options: list[str] = field(default_factory=list)
    validation_message: str = ""
    aria_invalid: bool = False
    visible: bool = True
    enabled: bool = True
    frame: str = "main"
    html_id: str = ""
    name_attr: str = ""
    placeholder: str = ""
    autocomplete: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FormSnapshot:
    url: str
    generation: int
    token: str
    created_at: float
    elements: list[ElementSnapshot] = field(default_factory=list)
    valid: bool = True
    invalidation_reason: str = ""

    def resolve(self, ref: str) -> ElementSnapshot | None:
        if not self.valid:
            return None
        for el in self.elements:
            if el.ref == ref:
                return el
        return None

    def invalidate(self, reason: str) -> None:
        self.valid = False
        self.invalidation_reason = reason

    def to_dict(self) -> dict[str, Any]:
        return {
            "url": self.url,
            "generation": self.generation,
            "token": self.token,
            "created_at": self.created_at,
            "valid": self.valid,
            "invalidation_reason": self.invalidation_reason,
            "elements": [e.to_dict() for e in self.elements],
        }


class SnapshotTracker:
    """Tracks page state generations; invalidates snapshots on any structural change."""

    def __init__(self):
        self.generation = 0
        self._current: FormSnapshot | None = None
        self.invalidations: list[dict[str, Any]] = []

    def invalidate(self, reason: str) -> None:
        self.generation += 1
        if self._current is not None and self._current.valid:
            self._current.invalidate(reason)
        self.invalidations.append({"at": time.time(), "reason": reason, "generation": self.generation})
        del self.invalidations[:-100]

    def on_navigation(self) -> None:
        self.invalidate("navigation")

    def on_reload(self) -> None:
        self.invalidate("reload")

    def on_dom_mutation(self) -> None:
        self.invalidate("dom_mutation")

    def on_modal(self) -> None:
        self.invalidate("modal")

    def on_frame_change(self) -> None:
        self.invalidate("frame_change")

    def on_conditional_field(self) -> None:
        self.invalidate("conditional_field_change")

    def adopt(self, snapshot: FormSnapshot) -> None:
        self._current = snapshot

    def is_current(self, snapshot: FormSnapshot) -> bool:
        return bool(snapshot.valid and snapshot.generation == self.generation and snapshot is self._current)


def _token_for(url: str, generation: int, elements: list[ElementSnapshot]) -> str:
    basis = "|".join([url, str(generation), ",".join(f"{e.ref}:{e.role}:{e.label or e.name_attr}" for e in elements)])
    return hashlib.sha1(f"{basis}|{time.time_ns()}".encode("utf-8"), usedforsecurity=False).hexdigest()[:16]


def build_snapshot(
    raw_elements: list[dict[str, Any]],
    *,
    url: str,
    tracker: SnapshotTracker | None = None,
    prefix: str = "e",
) -> FormSnapshot:
    """Normalize raw DOM control dicts into a ref-addressed snapshot."""
    tracker = tracker or SnapshotTracker()
    elements: list[ElementSnapshot] = []
    for idx, raw in enumerate(raw_elements or [], start=1):
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or "").strip()
        name = str(raw.get("aria_name") or label or raw.get("placeholder") or raw.get("name_attr") or raw.get("id") or "").strip()
        elements.append(
            ElementSnapshot(
                ref=f"@{prefix}{idx}",
                role=str(raw.get("role") or "").strip().lower(),
                name=name[:200],
                label=label[:200],
                field_type=str(raw.get("type") or raw.get("role") or raw.get("tag") or "").strip().lower(),
                tag=str(raw.get("tag") or "").strip().lower(),
                required=bool(raw.get("required")),
                has_value=bool(raw.get("has_value")),
                value_length=int(raw.get("value_length") or 0),
                options=[str(o)[:100] for o in (raw.get("options") or [])][:60],
                validation_message=str(raw.get("validation_message") or "")[:200],
                aria_invalid=bool(raw.get("aria_invalid")),
                visible=bool(raw.get("visible", True)),
                enabled=bool(raw.get("enabled", True)),
                frame=str(raw.get("frame") or "main"),
                html_id=str(raw.get("id") or ""),
                name_attr=str(raw.get("name_attr") or ""),
                placeholder=str(raw.get("placeholder") or ""),
                autocomplete=str(raw.get("autocomplete") or ""),
            )
        )
    snap = FormSnapshot(
        url=str(url or ""),
        generation=tracker.generation,
        token=_token_for(str(url or ""), tracker.generation, elements),
        created_at=time.time(),
        elements=elements,
    )
    tracker.adopt(snap)
    return snap


def snapshot_page(page: Any, *, tracker: SnapshotTracker | None = None) -> FormSnapshot:
    """Build a snapshot from a live Playwright page (uses the page's existing browser)."""
    raw = page.evaluate(SNAPSHOT_JS)
    url = ""
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    return build_snapshot(raw if isinstance(raw, list) else [], url=url, tracker=tracker)


def refresh_needed(previous: FormSnapshot, tracker: SnapshotTracker) -> bool:
    """Callers must refresh the snapshot before using any ref once this returns True."""
    return (not previous.valid) or previous.generation != tracker.generation
