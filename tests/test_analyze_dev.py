"""Development analyzer: accounting, integrity and safe output. Synthetic scenarios only (tests.randcase, small
seeds; plan seeds from 980000000, outside every benchmark partition). No official scenario is generated."""
import csv
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

from frs.accounting import reschedule_accounting
from frs.devplan import DEV_DESIGN, STRESS_DESIGN, dev_scenarios
from frs.validator import validate_original
from randcase import random_case

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


an = _load("analyze_dev")
# case seed -> (h*, T_A, T_B, T_final); 4 jobs each. B is inadmissible in 5001 and 5005.
FACTS = {5000: ("B", 14, 11, 11), 5001: ("A", 13, 4, 3), 5005: ("A", 7, 6, 7), 5017: ("A", 12, 12, 12),
         5037: ("B", 18, 12, 8), 5044: ("A", 30, 30, 29)}
CASES = [*FACTS, *FACTS, 5000, 5001, 5005, 5017] + [5037, 5044, 5001, 5000]
PLAN = [(f"syn_{k + 1:02d}", *d, 980_000_000 + k, "dev" if k < 16 else "stress") for k, d in enumerate(DEV_DESIGN + STRESS_DESIGN)]
IDS = [p[0] for p in PLAN]
CLEAN = {"returncode": 0, "abort": None, "abort_level": None, "wall_s": 1.0, "sampling": {"n_samples": 3}}
PRIMARY = "paired_improvement_per_job_vs_best_admissible_heuristic"


def _scenario(k):
    name, size, flex, outage_level, due, seed, set_name = PLAN[k]
    inst, orig, outage = random_case(CASES[k], n_jobs=4, n_ops=2, n_machines=3, max_dur=6)
    return {"id": name, "set": set_name, "seed": seed, "due_profile": due, "original_objective": "lexicographic",
            "generator_config": {"size": size, "flexibility": flex, "outage_level": outage_level},
            "instance": inst, "original": orig, "outage": outage,
            "original_metrics": validate_original(inst, orig)["metrics"],
            "original_solve": {"status": "FEASIBLE", "deterministic_time": 1.2 if k == 3 else 2.0001, "deterministic_limit": 2.0,
                               "solver_wall_time_s": 10.01 if k == 3 else 5.0, "time_limit_s": 10.0}}


@pytest.fixture(scope="module")
def complete(tmp_path_factory):
    """A complete run written by the real evaluation worker on synthetic scenarios."""
    root = tmp_path_factory.mktemp("dev")
    inst, ev = root / "inst", root / "ev"
    inst.mkdir()
    (ev / "dev_generation").mkdir(parents=True)
    log = []
    for k in range(20):
        sc = _scenario(k)
        (inst / f"{sc['id']}.json").write_text(json.dumps(sc))
        log.append({"id": sc["id"], "ok": True, "orig_status": "FEASIBLE",
                    "orig_tardiness": sc["original_metrics"]["total_tardiness"], "outage": sc["outage"]})
    (inst / "generation_log.jsonl").write_text("\n".join(map(json.dumps, log)) + "\n")
    w = _load("dev_worker")
    w.dev_scenarios = lambda: iter(PLAN)
    assert w.evaluate(inst, ev / "dev_run") == 0
    for d in ("dev_generation", "dev_run"):
        (ev / d / "supervision.json").write_text(json.dumps(CLEAN))
    return root


