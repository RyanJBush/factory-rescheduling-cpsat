"""Step J/K supervisor: resource gates + bounded execution of the eight-instance pilot.

All thresholds come from frs.policy (reviewer-approved second revision; docs/RESOURCE_POLICY.md):
  entry : available RAM >= 3.0 GiB and free disk >= 2 GiB, else refuse (evidence preserved)
  during: precautionary abort if available RAM < 2.25 GiB or worker process-tree RSS > 512 MiB;
          hard abort if available RAM < 2.0 GiB or RSS > 1 GiB; supervisory timeout 120 s;
          on any abort only the worker process tree started here is terminated. No retries.
Solver settings (pilot_worker.py, from frs.policy): 1 worker, seed 12345, 2 s wall-clock limit per instance.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs import policy  # noqa: E402
from frs.policy import GIB  # noqa: E402
from frs.resources import snapshot  # noqa: E402
from frs.supervisor import supervise  # noqa: E402,F401  (re-exported for tests)


# Milestone 2: the supervisor (deadline-based sampling, POSIX-safe termination) lives in frs.supervisor.
# The official Milestone 1 run was executed with the earlier in-file version (commit 484cc1b); this script
# now refuses to run again because evidence/pilot/official_run exists.


def main():
    out = ROOT / "evidence" / "pilot"
    out.mkdir(parents=True, exist_ok=True)
    pre = snapshot(str(ROOT))
    gate = {"policy": "second revision (entry 3.0 GiB)", "entry_min_available_gib": policy.ENTRY_MIN_AVAILABLE_GIB,
            "entry_min_disk_gib": policy.ENTRY_MIN_DISK_GIB, "measured": pre,
            "comparison": "raw bytes vs threshold * 2**30",
            **policy.entry_check(pre["available_ram_bytes"], pre["free_disk_bytes"])}
    # every gate attempt gets its own numbered record; earlier refusals are never overwritten
    n = len(list(out.glob("gate_check_*.json"))) + 1
    gate["attempt"] = n
    (out / f"gate_check_{n:02d}_{'passed' if gate['passed'] else 'refused'}.json").write_text(json.dumps(gate, indent=2))
    if not gate["passed"]:
        print("ENTRY GATE FAILED - pilot not started:", json.dumps(gate))
        return 2

    run_dir = out / "official_run"  # distinct, never-overwritten location for the single official execution
    if run_dir.exists():
        print("REFUSED: official pilot run directory already exists (the pilot runs exactly once)")
        return 3
    run_dir.mkdir()
    sv = supervise([sys.executable, str(ROOT / "scripts" / "pilot_worker.py"), str(run_dir)], run_dir / "worker_stdout.log",
                   cwd=str(ROOT))
    rc, samples, abort, abort_level, wall = sv["rc"], sv["samples"], sv["abort"], sv["abort_level"], sv["wall"]
    with open(run_dir / "resource_samples.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["elapsed_s", "worker_tree_rss_mib", "system_available_gib"])
        for x in samples:
            w.writerow([x["t_s"], round(x["rss"] / 2**20, 2), round(x["available"] / GIB, 4)])
    rows = []
    res_path = run_dir / "results.jsonl"
    if res_path.exists():
        rows = [json.loads(line) for line in res_path.read_text().splitlines() if line.strip()]
    eng_fail = [r["id"] for r in rows if r.get("engineering_failure") or not r.get("final_valid")]
    sup_verdict = {"instances_completed": len(rows), "instances_expected": 8, "engineering_failures": eng_fail,
                   "engineering_success": rc == 0 and abort is None and len(rows) == 8 and not eng_fail}
    sup = {"gate": gate, "worker_returncode": rc, "aborted": abort is not None, "abort_level": abort_level,
           "abort_reason": abort,
           "verdict": sup_verdict,
           "benchmark_wall_s": round(wall, 3), "n_samples": len(samples),
           "peak_worker_tree_rss_mib": round(max((x["rss"] for x in samples), default=0) / 2**20, 1),
           "min_system_available_gib": round(min((x["available"] for x in samples), default=0) / GIB, 3),
           "sampling": sv["stats"], "kill_report": sv["kill_report"],
           "post": snapshot(str(ROOT)),
           "policy": policy.as_dict()}
    (run_dir / "supervisor.json").write_text(json.dumps(sup, indent=2))
    print(json.dumps({k: sup[k] for k in ("worker_returncode", "aborted", "abort_level", "abort_reason", "verdict",
                                           "benchmark_wall_s",
                                           "peak_worker_tree_rss_mib", "min_system_available_gib")}))
    return 0 if sup_verdict["engineering_success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
