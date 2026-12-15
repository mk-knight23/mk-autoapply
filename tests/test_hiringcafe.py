"""HiringCafe MCP markdown parser."""

import unittest

from core.platforms.hiringcafe.client import parse_search_markdown

SAMPLE = """## HiringCafe job results (showing 2 of 8,874 matches)

### [Senior AI Engineer](https://hiringcafe.com/job/senior-ai-engineer-acme-q8bxkic2yucivo7w?utm_source=claude)
**Acme Corp**
- **Location:** Italy or Milan
- **Workplace:** Remote
- **Compensation:** €80,000 – €100,000/yr
- **Employment type:** Full Time
- **Seniority:** Senior Level
- **Posted:** 2026-12-14
- **Job ID:** q8bxkic2yucivo7w

Requirements text here.

---

### [Machine Learning Engineer](https://hiringcafe.com/job/ml-engineer-beta-glazaxhlu64ejzpa)
**Beta Ltd**
- **Location:** United States
- **Workplace:** Hybrid
- **Posted:** 2026-12-13
- **Job ID:** glazaxhlu64ejzpa

More text.
"""


class TestHiringCafeParser(unittest.TestCase):
    def test_parses_two_entries(self):
        rows = parse_search_markdown(SAMPLE)
        self.assertEqual(len(rows), 2)
        a, b = rows
        self.assertEqual(a["title"], "Senior AI Engineer")
        self.assertEqual(a["company"], "Acme Corp")
        self.assertEqual(a["job_id"], "q8bxkic2yucivo7w")
        self.assertEqual(a["posted_at"], "2026-12-14")
        self.assertEqual(a["workplace"], "Remote")
        self.assertEqual(a["seniority"], "Senior Level")
        self.assertEqual(b["company"], "Beta Ltd")
        self.assertEqual(b["employment_type"], "")

    def test_requires_job_id_and_url(self):
        text = "### [No ID](https://hiringcafe.com/job/x)\n**Co**\n- **Posted:** 2026-12-14\n"
        self.assertEqual(parse_search_markdown(text), [])

    def test_empty_input(self):
        self.assertEqual(parse_search_markdown(""), [])


if __name__ == "__main__":
    unittest.main()
