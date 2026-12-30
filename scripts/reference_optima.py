"""Record the independent exhaustive optima vs CP-SAT for the handcrafted outage cases
-> evidence/reference_optima.json (the same comparisons are asserted in tests/test_bruteforce.py)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from frs.bruteforce import brute_force  # noqa: E402
from frs.model import Instance  # noqa: E402
from frs.outage import classify  # noqa: E402
from frs.solver import horizon, solve_reschedule  # noqa: E402
from handcrafted import CASES, OUTAGE_CASES  # noqa: E402


def main():
    rows = {}
    for name in OUTAGE_CASES:
        c = CASES[name]
        ctx = classify(Instance.from_dict(c["instance"]), c["original"], c["outage"])
        H, d_max = horizon(ctx), c["expected"]["d_max"]
        row = {"U": ctx.U, "horizon": H, "d_max": d_max, "hand_expected": c["expected"]["optimal_tardiness"]}
        for label, budget in (("budgeted", d_max), ("unbudgeted", None)):
            t0 = time.perf_counter()
            bf = brute_force(c["instance"], c["original"], c["outage"], budget, H)
            bf_s = time.perf_counter() - t0
            bfw = brute_force(c["instance"], c["original"], c["outage"], budget, H + 15)
            cp = solve_reschedule(ctx, budget, time_limit=2.0, seed=3)
            row[label] = {"brute_force_tardiness": bf["tardiness"], "brute_force_wide_horizon_tardiness": bfw["tardiness"],
                          "brute_force_feasible_leaves": bf["stats"]["feasible"], "brute_force_s": round(bf_s, 3),
                          "brute_force_argmin": bf["assignment"], "brute_force_stability": bf["stability"],
                          "cpsat_status": cp["status"], "cpsat_objective": cp["objective"], "cpsat_bound": cp["best_bound"],
                          "cpsat_stability": cp.get("solver_stability"),
                          "agree": bf["tardiness"] == bfw["tardiness"] == cp["objective"]}
        row["budget_binding"] = row["budgeted"]["brute_force_tardiness"] > row["unbudgeted"]["brute_force_tardiness"]
        rows[name] = row
        print(name, row["budgeted"]["agree"], row["unbudgeted"]["agree"], "binding" if row["budget_binding"] else "")
    out = {"all_agree": all(r[k]["agree"] for r in rows.values() for k in ("budgeted", "unbudgeted")), "cases": rows}
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evidence" / "reference_optima.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2))
    print("ALL_AGREE" if out["all_agree"] else "DISAGREEMENT")
    return 0 if out["all_agree"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