class Run:
    def __init__(self, root):
        self.root, self.inst, self.ev = root, root / "inst", root / "ev"
        self.log, self.sums = self.inst / "generation_log.jsonl", self.ev / "dev_run" / "results.jsonl"

    def res(self, i):
        return self.ev / "dev_run" / "results" / f"{i}_result.json"

    def rows(self, path):
        return [json.loads(x) for x in path.read_text().splitlines()]

    def write_rows(self, path, rows):
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def edit_rows(self, path, i, fn):
        self.write_rows(path, [x for r in self.rows(path) for x in (fn(r) if r["id"] == i else [r])])

    def supervision(self, phase, **kw):
        (self.ev / phase / "supervision.json").write_text(json.dumps({**CLEAN, **kw}))

    def tamper(self, i, fn):
        """Edit a result consistently in the result file and the summary row, so only deep checks can notice."""
        d = json.loads(self.res(i).read_text())
        fn(d["result"], d["summary"])
        self.res(i).write_text(json.dumps(d))
        self.edit_rows(self.sums, i, lambda r: [d["summary"]])

    def fail_generation(self, i, error="RuntimeError('no original schedule found')"):
        (self.inst / f"{i}.json").unlink()
        self.edit_rows(self.log, i, lambda r: [{"id": i, "ok": False, "error": error}])
        self.res(i).unlink()
        self.edit_rows(self.sums, i, lambda r: [{"id": i, "missing_instance": True}])

    def truncate_evaluation(self, keep):
        for i in IDS[keep:]:
            self.res(i).unlink(missing_ok=True)
        self.write_rows(self.sums, self.rows(self.sums)[:keep])

    def analyze(self):
        """Run the CLI entry point; also asserts invariants that must hold for every input."""
        code = an.main(["--evidence-dir", str(self.ev), "--instances-dir", str(self.inst), "--out-dir", str(self.root / "out")], PLAN)
        out = json.loads((self.root / "out" / "dev_analysis.json").read_text(), parse_constant=lambda c: pytest.fail(c))
        with open(self.root / "out" / "dev_per_scenario.csv", newline="") as fh:
            table = list(csv.DictReader(fh))
        assert tuple(table[0]) == an.CSV_FIELDS and [r["id"] for r in table] == IDS
        for s, n in (("dev", 16), ("stress", 4)):
            a, fb = out[s]["accounting"], out[s]["fallback"]
            assert a["planned"] == n == sum(a["status_counts"].values())
            assert a["evaluation_attempted"] == a["evaluated_successfully"] + a["evaluation_failed"]
            assert out[s][PRIMARY]["n"] == a["evaluated_successfully"] == out[s]["n_observations"]
            assert fb["n"] == fb["no_fallback"] + sum(fb["reasons"].values()) and None not in fb["reasons"]
            by_h = out[s]["improvement_by_selected_heuristic"]
            assert by_h["A"]["n"] + by_h["B"]["n"] == out[s]["n_observations"]
        out["rec"] = {r["id"]: r for r in out["per_scenario"]}
        return code, out


@pytest.fixture
def run(complete, tmp_path):
    shutil.copytree(complete, tmp_path / "r")
    return Run(tmp_path / "r")


def _codes(out, i):
    return out["rec"][i]["integrity_issues"]


# ---- complete run ------------------------------------------------------------------------------------------
def test_default_plan_is_the_preregistered_one(tmp_path):
    out, recs = an.analyze(tmp_path / "none", tmp_path / "no_inst")
    assert [r["id"] for r in recs] == [s[0] for s in dev_scenarios()] and len(recs) == 20
    assert out["verdict"]["execution"] == "not_started" and out["verdict"]["evidence_completeness"] == "none"
    assert an.exit_code(out["verdict"]) == an.EXIT_INCOMPLETE


def test_complete_run_statistics_match_hand_calculation(run):
    code, out = run.analyze()
    assert code == 0 and out["integrity_issues"] == []
    assert {k: out["verdict"][k] for k in ("evidence_completeness", "validation_integrity", "execution")} == {
        "evidence_completeness": "complete", "validation_integrity": "pass_for_checked_results", "execution": "success"}
    for i, c in zip(IDS, CASES):
        r = out["rec"][i]
        assert (r["best_heuristic"], r["T_A"], r["T_B"], r["T_final"]) == FACTS[c]
    # dev improvements/job: 0, 2.5, 0, 0, 1, 0.25 (twice) then 0, 2.5, 0, 0: sum 10, SS about mean 14.625, sd = sqrt(0.975)
    d, half = out["dev"][PRIMARY], 2.131 * 0.975 ** 0.5 / 4
    assert (d["n"], d["mean"], d["complete"]) == (16, 0.625, True)
    assert d["ci95"] == pytest.approx([0.625 - half, 0.625 + half], abs=2e-6)
    assert out["stress"][PRIMARY]["mean"] == 0.9375 and out["stress"][PRIMARY]["t_critical"] == 3.182
    g = out["dev"]["improvement_by_selected_heuristic"]
    assert "EXPLORATORY" in g["label"]
    assert g["A"] == {"n": 11, "mean_improvement_per_job": round(8 / 11, 6), "median_improvement_per_job": 0.0,
                      "n_strict_improvement": 5, "n_tie": 6}
    assert g["B"] == {"n": 5, "mean_improvement_per_job": 0.4, "median_improvement_per_job": 0.0,
                      "n_strict_improvement": 2, "n_tie": 3}
    assert out["dev"]["fallback"] == {"n": 16, "no_fallback": 7, "fallback_used": 9, "reasons": {"not_improved": 9}}


