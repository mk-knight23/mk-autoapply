"""ZipRecruiter modal combobox repair tests (offline, no network).

Covers the highest-volume historical skip cause: ARIA combobox screening fields in
the ZipRecruiter apply modal were dumped as ``tag=BUTTON`` and marked unanswerable,
producing 2,179 ``unanswered_required_question: custom_modal_fields`` skips.

The interaction test uses a local ``data:``/``set_content`` page with a Radix-like
button[role=combobox] + listbox, gated behind ``MK_BROWSER_TESTS=1`` like the other
browser tests, so the suite stays fast by default.
"""

from __future__ import annotations

import os
import unittest

from core.platforms.ziprecruiter.driver import (
    _zr_apply_modal_repairs,
    _zr_is_combobox_field,
    _zr_pick_combobox_option,
    zr_modal_repair_plan,
    zr_modal_unanswered_reason,
)

PROFILE = {"city": "Pune", "state": "Maharashtra", "country": "India", "race": "Asian"}


class ComboboxDetectionTest(unittest.TestCase):
    def test_role_combobox_button_is_combobox(self) -> None:
        self.assertTrue(_zr_is_combobox_field({"tag": "BUTTON", "type": "combobox"}))
        self.assertTrue(_zr_is_combobox_field({"tag": "BUTTON", "type": "button", "haspopup": "listbox"}))
        self.assertTrue(_zr_is_combobox_field({"tag": "DIV", "type": "", "role": "combobox"}))
        self.assertFalse(_zr_is_combobox_field({"tag": "BUTTON", "type": "button"}))
        self.assertFalse(_zr_is_combobox_field({"tag": "INPUT", "type": "text"}))


class ComboboxRepairPlanTest(unittest.TestCase):
    def test_resolvable_combobox_becomes_a_repair_not_an_unresolved_skip(self) -> None:
        fields = [
            {
                "idx": 0,
                "tag": "BUTTON",
                "type": "combobox",
                "role": "combobox",
                "haspopup": "listbox",
                "name": "",
                "id": "",
                "label": "Are you open to relocation?",
                "required": True,
                "value": "Select",
            }
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(unresolved, [])
        self.assertEqual(len(repairs), 1)
        idx, label, ans = repairs[0]
        self.assertEqual((idx, label), (0, "Are you open to relocation?"))
        self.assertTrue(str(ans).strip())

    def test_combobox_without_answer_is_still_named(self) -> None:
        fields = [
            {
                "idx": 0,
                "tag": "BUTTON",
                "type": "combobox",
                "label": "Which shift works best for you?",
                "required": True,
                "value": "Select",
            }
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, ["Which shift works best for you?"])
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved),
            "unanswered_required_question: Which shift works best for you?",
        )

    def test_aria_label_only_combobox_uses_aria_label(self) -> None:
        fields = [
            {
                "idx": 0,
                "tag": "BUTTON",
                "type": "combobox",
                "label": "",
                "aria_label": "Are you open to relocation?",
                "required": True,
                "value": "Select",
            }
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(unresolved, [])
        self.assertEqual([(i, lbl) for i, lbl, _a in repairs], [(0, "Are you open to relocation?")])

    def test_unlabelled_field_reason_names_the_field(self) -> None:
        fields = [
            {"idx": 0, "tag": "INPUT", "type": "text", "name": "custom_q_1", "id": "", "label": "",
             "required": True, "value": ""}
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, [])
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved, fields),
            "unanswered_required_question: field custom_q_1",
        )
        # Legacy no-args call stays backwards compatible.
        self.assertEqual(
            zr_modal_unanswered_reason(unresolved),
            "unanswered_required_question: custom_modal_fields",
        )

    def test_plain_button_is_not_repaired(self) -> None:
        fields = [
            {"idx": 0, "tag": "BUTTON", "type": "button", "label": "Are you open to relocation?",
             "required": True, "value": "Select"}
        ]
        repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
        self.assertEqual(repairs, [])
        self.assertEqual(unresolved, ["Are you open to relocation?"])


class _FakeOptions:
    def __init__(self, texts: list[str]) -> None:
        self._texts = texts
        self.clicked: list[int] = []

    def count(self) -> int:
        return len(self._texts)

    def nth(self, i: int) -> "_FakeOption":
        return _FakeOption(self, i)


class _FakeOption:
    def __init__(self, parent: _FakeOptions, idx: int) -> None:
        self.parent = parent
        self.idx = idx

    def inner_text(self, timeout: int | None = None) -> str:
        return self.parent._texts[self.idx]

    def scroll_into_view_if_needed(self, timeout: int | None = None) -> None:
        return None

    def click(self, timeout: int | None = None) -> None:
        self.parent.clicked.append(self.idx)


class _FakeKeyboard:
    def __init__(self) -> None:
        self.presses: list[str] = []
        self.typed: list[str] = []

    def press(self, key: str) -> None:
        self.presses.append(key)

    def type(self, text: str, delay: int = 0) -> None:
        self.typed.append(text)


