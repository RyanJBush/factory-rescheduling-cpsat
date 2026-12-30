"""Separate, measurement-only resource characterization (NOT the official pilot).

    python scripts/characterize.py generate   # create the single characterization scenario (once)
    python scripts/characterize.py run        # one supervised attempt (once)

Scenario: medium (16 jobs x 4 ops, 6 machines), high flexibility, long outage, generated with the
unchanged pilot generator. Seed partition: 900_000_000+ is reserved for characterization and lies
outside the pilot seeds (20261211 + 1000*k, k = 0..7) and outside any future evaluation partition.
Exactly one scenario is generated; no scenario is inspected or selected.

Policy (reviewer-authorised): entry available RAM >= 3.5 GiB, free disk >= 2 GiB; during the run
available RAM >= 2 GiB, worker process-tree RSS <= 1 GiB; supervisory timeout 30 s; 50 ms sampling;
one attempt, no retries. Acceptance for the conditional pilot-gate revision is evaluated and recorded:
success, valid final schedule, no engineering failure, peak RSS <= 512 MiB, min available >= 2.5 GiB,
no gate trips.
"""
from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.resources import GIB, Sampler, snapshot, tree_rss  # noqa: E402

CHAR_SEED = 900_000_001
CHAR_ID = "char_01_medium_high_long"
SCENARIO = ROOT / "instances" / "characterization" / f"{CHAR_ID}.json"
EV = ROOT / "evidence" / "characterization"
ENTRY_MIN_AVAILABLE_GIB, ENTRY_MIN_DISK_GIB = 3.5, 2.0
RUN_MIN_AVAILABLE_GIB, RSS_BUDGET_BYTES = 2.0, 1 * GIB
TIMEOUT_S, SAMPLE_S = 30.0, 0.05
ACCEPT_PEAK_RSS_MIB, ACCEPT_MIN_AVAIL_GIB = 512, 2.5


def generate() -> int:
    from frs.generator import make_scenario
    if SCENARIO.exists():
        print("REFUSED: characterization scenario already exists (generated exactly once)")
        return 1
    SCENARIO.parent.mkdir(parents=True, exist_ok=True)
    EV.mkdir(parents=True, exist_ok=True)
    sampler = Sampler(os.getpid(), interval=0.05)
    sampler.start()
    t0 = time.perf_counter()
    sc = make_scenario("medium", "high", "long", CHAR_SEED, CHAR_ID, original_objective="legacy_h_plus_1")
    wall = time.perf_counter() - t0
    res = sampler.stop()
    sc["purpose"] = "resource characterization only; not part of the pilot or any evaluation set"
    SCENARIO.write_text(json.dumps(sc, indent=1))
    info = {"id": CHAR_ID, "seed": CHAR_SEED, "seed_partition": "900000000+ (characterization only)",
            "generator_config": sc["generator_config"], "original_solve": sc["original_solve"],
            "original_metrics": sc["original_metrics"], "outage": sc["outage"],
            "generation_wall_s": round(wall, 3), "generation_resources": res}
    (EV / "scenario_generation.json").write_text(json.dumps(info, indent=2))
    print(json.dumps({k: info[k] for k in ("id", "seed", "outage", "generation_wall_s", "generation_resources")}))
    return 0


def kill_tree(proc):
    procs = proc.children(recursive=True) + [proc]
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)