def test_wall_capped_original_is_reported_but_kept(run):
    _, out = run.analyze()
    assert out["dev"]["original_solve_termination"] == {"confirmed_wall_cap": 1, "deterministic_limit": 15}
    r = out["rec"]["syn_04"]
    assert r["in_primary_statistics"] and r["original_solve"]["regeneration_may_differ"] and r["orig_wall_s"] == 10.01


# ---- missing and partial evidence --------------------------------------------------------------------------
def test_one_missing_scenario_is_never_silently_dropped(run):
    i = "syn_02"
    (run.inst / f"{i}.json").unlink()
    run.edit_rows(run.log, i, lambda r: [])
    run.res(i).unlink()
    run.edit_rows(run.sums, i, lambda r: [])
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE and out["rec"][i]["status"] == "missing_evidence"
    p = out["dev"][PRIMARY]
    assert (p["n"], p["n_planned"], p["complete"]) == (15, 16, False)
    assert p["ci95"] is not None and p["t_critical"] == 2.145 and p["mean"] == 0.5  # (10 - 2.5) / 15, not / 16
    assert out["dev"]["accounting"]["missing_or_unaccounted"] == 1 and out["verdict"]["execution"] == "incomplete"


def test_documented_generation_failure_keeps_reason_and_denominator(run):
    run.fail_generation("syn_01", "RuntimeError('boom')")
    code, out = run.analyze()
    a = out["dev"]["accounting"]
    assert code == an.EXIT_WITH_FAILURES and out["verdict"]["evidence_completeness"] == "complete"
    assert out["verdict"]["execution"] == "completed_with_failures"
    assert out["rec"]["syn_01"]["status"] == "generation_failed" and "boom" in out["rec"]["syn_01"]["status_reason"]
    assert (a["planned"], a["generated"], a["generation_failed"], a["evaluated_successfully"]) == (16, 15, 1, 15)
    assert out["dev"][PRIMARY]["mean"] == round(10 / 15, 6)


def test_generated_scenario_without_any_evaluation_record(run):
    run.res("syn_18").unlink()
    run.edit_rows(run.sums, "syn_18", lambda r: [])
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE and out["rec"]["syn_18"]["status"] == "missing_evidence"
    assert out["rec"]["syn_18"]["generation_status"] == "generated"
    assert out["stress"][PRIMARY]["n"] == 3 and out["dev"][PRIMARY]["complete"]


@pytest.mark.parametrize("which", ["result_missing", "summary_missing", "result_truncated"])
def test_half_written_evaluation_evidence(run, which):
    i = "syn_05"
    if which == "result_missing":
        run.res(i).unlink()
    elif which == "summary_missing":
        run.edit_rows(run.sums, i, lambda r: [])
    else:
        run.res(i).write_text(run.res(i).read_text()[:500])
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE and out["rec"][i]["status"] == "incomplete_evaluation_evidence"
    assert out["dev"]["accounting"]["evaluation_failed"] == 1


def test_no_results_at_all(run):
    run.truncate_evaluation(0)
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE and out["dev"][PRIMARY]["estimability"] == "not_estimable"
    assert out["dev"][PRIMARY]["mean"] is None and out["verdict"]["validation_integrity"] == "not_assessed"
    assert out["dev"]["accounting"]["missing_or_unaccounted"] == 16
    assert out["dev"]["improvement_by_selected_heuristic"]["A"] == {
        "n": 0, "mean_improvement_per_job": None, "median_improvement_per_job": None, "n_strict_improvement": 0, "n_tie": 0}