class _FakeTrigger:
    def __init__(self) -> None:
        self.expanded = False
        self.focused = False

    def scroll_into_view_if_needed(self, timeout: int | None = None) -> None:
        return None

    def click(self, timeout: int | None = None, force: bool = False) -> None:
        self.expanded = True

    def get_attribute(self, name: str, timeout: int | None = None) -> str:
        if name == "aria-expanded":
            return "true" if self.expanded else "false"
        return ""

    def focus(self) -> None:
        self.focused = True


class _FakePage:
    def __init__(self, option_texts: list[str]) -> None:
        self._options = _FakeOptions(option_texts)
        self.keyboard = _FakeKeyboard()
        self.waits: list[int] = []

    def wait_for_timeout(self, ms: int) -> None:
        self.waits.append(ms)

    def locator(self, selector: str) -> _FakeOptions:
        return self._options


class ComboboxPickTest(unittest.TestCase):
    def test_picks_matching_option(self) -> None:
        page = _FakePage(["No", "Yes"])
        trigger = _FakeTrigger()
        ok = _zr_pick_combobox_option(trigger, page, "Yes")
        self.assertTrue(ok)
        self.assertEqual(page._options.clicked, [1])

    def test_returns_false_when_no_option_matches(self) -> None:
        page = _FakePage(["No", "Maybe"])
        ok = _zr_pick_combobox_option(_FakeTrigger(), page, "Yes")
        self.assertFalse(ok)
        self.assertEqual(page._options.clicked, [])
        self.assertIn("Escape", page.keyboard.presses)

    def test_no_page_returns_false(self) -> None:
        self.assertFalse(_zr_pick_combobox_option(_FakeTrigger(), None, "Yes"))


@unittest.skipUnless(os.environ.get("MK_BROWSER_TESTS") == "1", "set MK_BROWSER_TESTS=1 to run browser tests")
class ComboboxPlaywrightFixtureTest(unittest.TestCase):
    """Real DOM: a Radix-style combobox trigger + listbox in a local page."""

    HTML = """
    <div id="modal">
      <div class="q"><span id="lbl1">Are you open to relocation?</span>
        <button role="combobox" aria-labelledby="lbl1" aria-haspopup="listbox" aria-expanded="false"
          data-zr-repair="0" id="c1">Select</button></div>
      <div class="q"><span id="lbl2">Ethnicity</span>
        <button role="combobox" aria-labelledby="lbl2" aria-haspopup="listbox" aria-expanded="false"
          data-zr-repair="1" id="c2">Select</button></div>
      <div id="menu" role="listbox" style="display:none"></div>
    </div>
    <script>
      const opts = {c1: ["No", "Yes"], c2: ["Asian", "White", "Prefer not to answer"]};
      for (const id of ["c1", "c2"]) {
        const btn = document.getElementById(id);
        btn.addEventListener('click', () => {
          const menu = document.getElementById('menu');
          menu.innerHTML = '';
          for (const t of opts[id]) {
            const d = document.createElement('div');
            d.setAttribute('role', 'option');
            d.textContent = t;
            d.onclick = () => { btn.textContent = t; menu.style.display = 'none'; };
            menu.appendChild(d);
          }
          menu.style.display = 'block';
          btn.setAttribute('aria-expanded', 'true');
        });
      }
    </script>
    """

    def test_apply_modal_repairs_selects_combobox_options(self) -> None:
        from pathlib import Path

        from playwright.sync_api import sync_playwright

        # The installed Playwright package can look for a browser revision that is not
        # in the cache; fall back to any cached Chromium build or the system Chrome.
        cache = Path.home() / "Library" / "Caches" / "ms-playwright"
        exe = None
        for pat in ("chromium-*/chrome-mac-*/Chromium.app/Contents/MacOS/Chromium",
                    "chromium_headless_shell-*/chrome-headless-shell-mac-*/chrome-headless-shell",
                    "chromium-*/chrome-mac-*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"):
            hits = sorted(cache.glob(pat))
            if hits:
                exe = str(hits[-1])
                break

        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception:
                browser = p.chromium.launch(executable_path=exe, headless=True)
            page = browser.new_page()
            page.set_content(self.HTML)
            modal = page.locator("#modal")
            fields = [
                {"idx": 0, "tag": "BUTTON", "type": "combobox", "role": "combobox", "haspopup": "listbox",
                 "label": "Are you open to relocation?", "required": True, "value": "Select"},
                {"idx": 1, "tag": "BUTTON", "type": "combobox", "role": "combobox", "haspopup": "listbox",
                 "label": "Ethnicity", "required": True, "value": "Select"},
            ]
            repairs, unresolved = zr_modal_repair_plan(fields, {}, PROFILE)
            self.assertEqual(unresolved, [])
            applied = _zr_apply_modal_repairs(modal, fields, repairs)
            self.assertEqual(applied, 2)
            self.assertEqual(page.locator("#c1").inner_text().strip().lower(), "yes")
            self.assertEqual(page.locator("#c2").inner_text().strip().lower(), "asian")
            browser.close()


if __name__ == "__main__":
    unittest.main()
