"""ZipRecruiter query rotation: fairness, persistence and saturation maths."""

import json
import tempfile
import unittest
from pathlib import Path

from core.common.query_rotation import (
    QueryRotationCursor,
    rotated_steps,
    rotate_queries,
    yield_summary,
)

QUERIES = [
    "AI Engineer",
    "Machine Learning Engineer",
    "GenAI Developer",
    "RAG Engineer",
    "Agentic AI Engineer",
    "Prompt Engineer",
    "Deep Learning Engineer",
    "Computer Vision Engineer",
]


def _simulate(order_steps, pages, budget):
    """Walk steps like the ZR driver: stop at examined budget, skip exhausted queries.

    ``pages`` maps (query, page) -> list of card dicts, ``[]`` means empty page
    (query marked exhausted for the run).
    """
    examined = unique = skipped = 0
    exhausted = set()
    fetched = 0
    for kw, page in order_steps:
        if examined >= budget:
            break
        if kw in exhausted:
            continue
        cards = pages.get((kw, page), [])
        fetched += 1
        if not cards:
            exhausted.add(kw)
            continue
        for card in cards:
            if examined >= budget:
                break
            examined += 1
            if card["seen"]:
                skipped += 1
            else:
                unique += 1
    return yield_summary(examined=examined, unique_new=unique,
                         eligible=unique, skipped=skipped), fetched


def _scenario_pages(max_pages=2, per_page=20):
    pages = {}
    for qi, kw in enumerate(QUERIES):
        for page in range(1, max_pages + 1):
            # First two queries return only companies already seen (company guard).
            seen_only = qi < 2
            pages[(kw, page)] = [{"seen": seen_only} for _ in range(per_page)]
    return pages


class QueryRotationTest(unittest.TestCase):
    def test_rotation_plan_interleaves_queries_page_by_page(self):
        steps = rotated_steps(QUERIES, max_pages=2, offset=0)
        self.assertEqual(len(steps), len(QUERIES) * 2)
        self.assertEqual([kw for kw, _ in steps[: len(QUERIES)]], QUERIES)
        self.assertTrue(all(p == 1 for _, p in steps[: len(QUERIES)]))
        self.assertTrue(all(p == 2 for _, p in steps[len(QUERIES):]))

    def test_rotated_budget_beats_sequential_when_first_queries_saturated(self):
        pages = _scenario_pages(max_pages=2, per_page=20)
        budget = 100

        sequential = [(kw, page) for kw in QUERIES for page in (1, 2)]
        seq_summary, _ = _simulate(sequential, pages, budget)

        rotated = rotated_steps(QUERIES, max_pages=2, offset=0)
        rot_summary, _ = _simulate(rotated, pages, budget)

        self.assertEqual(seq_summary["examined"], 100)
        self.assertEqual(rot_summary["examined"], 100)
        self.assertEqual(seq_summary["unique_new"], 20)   # only q3 page 1 fits after 80 seen
        self.assertEqual(rot_summary["unique_new"], 60)   # q3..q5 page 1 reachable
        self.assertGreaterEqual(rot_summary["unique_per_100"], seq_summary["unique_per_100"] * 3)
        # Company guard untouched: skipped rows are still counted separately.
        self.assertEqual(seq_summary["skipped_per_100"], 80.0)
        self.assertEqual(rot_summary["skipped_per_100"], 40.0)

    def test_empty_page_marks_query_exhausted_for_the_run(self):
        pages = _scenario_pages(max_pages=3, per_page=5)
        for page in (1, 2, 3):
            pages[(QUERIES[3], page)] = []          # empty for this query
        steps = rotated_steps(QUERIES, max_pages=3, offset=0)
        summary, fetched = _simulate(steps, pages, budget=10_000)
        # q4 page 1 fetched once, then pages 2 and 3 skipped as exhausted.
        expected = len(QUERIES) * 3 - 2
        self.assertEqual(fetched, expected)
        self.assertEqual(summary["examined"], (len(QUERIES) - 1) * 3 * 5)

    def test_partial_page_counts_only_returned_cards(self):
        pages = _scenario_pages(max_pages=1, per_page=20)
        pages[(QUERIES[0], 1)] = pages[(QUERIES[0], 1)][:3]   # partial page
        summary, _ = _simulate(rotated_steps(QUERIES, max_pages=1, offset=0),
                               pages, budget=10_000)
        self.assertEqual(summary["examined"], 7 * 20 + 3)

    def test_cursor_persists_and_rotates_between_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "queue_state.query_cursor.json"
            c1 = QueryRotationCursor(path, platform="ziprecruiter")
            self.assertEqual(c1.claim_next_offset(8), 0)
            self.assertEqual(json.loads(path.read_text())["ziprecruiter"]["offset"], 1)

            c2 = QueryRotationCursor(path, platform="ziprecruiter")
            self.assertEqual(c2.claim_next_offset(8), 1)
            self.assertEqual(rotate_queries(QUERIES, 1)[0], QUERIES[1])

            c2.record_progress(QUERIES[3], 2)
            state = QueryRotationCursor(path, platform="ziprecruiter").state()
            self.assertEqual(state["last_query"], QUERIES[3])
            self.assertEqual(state["last_page"], 2)

    def test_rotation_is_deterministic_and_deduplicates_queries(self):
        self.assertEqual(rotate_queries(["b", "a", "b", " ", "c"], 0), ["b", "a", "c"])
        self.assertEqual(rotate_queries(["b", "a", "c"], 1), ["a", "c", "b"])
        self.assertEqual(rotate_queries([], 3), [])
        self.assertEqual(rotate_queries(["x"], 5), ["x"])

    def test_yield_summary_denominators(self):
        empty = yield_summary(examined=0, unique_new=0, eligible=0, skipped=0)
        self.assertIsNone(empty["unique_per_100"])
        self.assertIsNone(empty["eligible_per_100"])
        s = yield_summary(examined=200, unique_new=50, eligible=40, skipped=100, held=10)
        self.assertEqual(s["unique_per_100"], 25.0)
        self.assertEqual(s["eligible_per_100"], 20.0)
        self.assertEqual(s["skipped_per_100"], 50.0)
        self.assertEqual(s["held_per_100"], 5.0)


if __name__ == "__main__":
    unittest.main()