def run() -> int:
    run_dir = EV / "run_01"
    if run_dir.exists():
        print("REFUSED: characterization already attempted (one attempt only)")
        return 3
    run_dir.mkdir(parents=True)
    pre = snapshot(str(ROOT))
    gate = {"policy": {"entry_min_available_gib": ENTRY_MIN_AVAILABLE_GIB, "entry_min_disk_gib": ENTRY_MIN_DISK_GIB,
                       "run_min_available_gib": RUN_MIN_AVAILABLE_GIB, "rss_budget_mib": RSS_BUDGET_BYTES / 2**20,
                       "timeout_s": TIMEOUT_S, "sample_interval_s": SAMPLE_S, "workers": 1, "seed": 12345,
                       "time_limit_s": 2.0},
            "comparison": "raw bytes vs threshold * 2**30", "entry_snapshot": pre,
            "ram_ok": pre["available_ram_bytes"] >= ENTRY_MIN_AVAILABLE_GIB * GIB,
            "disk_ok": pre["free_disk_bytes"] >= ENTRY_MIN_DISK_GIB * GIB}
    gate["passed"] = gate["ram_ok"] and gate["disk_ok"]
    (run_dir / "entry_gate.json").write_text(json.dumps(gate, indent=2))
    if not gate["passed"]:
        print("CHARACTERIZATION ENTRY GATE FAILED:", json.dumps(gate))
        return 2

    t0 = time.perf_counter()
    log = open(run_dir / "worker_stdout.log", "w")
    child = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "characterize_worker.py"), str(SCENARIO), str(run_dir)],
                             stdout=log, stderr=subprocess.STDOUT, cwd=str(ROOT))
    proc = psutil.Process(child.pid)
    samples, abort = [], None
    while child.poll() is None:
        el = time.perf_counter() - t0
        rss, avail = tree_rss(proc), psutil.virtual_memory().available
        samples.append((round(el, 3), rss, avail))
        if rss > RSS_BUDGET_BYTES:
            abort = f"worker process-tree RSS {rss / 2**20:.1f} MiB > 1024 MiB"
        elif avail < RUN_MIN_AVAILABLE_GIB * GIB:
            abort = f"available RAM {avail / GIB:.3f} GiB < {RUN_MIN_AVAILABLE_GIB} GiB"
        elif el > TIMEOUT_S:
            abort = f"supervisory timeout {TIMEOUT_S} s exceeded"
        if abort:
            kill_tree(proc)
            break
        time.sleep(SAMPLE_S)
    rc = child.wait()
    log.close()
    wall = time.perf_counter() - t0
    with open(run_dir / "resource_samples.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["elapsed_s", "worker_tree_rss_mib", "system_available_gib"])
        for el, rss, av in samples:
            w.writerow([el, round(rss / 2**20, 2), round(av / GIB, 4)])
    result = json.loads((run_dir / "result.json").read_text()) if (run_dir / "result.json").exists() else None
    peak = max((s[1] for s in samples), default=0) / 2**20
    min_av = min((s[2] for s in samples), default=0) / GIB
    checks = {
        "pipeline_completed": rc == 0 and abort is None and result is not None,
        "final_schedule_valid": bool(result and result["final_valid"] and result["final_admissible"]),
        "no_engineering_failure": bool(result and not result["engineering_failure"]),
        "peak_rss_le_512_mib": peak <= ACCEPT_PEAK_RSS_MIB,
        "min_available_ge_2_5_gib": min_av >= ACCEPT_MIN_AVAIL_GIB,
        "no_gate_tripped": abort is None,
    }
    verdict = {"process_exit_status": rc, "abort_reason": abort, "wall_incl_interpreter_start_s": round(wall, 3),
               "n_samples": len(samples), "peak_worker_tree_rss_mib": round(peak, 1),
               "min_system_available_gib": round(min_av, 3), "acceptance_checks": checks,
               "accepted_for_gate_revision": all(checks.values()), "result": result,
               "note": "Preliminary single-run resource evidence, not a proven worst-case bound."}
    (run_dir / "verdict.json").write_text(json.dumps(verdict, indent=2))
    print(json.dumps({k: verdict[k] for k in ("process_exit_status", "abort_reason", "wall_incl_interpreter_start_s",
                                               "peak_worker_tree_rss_mib", "min_system_available_gib",
                                               "acceptance_checks", "accepted_for_gate_revision")}, indent=1))
    return 0 if verdict["accepted_for_gate_revision"] else 1


if __name__ == "__main__":
    raise SystemExit({"generate": generate, "run": run}[sys.argv[1]]())
