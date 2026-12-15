"""Answer-gap loop: rank unresolved screening questions, show what the resolver now answers.

Run after every batch (or from cron):

    .venv/bin/python scripts/ops/answer_loop.py            # last 24h, top 25 open questions
    .venv/bin/python scripts/ops/answer_loop.py --hours 6  # since the last upgrade round

Reads the ledger's unanswered/required-empty reasons + logs/unknown_questions.json, then
evaluates every distinct question through ``resolve_field_answer`` with the live
``answers.json`` / ``profile.json``:

  * OPEN       — the resolver returns None: needs an answer-bank entry or a new rule.
  * MISMATCH   — the resolver returns a value whose kind cannot satisfy the question's
                 options (a number for a Yes/No question): a rule bug like the
                 "Do you have 2+ years …" → "3" case.
  * COVERED    — the resolver answers it now; skips with this reason came from a driver
                 path that bypassed the shared resolver.

Writes logs/answer_upgrade.md. The fix loop it feeds:
  1. add the truthful deterministic rule to core/common/form_filler.resolve_field_answer
     (or a curated answers.json key for one-off phrasing),
  2. add a test in tests/,
  3. restart the affected platform runner,
  4. re-run this script.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.answers import normalize  # noqa: E402
from core.common.form_filler import resolve_field_answer  # noqa: E402

_PREFIXES = ("unanswered_required_question:", "required_field_empty:")
_YES_NO_START = (
    "do you", "are you", "have you", "can you", "will you", "did you", "would you",
    "is your", "do you possess", "has ", "were you",
)


def collect_unanswered(csv_path: Path | str, since_iso: str) -> list[tuple[str, str]]:
    """(platform, question) pairs for every unresolved-flavoured ledger reason since ``since_iso``."""
    path = Path(csv_path)
    out: list[tuple[str, str]] = []
    if not path.exists():
        return out
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            ts = (row.get("timestamp") or "").strip()
            if ts < since_iso:
                continue
            reason = (row.get("reason") or "").strip()
            for prefix in _PREFIXES:
                if reason.startswith(prefix):
                    q = reason[len(prefix):].strip()
                    if q:
                        out.append(((row.get("platform") or "").strip().lower(), q))
                    break
    return out


def _kind_of(answer: str) -> str:
    low = (answer or "").strip().lower()
    if low in ("yes", "no"):
        return "yesno"
    if low.startswith(("yes ", "yes,", "no ", "no,")):
        return "yesno"
    try:
        float(low.replace(",", "").rstrip("+"))
        return "number"
    except ValueError:
        return "text"


def classify_questions(
    pairs: Iterable[tuple[str, str]],
    answer_bank: dict[str, str],
    profile: dict[str, Any],
) -> tuple[list[str], list[tuple[str, str]], dict[str, str]]:
    """Split distinct questions into (open, mismatches, covered).

    open       — resolve_field_answer returns None
    mismatches — (question, bogus answer): question reads Yes/No but resolver returned a
                 non-yes/no value (or the reverse)
    covered    — question -> answer the resolver would now fill
    """
    seen: dict[str, None] = {}
    for _platform, question in pairs:
        key = normalize(question)
        if key and key not in seen:
            seen[key] = None
    open_qs: list[str] = []
    mismatches: list[tuple[str, str]] = []
    covered: dict[str, str] = {}
    for norm_q in seen:
        # recover a readable question text: use first original with this normalization
        original = next(q for _p, q in pairs if normalize(q) == norm_q)
        ans = resolve_field_answer(original, answer_bank, profile)
        if ans is None:
            open_qs.append(original)
            continue
        low = original.lower().strip()
        if low.startswith(_YES_NO_START) and _kind_of(ans) != "yesno":
            # A URL/link answer (GitHub for "…projects or a Git repository?") is a text
            # input answer, not a broken Yes/No.
            if str(ans).strip().lower().startswith(("http://", "https://", "www.")):
                covered[original] = str(ans)
                continue
            # "Have you built …? Can you explain …?" is prose, not a radio Yes/No.
            if re.search(r"\b(explain|describe|tell us|provide (?:some )?detail)", low):
                covered[original] = str(ans)
                continue
            mismatches.append((original, ans))
            continue
        covered[original] = str(ans)
    return open_qs, mismatches, covered


def build_report(pairs: list[tuple[str, str]], answer_bank: dict[str, str], profile: dict[str, Any], top: int) -> str:
    counts: Counter[str] = Counter()
    by_platform: dict[str, Counter[str]] = defaultdict(Counter)
    for platform, question in pairs:
        counts[question] += 1
        by_platform[question][platform] += 1
    open_qs, mismatches, covered = classify_questions(pairs, answer_bank, profile)
    total_hits = sum(counts.values())
    lines = [
        "# Answer-gap loop",
        "",
        f"Generated {time.strftime('%Y-%m-%dT%H:%M:%S')} · {len(counts)} distinct blocking questions · "
        f"{total_hits} skip hits · open {len(open_qs)} · mismatched {len(mismatches)} · covered {len(covered)}",
        "",
        f"## OPEN — needs a rule or bank entry (top {top})",
        "",
        "| # | Hits | Platforms | Question |",
        "|---:|---:|---|---|",
    ]
    open_sorted = sorted(open_qs, key=lambda q: -counts[q])[:top]
    for i, q in enumerate(open_sorted, 1):
        plats = ",".join(p for p, _ in by_platform[q].most_common(3))
        lines.append(f"| {i} | {counts[q]} | {plats} | {q[:160].replace('|', '/').replace(chr(10), ' ')} |")
    lines += ["", "## MISMATCH — resolver answer cannot satisfy the question's options", ""]
    if mismatches:
        lines += ["| Hits | Question | Resolver returned |", "|---:|---|---|"]
        for q, ans in sorted(mismatches, key=lambda t: -counts[t[0]])[:top]:
            lines.append(f"| {counts[q]} | {q[:140]} | `{ans[:40]}` |")
    else:
        lines.append("None.")
    lines += ["", "## COVERED — resolver answers now (skips came from a bypassing driver path)", ""]
    for q, ans in sorted(covered.items(), key=lambda kv: -counts[kv[0]])[:top]:
        lines.append(f"- [{counts[q]}] {q[:120]} → `{ans[:60]}`")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Rank unresolved screening questions against the resolver.")
    ap.add_argument("--hours", type=float, default=24.0)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--csv", default=str(ROOT / "applications.csv"))
    ap.add_argument("--answers", default=str(ROOT / "answers.json"))
    ap.add_argument("--profile", default=str(ROOT / "profile.json"))
    ap.add_argument("--out", default=str(ROOT / "logs" / "answer_upgrade.md"))
    args = ap.parse_args()

    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - args.hours * 3600))
    pairs = collect_unanswered(args.csv, since)
    try:
        answer_bank = json.loads(Path(args.answers).read_text(encoding="utf-8"))
    except Exception:
        answer_bank = {}
    try:
        profile = json.loads(Path(args.profile).read_text(encoding="utf-8"))
    except Exception:
        profile = {}
    report = build_report(pairs, answer_bank, profile, args.top)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(report, encoding="utf-8")
    print(report)
    print(f"(written to {args.out})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