def test_evaluation_never_started_differs_from_missing(run):
    shutil.rmtree(run.ev / "dev_run")
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE and {r["status"] for r in out["per_scenario"]} == {"evaluation_not_started"}
    assert out["dev"]["accounting"]["generated"] == 16 and out["dev"]["accounting"]["missing_or_unaccounted"] == 0


@pytest.mark.parametrize("sup,state", [({"returncode": -9, "abort": "available RAM low", "abort_level": "hard"}, "aborted"),
                                       ({"returncode": 1}, "failed"), (None, "interrupted")])
def test_partial_evaluation(run, sup, state):
    run.truncate_evaluation(6)
    if sup is None:
        (run.ev / "dev_run" / "supervision.json").unlink()
    else:
        run.supervision("dev_run", **sup)
    (run.ev / "dev_run" / "worker_stdout.log").write_text("Traceback\nValueError: example\n")
    code, out = run.analyze()
    st = [r["status"] for r in out["per_scenario"]]
    assert code == an.EXIT_INCOMPLETE and out["phases"]["evaluation"]["state"] == state
    assert st == ["evaluated_valid"] * 6 + ["evaluation_interrupted"] + ["evaluation_not_reached"] * 13
    a = out["dev"]["accounting"]
    assert (a["evaluation_attempted"], a["evaluation_attempted_of_which_inferred"], a["evaluation_failed"]) == (7, 1, 1)
    assert out["stress"][PRIMARY]["n"] == 0 and out["dev"][PRIMARY]["n"] == 6
    if state == "failed":
        assert "ValueError: example" in out["phases"]["evaluation"]["reason"]


def test_in_flight_inference_skips_a_scenario_that_was_never_generated(run):
    run.fail_generation("syn_07")
    run.truncate_evaluation(6)
    run.supervision("dev_run", returncode=-9, abort="x")
    _, out = run.analyze()
    assert [out["rec"][i]["status"] for i in ("syn_07", "syn_08", "syn_09")] == [
        "generation_failed", "evaluation_interrupted", "evaluation_not_reached"]


def test_aborted_generation(run):
    shutil.rmtree(run.ev / "dev_run")
    for i in IDS[4:]:
        (run.inst / f"{i}.json").unlink()
    run.write_rows(run.log, run.rows(run.log)[:4])
    run.supervision("dev_generation", returncode=-9, abort="supervisory timeout")
    code, out = run.analyze()
    assert code == an.EXIT_INCOMPLETE
    assert [r["status"] for r in out["per_scenario"]] == ["evaluation_not_started"] * 4 + ["generation_interrupted"] + ["generation_not_reached"] * 15


# ---- contradictory evidence --------------------------------------------------------------------------------
def test_duplicate_and_unexpected_ids(run):
    rows = run.rows(run.sums)
    run.write_rows(run.sums, rows + [rows[0], {**rows[1], "id": "intruder"}])
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and out["verdict"]["validation_integrity"] == "fail"
    assert "duplicate_evaluation_record" in _codes(out, "syn_01") and not out["rec"]["syn_01"]["in_primary_statistics"]
    assert any(x["code"] == "unexpected_id" and "intruder" in x["detail"] for x in out["integrity_issues"])


def test_summary_contradicting_result_file(run):
    run.edit_rows(run.sums, "syn_02", lambda r: [{**r, "final_total_tardiness": 0}])
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and out["rec"]["syn_02"]["status"] == "integrity_failure"
    assert {"summary_row_differs_from_result_file", "recorded_final_metrics_mismatch"} <= set(_codes(out, "syn_02"))
    assert out["dev"][PRIMARY]["n"] == 15


def test_logged_failure_with_existing_scenario_file(run):
    run.edit_rows(run.log, "syn_03", lambda r: [{"id": "syn_03", "ok": False, "error": "x"}])
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and "contradictory_generation_record" in _codes(out, "syn_03")
    assert not out["rec"]["syn_03"]["in_primary_statistics"]


