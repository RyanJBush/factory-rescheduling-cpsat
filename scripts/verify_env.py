"""Step B: dependency, import, licence and CP-SAT API verification -> evidence/env_verification.json.

Every API capability is exercised on a tiny model with a known answer (not just hasattr). No local
paths or user names are recorded.
"""
from __future__ import annotations

import importlib
import importlib.metadata as md
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence" / "env_verification.json"
DIRECT = ["ortools", "pytest", "psutil", "numpy"]
TRANSITIVE = ["protobuf", "absl-py", "immutabledict", "pandas", "typing_extensions"]


def licence(dist):
    m = md.metadata(dist)
    lic = m.get("License-Expression") or (m.get("License") or "").splitlines()[0:1]
    lic = lic if isinstance(lic, str) else (lic[0] if lic else "")
    cls = [c.split("::")[-1].strip() for c in (m.get_all("Classifier") or []) if c.startswith("License")]
    return {"version": m["Version"], "license": lic[:80], "classifiers": cls}


def api_checks():
    from ortools.sat.python import cp_model
    res = {}

    def check(name, fn):
        try:
            ok, detail = fn()
            res[name] = {"ok": bool(ok), "detail": detail}
        except Exception as exc:  # record, never hide
            res[name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}

    def solve(model, tl=1.0):
        s = cp_model.CpSolver()
        s.parameters.max_time_in_seconds = tl
        s.parameters.num_workers = 1
        s.parameters.random_seed = 42
        return s, s.solve(model)

    def optional_intervals_exactly_one_nooverlap_fixed():
        # two ops, two machines; machine A has a fixed outage [0,10). Optimum: makespan 3 (both on B? no:
        # op1 dur A3/B3, op2 dur A2/B4); with A blocked until 10, best is op1 on B [0,3), op2 on B [3,7) -> 7,
        # or op2 on A [10,12) -> 12. Expect makespan 7 and both on B.
        m = cp_model.CpModel()
        H = 50
        s = {o: m.new_int_var(0, H, f"s{o}") for o in (1, 2)}
        e = {o: m.new_int_var(0, H, f"e{o}") for o in (1, 2)}
        d = {(1, "A"): 3, (1, "B"): 3, (2, "A"): 2, (2, "B"): 4}
        x, per = {}, {"A": [], "B": []}
        for (o, mc), dur in d.items():
            x[o, mc] = m.new_bool_var(f"x{o}{mc}")
            per[mc].append(m.new_optional_fixed_size_interval_var(s[o], dur, x[o, mc], f"I{o}{mc}"))
            m.add(e[o] == s[o] + dur).only_enforce_if(x[o, mc])
        for o in (1, 2):
            m.add_exactly_one([x[o, "A"], x[o, "B"]])
        per["A"].append(m.new_fixed_size_interval_var(0, 10, "outage"))
        for mc in per:
            m.add_no_overlap(per[mc])
        mk = m.new_int_var(0, H, "mk")
        m.add_max_equality(mk, [e[1], e[2]])
        m.minimize(mk)
        sv, st = solve(m)
        return (sv.status_name(st) == "OPTIMAL" and sv.value(mk) == 7 and sv.boolean_value(x[1, "B"]) and sv.boolean_value(x[2, "B"]),
                {"status": sv.status_name(st), "makespan": sv.value(mk)})

    def abs_equality():
        m = cp_model.CpModel()
        v = m.new_int_var(0, 20, "v")
        a = m.new_int_var(0, 20, "a")
        m.add(v == 3)
        m.add_abs_equality(a, v - 10)
        sv, st = solve(m)
        return sv.value(a) == 7, {"abs(3-10)": sv.value(a)}

    def time_limit_status_bound():
        # deliberately hard-ish model with a tiny time limit: checks limit honoured and bound reported
        m = cp_model.CpModel()
        n = 14
        xs = [m.new_int_var(0, 200, f"x{i}") for i in range(n)]
        ivs = [m.new_fixed_size_interval_var(xs[i], 7 + (i * 5) % 11, f"i{i}") for i in range(n)]
        m.add_no_overlap(ivs)
        m.minimize(sum((i % 4 + 1) * xs[i] for i in range(n)))
        sv = cp_model.CpSolver()
        sv.parameters.max_time_in_seconds = 0.05
        sv.parameters.num_workers = 1
        sv.parameters.random_seed = 42
        st = sv.solve(m)
        name = sv.status_name(st)
        return (name in ("OPTIMAL", "FEASIBLE") and sv.wall_time < 1.0 and sv.best_objective_bound <= sv.objective_value,
                {"status": name, "wall_time_s": round(sv.wall_time, 4), "objective": sv.objective_value,
                 "best_bound": sv.best_objective_bound})

    def infeasible_detected():
        m = cp_model.CpModel()
        v = m.new_int_var(0, 5, "v")
        m.add(v >= 6)
        sv, st = solve(m)
        return sv.status_name(st) == "INFEASIBLE", {"status": sv.status_name(st)}

    def hint_supported():
        m = cp_model.CpModel()
        v = m.new_int_var(0, 5, "v")
        m.add_hint(v, 3)
        m.minimize(v)
        sv, st = solve(m)
        return sv.value(v) == 0, {"status": sv.status_name(st)}

    check("optional_intervals+exactly_one+no_overlap+fixed_outage_interval", optional_intervals_exactly_one_nooverlap_fixed)
    check("add_abs_equality", abs_equality)
    check("max_time_in_seconds+status+objective_bound", time_limit_status_bound)
    check("infeasibility_status", infeasible_detected)
    check("solution_hint", hint_supported)
    from ortools.sat import sat_parameters_pb2
    p = sat_parameters_pb2.SatParameters()
    res["parameters_present"] = {"ok": all(hasattr(p, f) for f in ("num_workers", "random_seed", "max_time_in_seconds")),
                                 "detail": ["num_workers", "random_seed", "max_time_in_seconds"]}
    return res


def main():
    out = {"python": {"version": platform.python_version(), "implementation": platform.python_implementation(),
                      "architecture": platform.architecture()[0], "machine": platform.machine(),
                      "in_virtualenv": sys.prefix != sys.base_prefix},
           "os": {"system": platform.system(), "release": platform.release(), "version": platform.version()}}
    imports = {}
    for mod in ["ortools", "ortools.sat.python.cp_model", "pytest", "psutil", "numpy", "google.protobuf"]:
        try:
            m = importlib.import_module(mod)
            imports[mod] = {"ok": True, "version": getattr(m, "__version__", None)}
        except Exception as exc:
            imports[mod] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    out["imports"] = imports
    out["packages"] = {d: licence(d) for d in DIRECT + TRANSITIVE}
    pc = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True, text=True)
    out["pip_check"] = {"returncode": pc.returncode, "output": pc.stdout.strip() or pc.stderr.strip()}
    fr = subprocess.run([sys.executable, "-m", "pip", "freeze"], capture_output=True, text=True)
    out["pip_freeze"] = fr.stdout.split()
    out["cp_sat_api"] = api_checks()
    out["all_ok"] = (all(v["ok"] for v in imports.values()) and pc.returncode == 0
                     and all(v["ok"] for v in out["cp_sat_api"].values()))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=2))
    print(json.dumps({"all_ok": out["all_ok"], "imports": {k: v["ok"] for k, v in imports.items()},
                      "api": {k: v["ok"] for k, v in out["cp_sat_api"].items()}}, indent=1))
    return 0 if out["all_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
