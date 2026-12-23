"""Candidate-scoped dispatch of SimplyHired country batches."""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from core.candidates.context import CandidateContext


def _confirmed_total(path: Path) -> int:
    if not path.is_file():
        return 0
    with path.open(encoding="utf-8", newline="") as handle:
        return sum(
            1
            for row in csv.DictReader(handle)
            if (row.get("platform") or "").strip().lower() == "simplyhired"
            and (row.get("status") or "").strip().lower() == "submitted"
        )


def run_country_batches(
    ctx: CandidateContext,
    countries: list[str],
    *,
    target: int,
    send: bool,
    data_dir: Path | str | None,
    root: Path,
    config: str = "config.yaml",
    execute: Callable[..., Any] = subprocess.run,
) -> tuple[int, int]:
    """Run country queues sequentially with a single total confirmed target."""
    baseline = _confirmed_total(ctx.csv_path)
    for country in dict.fromkeys(countries):
        if ctx.is_stopped(root) or (root / "PAUSE").exists():
            return 2, _confirmed_total(ctx.csv_path) - baseline
        remaining = target - (_confirmed_total(ctx.csv_path) - baseline)
        if remaining <= 0:
            break
        command = [
            sys.executable,
            "-u",
            str(root / "scripts/tools/portal_batch.py"),
            "simplyhired",
            country,
            "--target",
            str(remaining),
            "--limit",
            "200",
            "--candidate",
            ctx.candidate_id,
            "--config",
            config,
        ]
        if data_dir:
            command.extend(["--data-dir", str(data_dir)])
        if send:
            command.append("--send")
        result = execute(command, cwd=str(root), check=False)
        if result.returncode != 0:
            return int(result.returncode), _confirmed_total(ctx.csv_path) - baseline
    return 0, _confirmed_total(ctx.csv_path) - baseline
