"""Backward compatibility without solving: compare the models built by the current code with those built by the
preserved commit 52b7aef (source read from Git). Saved pilot and development instances are only read; CpSolver.solve is replaced.

legacy_lower_bound must give a byte-identical CP-SAT model and identical parameters; exact must differ only in the
tardiness constraints (one changed constraint per job).
"""
from __future__ import annotations

import json
import subprocess
import sys
import types
from pathlib import Path

from ortools.sat.python import cp_model

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from frs import solver as new  # noqa: E402
from frs.model import Instance  # noqa: E402
from frs.outage import classify  # noqa: E402

BASE = "52b7aef4dc63a6c9a41c79f97239071e3907060f"


class Captured(Exception):
    pass


def _capture(self, model, *a, **k):
    raise Captured(str(model.proto), str(self.parameters))


def built(fn, *a, **k):
    try:
        fn(*a, **k)
    except Captured as c:
        return c.args
    raise RuntimeError("solve was not reached")


def main() -> int:
    old = types.ModuleType("frs._solver_base")
    old.__package__ = "frs"
    src = subprocess.run(["git", "show", f"{BASE}:src/frs/solver.py"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    exec(compile(src, "solver_base", "exec"), old.__dict__)
    cp_model.CpSolver.solve = _capture
    rows = []
    for f in sorted((ROOT / "instances").glob("*/*.json")):
        sc = json.loads(f.read_text(encoding="utf-8"))
        if "instance" not in sc or f.parent.name not in ("pilot", "dev"):
            continue
        inst, ctx = Instance.from_dict(sc["instance"]), None
        ctx = classify(inst, sc["original"], sc["outage"])
        mode = sc.get("original_objective", "legacy_h_plus_1")
        for stage, o, n in (("original", lambda: built(old.solve_original, inst, objective=mode, deterministic_limit=2.0),
                             lambda t: built(new.solve_original, inst, objective=mode, deterministic_limit=2.0, tardiness=t)),
                            ("reschedule", lambda: built(old.solve_reschedule, ctx, 500), lambda t: built(new.solve_reschedule, ctx, 500, tardiness=t))):
            base, exact = o(), n("exact")
            a, b = base[0].count("constraints {"), exact[0].count("constraints {")
            rows.append({"instance": f.stem, "stage": stage, "legacy_identical": n("legacy_lower_bound") == base,
                         "exact_parameters_identical": exact[1] == base[1], "exact_model_differs": exact[0] != base[0],
                         "constraints_base": a, "constraints_exact": b, "lin_max_added": exact[0].count("lin_max {") - base[0].count("lin_max {"),
                         "n_jobs": len(inst.jobs)})
    ok = bool(rows) and all(r["legacy_identical"] and r["exact_parameters_identical"] and r["exact_model_differs"]
                            and r["constraints_base"] == r["constraints_exact"] and r["lin_max_added"] == r["n_jobs"] for r in rows)
    out = {"base_commit": BASE, "optimizer_solves": 0, "n_models": len(rows), "all_as_expected": ok, "rows": rows}
    (ROOT / "evidence" / "m2c" / "legacy_model_identity.json").write_text(json.dumps(out, indent=1), encoding="utf-8", newline="\n")
    print({k: v for k, v in out.items() if k != "rows"}, [r for r in rows if not r["legacy_identical"]][:2], rows[0])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
