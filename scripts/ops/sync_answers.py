"""Sync root answers.json into extension/answers.json."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.common.answers import load_answers, save_answers


def main() -> int:
    """Read answers.json and mirror formatted JSON to extension/answers.json."""
    src = str(ROOT_DIR / "answers.json")
    dst = str(ROOT_DIR / "extension" / "answers.json")
    answers = load_answers(src)
    save_answers(answers, path=src, mirror_extension_path=dst)
    print(f"Synced {len(answers)} Q&A entries -> {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
