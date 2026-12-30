"""Gate-checked, supervised Milestone 2 development run (docs/DEV_EVALUATION_PLAN.md).

  python scripts/run_dev.py generate   -> instances/dev/
  python scripts/run_dev.py evaluate   -> evidence/m2/dev_run/

Each phase: numbered gate record (never overwritten) -> refuse if the phase output exists -> supervised worker
(policy revision 2 thresholds, 50 ms deadline sampling, phase timeout) -> supervision record. No retries.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs import policy  # noqa: E402
from frs.devplan import EVALUATION_TIMEOUT_S, GENERATION_TIMEOUT_S  # noqa: E402
from frs.policy import GIB  # noqa: E402
from frs.resources import snapshot  # noqa: E402
from frs.supervisor import supervise  # noqa: E402

EV = ROOT / "evidence" / "m2"
INST = ROOT / "instances" / "dev"
RUN = EV / "dev_run"


def generation_complete() -> tuple[bool, str]:
    """Evaluation may start only after a clean, complete generation phase (checked before any gate record)."""
    sup = EV / "dev_generation" / "supervision.json"
    if not INST.exists() or not sup.exists():
        return False, "generation phase has not completed (instances/dev or its supervision record missing)"
    rec = json.loads(sup.read_text())
    if rec["returncode"] != 0 or rec["abort"] is not None:
        return False, f"generation phase did not finish cleanly (rc={rec['returncode']}, abort={rec['abort']})"
    return True, ""


def main(phase: str) -> int:
    if phase == "evaluate":
        ok, why = generation_complete()
        if not ok:
            print("REFUSED (no gate attempt recorded):", why)
            return 5
    EV.mkdir(parents=True, exist_ok=True)
    pre = snapshot(str(ROOT))
    gate = {"phase": phase, "policy": "revision 2 (entry 3.0 GiB), unchanged",
            "entry_min_available_gib": policy.ENTRY_MIN_AVAILABLE_GIB, "entry_min_disk_gib": policy.ENTRY_MIN_DISK_GIB,
            "measured": pre, "comparison": "raw bytes vs threshold * 2**30",
            **policy.entry_check(pre["available_ram_bytes"], pre["free_disk_bytes"])}
    n = len(list(EV.glob("dev_gate_*.json"))) + 1
    gate["attempt"] = n
    (EV / f"dev_gate_{n:02d}_{phase}_{'passed' if gate['passed'] else 'refused'}.json").write_text(json.dumps(gate, indent=2))
    if not gate["passed"]:
        print("ENTRY GATE FAILED - phase not started:", json.dumps(gate))
        return 2
    if phase == "generate":
        if INST.exists():
            print("REFUSED: instances/dev already exists (development instances are generated once)")
            return 3
        argv, timeout, out = [sys.executable, str(ROOT / "scripts" / "dev_worker.py"), "generate", str(INST)], GENERATION_TIMEOUT_S, EV / "dev_generation"
    elif phase == "evaluate":
        if RUN.exists():
            print("REFUSED: evidence/m2/dev_run already exists (the development evaluation runs once)")
            return 3
        argv, timeout, out = [sys.executable, str(ROOT / "scripts" / "dev_worker.py"), "evaluate", str(INST), str(RUN)], EVALUATION_TIMEOUT_S, RUN
    else:
        raise SystemExit(f"unknown phase {phase}")
    out.mkdir(parents=True, exist_ok=True)
    sv = supervise(argv, out / "worker_stdout.log", cwd=str(ROOT),
                   check=lambda rss, avail, el: policy.in_run_check(rss, avail, el, timeout_s=timeout))
    with open(out / "resource_samples.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["k", "target_s", "t_s", "probe_s", "worker_tree_rss_mib", "system_available_gib"])
        for x in sv["samples"]:
            w.writerow([x["k"], x["target_s"], x["t_s"], x["probe_s"], round(x["rss"] / 2**20, 2), round(x["available"] / GIB, 4)])
    post = snapshot(str(ROOT))
    rec = {"phase": phase, "returncode": sv["rc"], "abort": sv["abort"], "abort_level": sv["abort_level"],
           "kill_report": sv["kill_report"], "wall_s": round(sv["wall"], 3), "phase_timeout_s": timeout,
           "sampling": sv["stats"], "pre": pre, "post": post, "policy": policy.as_dict()}
    (out / "supervision.json").write_text(json.dumps(rec, indent=2))
    print(json.dumps({k: rec[k] for k in ("phase", "returncode", "abort", "wall_s")} | {"sampling": sv["stats"]}))
    return 0 if sv["rc"] == 0 and sv["abort"] is None else 4


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
