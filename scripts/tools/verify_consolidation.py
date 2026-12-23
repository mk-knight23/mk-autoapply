"""Single-command safe fixture verification and integrated cross-product simulation."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.candidates import CandidateRegistry
from scripts.tools import autojob_stage, discovery_preview, evidence_preview, private_dashboard, reconcile_report


def run_integrated_simulation() -> dict:
    with tempfile.TemporaryDirectory(prefix="mk_sim_") as tmp:
        ws = Path(tmp)
        reg = CandidateRegistry(data_dir=ws / "data", repo_root=ws / "repo")
        cand = reg.create_candidate(
            full_name="Synthetic Operator",
            email="synthetic@example.invalid",
            profile={"country": "India", "yearsOfExperience": "3", "requiresSponsorship": True},
            preferences={"target_markets": ["remote"]},
        )
        ctx = reg.get_context(cand["candidate_id"])

        # 1. Discovery preview on fixture.
        disc_in = json.loads((ROOT / "tests" / "fixtures" / "discovery_preview.json").read_text(encoding="utf-8"))
        disc_report = discovery_preview.preview(disc_in)

        # 2. Staged AUTOJOB batch -> candidate-scoped simulation.
        now = datetime(2026, 12, 23, 10, 0, tzinfo=UTC)
        old_home = Path.home()
        import os
        os.environ["HOME"] = str(ws / "home")
        (ws / "home").mkdir()
        try:
            staged = autojob_stage.stage(
                ctx.candidate_id.lower(),
                [
                    {
                        "job_key": "sj_sim_1",
                        "company": "SimAI Labs",
                        "title": "AI Engineer",
                        "url": "https://boards.greenhouse.io/simai/jobs/101",
                        "employer_domain": "simai.example",
                        "description": (
                            "Build production AI agents, LangGraph workflows, and RAG pipelines. "
                            "Remote globally / work from anywhere with 2+ years Python experience."
                        ),
                    }
                ],
                now.isoformat(),
            )
            sim = autojob_stage.simulate_staged_batch(Path(staged["path"]), ctx=ctx, now=now)
        finally:
            os.environ["HOME"] = str(old_home)

        # 3. Scoped evidence projection -> reconciliation -> private dashboard render.
        ledger_proj = json.loads((ROOT / "tests" / "fixtures" / "ledger_projection.json").read_text(encoding="utf-8"))
        ev_export = json.loads((ROOT / "tests" / "fixtures" / "handler_evidence.json").read_text(encoding="utf-8"))
        rec = evidence_preview.reconcile(ledger_proj, ev_export)
        funnel = reconcile_report.reconcile_campaign(ledger_proj["applications"], rec["timeline"], window_label="synthetic")
        html = private_dashboard.render(ledger_proj, ev_export, snapshot_scope="synthetic")
        out_html = ws / "sim_dashboard.html"
        out_html.write_text(html, encoding="utf-8")
        return {
            "ok": True,
            "discovery_rows": len(disc_report.get("rows", [])),
            "simulation_counts": sim["counts"],
            "reconcile_counts": rec["counts"],
            "funnel_confirmed": funnel["confirmed_submissions"],
            "dashboard_bytes": out_html.stat().st_size,
        }


def main() -> int:
    sim = run_integrated_simulation()
    print(json.dumps({"integrated_simulation": sim}, indent=2))
    unit = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=str(ROOT))
    return unit.returncode


if __name__ == "__main__":
    raise SystemExit(main())
