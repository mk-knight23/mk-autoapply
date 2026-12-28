"""Per-platform OFFLINE verification harness.

Checks every platform under ``core/platforms`` (plus dispatch-only names found in
``scripts/run.py``) without starting a browser or touching the network:

  1. import      -- driver module imports via importlib and exposes apply*/run* callables
  2. dispatch    -- platform name appears in ``scripts/run.py`` dispatch source
  3. coverage    -- top blocking labels from applications.csv (window) resolve via
                    core.common.form_filler.resolve_field_answer with answers.json + profile.json
  4. tests       -- number of test files under tests/ mentioning the platform

Read-only: never writes files or bytecode. Missing/corrupt inputs degrade to
unknown/WARN/SKIP-style values instead of raising.

Usage:
    python scripts/ops/platform_verify.py [--root DIR] [--json] [--days 30]
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import inspect
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_NON_PLATFORM_DIRS = {"__pycache__"}
_REASON_PREFIXES = ("required_field_empty:", "unanswered_required_question:")
_LABEL_IGNORES = {"custom_modal_fields"}


def _parse_ts(raw: str | None) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def _load_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# --------------------------------------------------------------------------- discovery


def discover_platforms(root: Path) -> tuple[list[str], Path | None]:
    """Platform directory names under ``<root>/core/platforms`` (repo fallback)."""
    for base in (root / "core" / "platforms", REPO_ROOT / "core" / "platforms"):
        try:
            if base.is_dir():
                names = sorted(
                    entry.name
                    for entry in base.iterdir()
                    if entry.is_dir() and entry.name not in _NON_PLATFORM_DIRS and not entry.name.startswith("_")
                )
                return names, base
        except OSError:
            continue
    return [], None


def _run_py_path(root: Path) -> Path:
    return root / "scripts" / "run.py"


def _dispatch_source(root: Path) -> str | None:
    path = _run_py_path(root)
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None


def discover_dispatch_names(source: str | None) -> list[str]:
    """Extract platform keys referenced in scripts/run.py via simple regexes."""
    if not source:
        return []
    names: set[str] = set()
    # e.g. valid = {"wellfound", "ziprecruiter", ..., "all"}
    for block in re.findall(r"valid\s*=\s*\{([^}]*)\}", source, flags=re.S):
        for tok in re.findall(r"['\"]([a-z][a-z0-9_]*)['\"]", block):
            names.add(tok)
    # e.g. {"ziprecruiter": _run_zr, ...}
    for tok in re.findall(r"['\"]([a-z][a-z0-9_]+)['\"]\s*:\s*_?run", source):
        names.add(tok)
    names.discard("all")
    return sorted(names)


# --------------------------------------------------------------------------- checks


def _driver_module_files(platform_dir: Path) -> list[Path]:
    if not platform_dir.is_dir():
        return []
    for preferred in ("driver.py", "client.py"):
        cand = platform_dir / preferred
        if cand.is_file():
            return [cand]
    try:
        files = sorted(
            p
            for p in platform_dir.glob("*.py")
            if p.name != "__init__.py" and not p.name.startswith("_") and p.is_file()
        )
    except OSError:
        return []
    return files


def _scan_entrypoints(module: Any) -> list[str]:
    found: list[str] = []
    try:
        attrs = dir(module)
    except Exception:
        return found
    for attr in attrs:
        if not (attr.startswith("apply") or attr.startswith("run")):
            continue
        try:
            obj = getattr(module, attr)
        except Exception:
            continue
        if inspect.ismodule(obj):
            continue
        if callable(obj):
            found.append(attr)
    return sorted(set(found))


def check_import(platform: str, base: Path | None) -> tuple[str, list[str]]:
    """Import driver module(s) via importlib (no browser start) and find apply*/run*."""
    if base is None:
        return "FAIL", []
    platform_dir = base / platform
    files = _driver_module_files(platform_dir)
    if not files:
        return "FAIL", []

    imported = 0
    errors = 0
    entrypoints: set[str] = set()
    for i, path in enumerate(files):
        mod_name = f"_platform_verify_{platform}_{path.stem}_{i}"
        try:
            spec = importlib.util.spec_from_file_location(mod_name, str(path))
            if spec is None or spec.loader is None:
                errors += 1
                continue
            module = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = module
            try:
                spec.loader.exec_module(module)
            finally:
                sys.modules.pop(mod_name, None)
            imported += 1
            entrypoints.update(_scan_entrypoints(module))
        except Exception:
            errors += 1
            continue

    if imported == 0:
        return "FAIL", []
    if errors:
        return "WARN", sorted(entrypoints)
    if not entrypoints:
        return "WARN", []
    return "PASS", sorted(entrypoints)


def check_dispatch(platform: str, source: str | None) -> str:
    if source is None:
        return "WARN"
    if re.search(rf"(?<![a-z0-9_]){re.escape(platform.lower())}(?![a-z0-9_])", source.lower()):
        return "PASS"
    return "WARN"


def _extract_labels(reason: str) -> list[str]:
    reason = str(reason or "").strip()
    for marker in _REASON_PREFIXES:
        if reason.startswith(marker):
            tail = reason[len(marker) :].strip()
            labels: list[str] = []
            for part in tail.split("; "):
                part = part.strip().strip("*").strip()
                if part and part not in _LABEL_IGNORES:
                    labels.append(part)
            return labels
    return []


def load_label_counts(root: Path, *, days: int = 30, now: datetime | None = None) -> dict[str, Counter]:
    """Count blocking labels per platform from applications.csv within the window."""
    now = now or datetime.now()
    cutoff = now - timedelta(days=days)
    by_platform: dict[str, Counter] = {}
    csv_path = root / "applications.csv"
    if not csv_path.is_file():
        return by_platform
    try:
        with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            if not reader.fieldnames or "platform" not in reader.fieldnames or "reason" not in reader.fieldnames:
                return by_platform
            for row in reader:
                platform = (row.get("platform") or "").strip().lower()
                if not platform:
                    continue
                reason = row.get("reason") or ""
                if not any(reason.strip().startswith(p) for p in _REASON_PREFIXES):
                    continue
                ts = _parse_ts(row.get("timestamp"))
                if ts is None or ts < cutoff or ts > now + timedelta(days=1):
                    continue
                labels = _extract_labels(reason)
                if not labels:
                    continue
                counter = by_platform.setdefault(platform, Counter())
                for label in labels:
                    counter[label] += 1
    except Exception:
        return by_platform
    return by_platform


def check_answer_coverage(
    labels: Counter,
    root: Path,
    *,
    resolve_cache: dict[str, bool] | None = None,
) -> tuple[float | None, list[str]]:
    """Resolve top-20 blocking labels with answers.json + profile.json.

    Returns (coverage_pct or None when unknown, missing labels).
    """
    answers_path = root / "answers.json"
    profile_path = root / "profile.json"
    if not answers_path.is_file() or not profile_path.is_file():
        return None, []
    answers_raw = _load_json_dict(answers_path)
    profile = _load_json_dict(profile_path)
    if answers_raw is None or profile is None:
        return None, []
    bank: dict[str, str] = {}
    for k, v in answers_raw.items():
        if isinstance(v, (str, int, float, bool)):
            bank[str(k)] = str(v)
        elif v is None:
            continue
    try:
        from core.common.form_filler import resolve_field_answer  # lazy: heavy imports
    except Exception:
        return None, []

    if resolve_cache is None:
        resolve_cache = {}
    top = [label for label, _ in labels.most_common(20)]
    if not top:
        return 100.0, []
    missing: list[str] = []
    covered = 0
    for label in top:
        if label in resolve_cache:
            ok = resolve_cache[label]
        else:
            try:
                answer = resolve_field_answer(label, bank, profile)
                ok = answer is not None
            except Exception:
                ok = False
            resolve_cache[label] = ok
        if ok:
            covered += 1
        else:
            missing.append(label)
    pct = round(100.0 * covered / len(top), 1)
    return pct, missing


def load_test_corpus(root: Path) -> list[tuple[str, str]]:
    """(filename, lowercased content) for test_*.py under tests/ (best effort)."""
    tests_dir = root / "tests"
    corpus: list[tuple[str, str]] = []
    if not tests_dir.is_dir():
        return corpus
    try:
        for path in sorted(tests_dir.glob("test_*.py")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace").lower()
            except Exception:
                text = ""
            corpus.append((path.name.lower(), text))
    except OSError:
        pass
    return corpus


def count_platform_tests(platform: str, corpus: list[tuple[str, str]]) -> int:
    name = platform.lower()
    pattern = re.compile(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])")
    count = 0
    for filename, text in corpus:
        if name in filename or pattern.search(text):
            count += 1
    return count


# --------------------------------------------------------------------------- report


def build_report(
    root: Path | str,
    *,
    days: int = 30,
    now: datetime | None = None,
    platforms: list[str] | None = None,
) -> list[dict[str, Any]]:
    root = Path(root).expanduser()
    now = now or datetime.now()
    dirs, base = discover_platforms(root)
    dispatch_source = _dispatch_source(root)
    extra = discover_dispatch_names(dispatch_source)
    names = list(platforms) if platforms is not None else sorted(dict.fromkeys([*dirs, *extra]))

    label_counts = load_label_counts(root, days=days, now=now)
    corpus = load_test_corpus(root)
    resolve_cache: dict[str, bool] = {}
    rows: list[dict[str, Any]] = []

    for platform in names:
        import_status, _entrypoints = check_import(platform, base)
        dispatch_status = check_dispatch(platform, dispatch_source)
        pct, missing = check_answer_coverage(
            label_counts.get(platform.lower(), Counter()),
            root,
            resolve_cache=resolve_cache,
        )
        test_count = count_platform_tests(platform, corpus)

        if import_status == "FAIL":
            overall = "FAIL"
        elif (
            import_status != "PASS"
            or dispatch_status != "PASS"
            or pct is None
            or pct < 100.0
            or test_count == 0
        ):
            overall = "WARN"
        else:
            overall = "PASS"

        rows.append(
            {
                "platform": platform,
                "checks": {
                    "import": import_status,
                    "dispatch": dispatch_status,
                    "answer_coverage_pct": pct,
                    "missing_labels": missing,
                    "tests": test_count,
                },
                "overall": overall,
            }
        )
    return rows


def render_table(rows: list[dict[str, Any]]) -> str:
    headers = ("Platform", "Import", "Dispatch", "Coverage", "Missing", "Tests", "Overall")
    table: list[tuple[str, ...]] = []
    for row in rows:
        checks = row["checks"]
        pct = checks.get("answer_coverage_pct")
        cov = "unknown" if pct is None else f"{pct:.1f}%"
        missing = checks.get("missing_labels") or []
        miss_txt = "—" if not missing else "; ".join(missing[:2])[:48]
        if len(missing) > 2:
            miss_txt += f" (+{len(missing) - 2})"
        table.append(
            (
                row["platform"],
                str(checks.get("import")),
                str(checks.get("dispatch")),
                cov,
                miss_txt,
                str(checks.get("tests")),
                row["overall"],
            )
        )
    widths = [len(h) for h in headers]
    for cells in table:
        for i, cell in enumerate(cells):
            widths[i] = max(widths[i], min(len(cell), 60))
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    lines = [fmt.format(*headers), fmt.format(*("-" * w for w in widths))]
    lines.extend(fmt.format(*cells) for cells in table)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline per-platform verification harness.")
    default_root = os.environ.get("MK_LIVE_ROOT") or os.getcwd()
    parser.add_argument("--root", default=default_root, help="Runtime root (default: $MK_LIVE_ROOT or cwd)")
    parser.add_argument("--json", action="store_true", help="Print JSON list instead of a table")
    parser.add_argument("--days", type=int, default=30, help="Ledger window in days (default 30)")
    args = parser.parse_args(argv)

    try:
        rows = build_report(Path(args.root), days=args.days)
    except Exception as exc:  # never raise: degrade to empty list
        rows = []
        print(f"platform_verify: degraded ({exc})", file=sys.stderr)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
    else:
        print(render_table(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
