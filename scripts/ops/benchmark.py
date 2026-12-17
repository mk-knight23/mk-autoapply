"""Reproducible synthetic local benchmarks for normalization, dedupe, eligibility, answer lookup, and queues.

Never touches live accounts, Chrome CDP, or real application ledgers.
Usage:
    .venv/bin/python scripts/ops/benchmark.py
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common import answers, company_guard, eligibility, form_filler
from core.common.queue_state import QueueState


def _bench_ms(fn: Any, iterations: int = 1) -> float:
    t0 = time.perf_counter()
    for _ in range(iterations):
        fn()
    return round((time.perf_counter() - t0) * 1000.0, 2)


def run_benchmarks(sizes: tuple[int, ...] = (100, 1000, 10000)) -> dict[str, Any]:
    """Run synthetic benchmarks and return structured timings in milliseconds."""
    results: dict[str, Any] = {"sizes": list(sizes), "startup_import_ms": 0.0, "dedupe": {}, "subsystems": {}}

    # 1. Answer lookup benchmark (500-rule synthetic bank)
    bank = {f"Custom screening question {i} about distributed systems": "Yes" for i in range(500)}
    profile = {"firstName": "Ada", "lastName": "Lovelace", "email": "ada@example.com", "yearsOfExperience": "4"}
    results["subsystems"]["answer_lookup_500rules_500queries_ms"] = _bench_ms(
        lambda: [answers.lookup(f"Custom screening question {i % 500} about distributed systems", bank) for i in range(500)]
    )
    results["subsystems"]["resolve_field_answer_500queries_ms"] = _bench_ms(
        lambda: [form_filler.resolve_field_answer("Are you authorized to work in the United States?", bank, profile) for _ in range(500)]
    )

    # 2. Eligibility text scanning
    sample_jd = (
        "We are seeking a Senior AI Engineer to build LLM systems in Python and TypeScript. "
        "Candidates must be legally authorized to work without visa sponsorship."
    ) * 5
    results["subsystems"]["eligibility_scan_500posts_ms"] = _bench_ms(
        lambda: [eligibility.scan_text(sample_jd) for _ in range(500)]
    )

    # 3. Job normalization + queue persistence + deduplication at 100, 1,000, 10,000 rows
    for n in sizes:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = tmp_dir / "applications.csv"
            q_state_path = tmp_dir / "queue_state.json"

            rows = ["timestamp,platform,job_id,title,company,url,status,reason,application_id"]
            for i in range(n):
                rows.append(
                    f"2026-12-15T10:00:00,ats,{i},AI Engineer {i % 50},Company{i} Inc,"
                    f"https://boards.greenhouse.io/company{i}/jobs/{10000 + i},submitted,,app-{i}"
                )
            csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

            company_guard.clear_company_cache()
            cold_ms = _bench_ms(
                lambda: company_guard.is_requisition_applied(
                    f"Company{n // 2} Inc",
                    csv_path,
                    title=f"AI Engineer {(n // 2) % 50}",
                    url=f"https://boards.greenhouse.io/company{n // 2}/jobs/{10000 + n // 2}",
                    job_id=str(n // 2),
                    platform="ats",
                )
            )
            warm_200_ms = _bench_ms(
                lambda: [
                    company_guard.is_requisition_applied(
                        f"MissingCo{i}",
                        csv_path,
                        title=f"Staff AI {i}",
                        url=f"https://jobs.lever.co/missing{i}/00000000-0000-0000-0000-{i:012d}",
                        job_id=f"m-{i}",
                        platform="ats",
                    )
                    for i in range(200)
                ]
            )
            norm_ms = _bench_ms(
                lambda: [
                    (
                        company_guard.normalize_company(f"Acme {i}, Inc."),
                        company_guard.normalize_title(f"Senior AI Engineer {i} (Remote)"),
                        company_guard.canonical_url(f"https://www.boards.greenhouse.io/acme/jobs/{i}?utm_source=x"),
                    )
                    for i in range(n)
                ]
            )
            qs = QueueState(str(q_state_path))
            write_count = min(n, 200)

            def _bench_queue() -> None:
                for i in range(write_count):
                    qs.mark_completed("ats", f"job-{i}")

            queue_ms = _bench_ms(_bench_queue)

            results["dedupe"][str(n)] = {
                "cold_load_plus_1_lookup_ms": cold_ms,
                "warm_200_miss_lookups_ms": warm_200_ms,
                "normalize_n_items_ms": norm_ms,
                f"queue_state_{write_count}_writes_ms": queue_ms,
            }

    return results


if __name__ == "__main__":
    print(json.dumps(run_benchmarks(), indent=2))
