"""Write the international platform capability matrix (research + implementation status).

    .venv/bin/python scripts/ops/platform_matrix.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.common.platform_registry import PLATFORMS, RESEARCH_DATE, platform_rows, render_markdown  # noqa: E402


def main() -> int:
    rows = platform_rows()
    out_json = ROOT / "logs" / "platform_matrix.json"
    out_md = ROOT / "logs" / "platform_matrix.md"
    out_json.write_text(
        json.dumps({"research_date": RESEARCH_DATE, "platforms": rows}, indent=2), encoding="utf-8"
    )
    md = render_markdown()
    out_md.write_text(md, encoding="utf-8")
    docs_md = ROOT / "docs" / "PLATFORM_MATRIX.md"
    if docs_md.parent.exists():
        docs_md.write_text(md, encoding="utf-8")
    print(md)
    print(f"Wrote {out_json} and {out_md} ({len(PLATFORMS)} platforms)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
