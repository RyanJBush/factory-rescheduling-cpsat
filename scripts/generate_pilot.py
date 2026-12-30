"""Step I: generate and save the eight feasibility-pilot scenarios (original-schedule cost measured separately).

Writes instances/pilot/<id>.json and evidence/generation_summary.json. Refuses to start below
2 GiB available RAM (generation is a separate, lighter phase than the pilot benchmark).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.generator import pilot_scenarios, make_scenario  # noqa: E402
from frs.resources import Sampler, snapshot  # noqa: E402

GEN_MIN_AVAILABLE_GIB = 2.0


def main():
    out_dir = ROOT / "instances" / "pilot"
    out_dir.mkdir(parents=True, exist_ok=True)
    ev = ROOT / "evidence"
    ev.mkdir(exist_ok=True)
    pre = snapshot(str(ROOT))
    if pre["available_ram_bytes"] < GEN_MIN_AVAILABLE_GIB * 2 ** 30:
        (ev / "generation_summary.json").write_text(json.dumps({"refused": True, "pre": pre}, indent=2))
        print("REFUSED: available RAM below generation floor", pre)
        return 2
    sampler = Sampler(os.getpid(), interval=0.1)
    sampler.start()
    t0 = time.perf_counter()
    rows = []
    for name, s, f, o, seed in pilot_scenarios():
        sc = make_scenario(s, f, o, seed, name, original_objective="legacy_h_plus_1")
        (out_dir / f"{name}.json").write_text(json.dumps(sc, indent=1))
        om = sc["original_metrics"]
        rows.append({"id": name, "seed": seed, "orig_status": sc["original_solve"]["status"],
                     "orig_solver_s": round(sc["original_solve"]["solver_wall_time_s"], 3),
                     "orig_det_time": sc["original_solve"]["deterministic_time"],
                     "orig_tardiness": om["total_tardiness"], "orig_makespan": om["makespan"],
                     "outage": sc["outage"]})
        print(rows[-1])
    res = sampler.stop()
    summary = {"refused": False, "pre": pre, "post": snapshot(str(ROOT)), "generation_wall_s": round(time.perf_counter() - t0, 2),
               "resources": res, "scenarios": rows}
    (ev / "generation_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({k: summary[k] for k in ("generation_wall_s", "resources")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