def test_scenario_metadata_must_match_the_plan(run):
    f = run.inst / "syn_01.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "seed": 1}))
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and "scenario_metadata_mismatch" in _codes(out, "syn_01")


# ---- schedule integrity ------------------------------------------------------------------------------------
def _invalid_final(r, s):
    r["final"]["executions"][-1]["machine"] = "M99"


def _over_budget(r, s):  # case 5001: B is valid but uses D = 35 > 18
    r["final"] = r["baselines"]["B"]["schedule"]


def _wrong_h(r, s):  # case 5001: B is inadmissible, so h* must be A
    r["best_heuristic"] = s["best_heuristic"] = "B"


def _worse_final(r, s):  # case 5037: A (T = 18) is within budget but worse than h* = B (T = 12)
    r["final"] = r["baselines"]["A"]["schedule"]


@pytest.mark.parametrize("i,fn,code_name", [
    ("syn_02", _invalid_final, "final_schedule_invalid"), ("syn_02", _over_budget, "final_exceeds_disruption_budget"),
    ("syn_02", _wrong_h, "best_heuristic_mismatch"), ("syn_05", _worse_final, "final_worse_than_best_heuristic")])
def test_bad_observation_is_an_integrity_failure_and_excluded(run, i, fn, code_name):
    run.tamper(i, fn)
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and code_name in _codes(out, i)
    assert out["rec"][i]["status"] == "integrity_failure" and out["dev"][PRIMARY]["n"] == 15
    if fn is _invalid_final:
        assert out["rec"][i]["invalid_schedules"] == ["final"] and out["dev"]["accounting"]["scenarios_with_invalid_schedule"] == 1


def _refresh_accounting(r, s):
    """Keep the M2C accounting record in step with an edited, internally consistent solver record."""
    if r["candidate"] is None:
        r["solver"].update(raw_objective_value=None, raw_best_bound=None, solver_job_tardiness=None)
    else:
        r["solver"]["raw_best_bound"] = float(r["solver"]["best_bound"])
    old = r["objective_accounting"]
    none = r["candidate"] is None
    r["objective_accounting"] = reschedule_accounting(
        {**r["solver"], "assignment": None if none else {}}, None if none else old["recomputed_total_tardiness"],
        schedule_feasible=None if none else True, expected=None if none else r["solver"]["solver_job_tardiness"], claim=old["objective_claim"])


def _set_no_incumbent(status, engineering):
    def fn(r, s):
        r["solver"].update(status=status, objective=None, best_bound=None)
        r.update(candidate=None, candidate_validation=None, final=r["fallback_schedule"], final_source=r["best_heuristic"],
                 fallback_used=True, fallback_reason="no_solution_" + status.lower(),
                 engineering_failure=engineering is not None, engineering_failure_reason=engineering)
        h = r["baselines"][r["best_heuristic"]]
        s.update(solver_status=status, solver_objective=None, solver_best_bound=None, final_total_tardiness=h["total_tardiness"],
                 final_stability=h["stability"], final_moved=h["moved"], final_reassigned=h["reassigned"],
                 **{k: r[k] for k in ("final_source", "fallback_used", "fallback_reason", "engineering_failure", "engineering_failure_reason")})
        _refresh_accounting(r, s)
    return fn


def test_engineering_failure_stays_visible_behind_a_feasible_fallback(run):
    run.tamper("syn_02", _set_no_incumbent("MODEL_INVALID", "model_invalid"))
    code, out = run.analyze()
    assert code == an.EXIT_WITH_FAILURES and out["integrity_issues"] == []
    assert out["dev"]["engineering_failure_reasons_all_evaluated"] == {"model_invalid": 1}
    assert out["dev"]["engineering_failure_ids_inside_statistics"] == ["syn_02"]
    assert out["dev"]["fallback"]["reasons"] == {"no_solution_model_invalid": 1, "not_improved": 9}
    assert out["dev"]["solver_incumbent_relative_gap"]["status_counts"]["no_incumbent_model_invalid"] == 1


