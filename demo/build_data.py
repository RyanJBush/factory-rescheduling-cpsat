"""Write static/data.js from the saved held-out evidence. Read-only with respect to the evidence; no solver is used.

    python demo/build_data.py            write the file
    python demo/build_data.py --check    fail if the committed file differs from what the evidence gives
All 96 scenarios are included. The page opens with the scenario of median improvement, not with the best one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE, OUT = ROOT / "evidence" / "m3", Path(__file__).resolve().parent / "static" / "data.js"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from compact import compact  # noqa: E402


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def build() -> str:
    plan = load(ROOT / "docs" / "M3_HELD_OUT_MANIFEST.json")["scenarios"]
    analysis = load(ROOT / "evidence" / "m3_analysis" / "heldout_primary.json")
    improvement = {r["id"]: r["improvement_per_job_vs_best_heuristic"] for r in analysis["per_scenario"] if r["in_primary_statistics"]}
    scenarios = []
    for p in plan:
        saved = load(EVIDENCE / f"batch_{p['k'] // 16}" / "evaluation" / "results" / f"{p['id']}_result.json")
        scenarios.append({**compact(saved["scenario"], saved["result"]), "config": p["k"] % 16, "gain": improvement.get(p["id"])})
    d, p = analysis["descriptive"], analysis["primary"]
    summary = {
        "n": p["n"],
        "n_planned": p["n_planned"],
        "mean": p["mean"],
        "ci95": p["ci95"],
        "sd": p["sd"],
        "verdict": analysis["assessment"]["5_success_criterion"]["verdict"],
        "median": d["improvement_per_job"]["median"],
        "max": d["improvement_per_job"]["max"],
        "n_improved": d["improvement_per_job"]["n_improved"],
        "n_tied": d["improvement_per_job"]["n_tied"],
        "n_at_least_1": d["improvement_per_job"]["n_at_least_one_minute_per_job"],
        "engineering_failures": len(d["engineering_failures"]),
        "solver_status": d["solver_status"],
        "by_factor": d["by_factor"],
        "median_seconds": d["runtime_s"]["end_to_end_s"]["median"],
        "max_seconds": d["runtime_s"]["end_to_end_s"]["max"],
    }
    # The page opens with a typical case: improved, proven optimal, and closest to the median improvement.
    typical = [s for s in scenarios if s["source"] == "cpsat" and s["solver"]["status"] == "OPTIMAL"]
    opening = min(typical, key=lambda s: (abs(s["gain"] - summary["median"]), s["id"]))
    data = {"summary": summary, "opening": opening["id"], "scenarios": scenarios}
    return "window.FRS_DATA = " + json.dumps(data, separators=(",", ":")) + ";\n"


def main(argv: list[str]) -> int:
    text = build()
    if "--check" in argv:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
        print("demo data matches the evidence" if same else "demo data DIFFERS from the evidence: run python demo/build_data.py")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(text) // 1024} KiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