def test_recorded_invalid_baseline_b_is_an_engineering_failure_not_an_evidence_failure(run):
    def fn(r, s):  # syn_02: h* is A anyway; B becomes invalid and the pipeline records exactly that
        b = r["baselines"]["B"]
        b["schedule"]["executions"][-1]["machine"] = "M99"
        b.update(valid=False, admissible=False)
        for x in (r, s):
            x.update(engineering_failure=True, engineering_failure_reason="baseline_b_invalid")
    run.tamper("syn_02", fn)
    code, out = run.analyze()
    assert code == an.EXIT_WITH_FAILURES and out["rec"]["syn_02"]["invalid_schedules"] == ["B"]
    assert out["dev"]["engineering_failure_reasons_all_evaluated"] == {"baseline_b_invalid": 1}
    assert out["rec"]["syn_02"]["T_B"] is None and out["dev"][PRIMARY]["n"] == 16


def test_ordinary_timeout_is_not_an_engineering_failure(run):
    run.tamper("syn_02", _set_no_incumbent("UNKNOWN", None))
    code, out = run.analyze()
    assert code == 0 and out["dev"]["fallback"]["reasons"]["no_solution_unknown"] == 1
    assert out["rec"]["syn_02"]["solver_relative_gap"] is None


def test_hidden_engineering_failure_is_an_integrity_failure(run):
    run.tamper("syn_02", _set_no_incumbent("INFEASIBLE", None))
    code, out = run.analyze()
    assert code == an.EXIT_INTEGRITY and "engineering_record_inconsistent" in _codes(out, "syn_02")


def test_feasible_gap_describes_the_incumbent(run):
    def fn(r, s):  # syn_05: incumbent T = 8 with an unproven bound of 6
        r["solver"].update(status="FEASIBLE", best_bound=6)
        s.update(solver_status="FEASIBLE", solver_best_bound=6)
        _refresh_accounting(r, s)
    run.tamper("syn_05", fn)
    code, out = run.analyze()
    g = out["dev"]["solver_incumbent_relative_gap"]
    assert code == 0 and out["rec"]["syn_05"]["solver_relative_gap"] == 0.25
    assert (g["n_unproven_with_gap"], g["max"], g["status_counts"]) == (1, 0.25, {"gap_available": 1, "proven_optimal": 15})


# ---- owner preflight ---------------------------------------------------------------------------------------
@pytest.fixture
def preflight(tmp_path, monkeypatch):
    pf = _load("dev_preflight")
    for k, v in (("EV", tmp_path / "ev"), ("INST", tmp_path / "inst"), ("RUN", tmp_path / "ev" / "dev_run")):
        monkeypatch.setattr(pf.run_dev, k, v)
    ram = {"gib": 3.0}
    monkeypatch.setattr(pf, "snapshot", lambda p: {"available_ram_bytes": int(ram["gib"] * 2 ** 30), "free_disk_bytes": 2 ** 40,
                                                   "available_ram_gib": ram["gib"], "free_disk_gib": 1024})
    return pf, tmp_path, ram


def test_preflight_uses_the_unchanged_gate_and_writes_nothing(preflight):
    pf, tmp, ram = preflight
    assert pf.main("generate") == 0
    ram["gib"] = 2.999
    assert pf.main("generate") == 2 and pf.main("evaluate") == 5 and list(tmp.iterdir()) == []


def test_preflight_blocks_reruns_and_incomplete_generation(preflight):
    pf, tmp, _ = preflight
    (tmp / "inst").mkdir()
    (tmp / "ev" / "dev_generation").mkdir(parents=True)
    (tmp / "ev" / "dev_generation" / "supervision.json").write_text(json.dumps(CLEAN))
    rows = [{"id": s[0], "ok": k != 4} for k, s in enumerate(dev_scenarios())]
    log = tmp / "inst" / "generation_log.jsonl"
    log.write_text("\n".join(map(json.dumps, rows[:-1])))
    assert pf.main("generate") == 3 and pf.main("evaluate") == 5
    log.write_text("\n".join(map(json.dumps, rows)))
    assert pf.main("evaluate") == 0  # a documented generation failure does not block evaluation (pre-registered)
    (tmp / "ev" / "dev_run").mkdir()
    assert pf.main("evaluate") == 3
