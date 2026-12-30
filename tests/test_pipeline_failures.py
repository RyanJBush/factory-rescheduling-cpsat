"""Engineering failure vs ordinary fallback (independent review finding C), using injected fake solvers."""
import pytest

from frs.model import Instance
from frs.pipeline import reschedule

from handcrafted import CASES

C07 = CASES["c07_frozen_healthy_inprogress_interrupt_reassign"]


def _fake(status, assignment=None, objective=None, stability=None):
    def solver(ctx, d_max, **kw):
        return {"status": status, "objective": objective, "best_bound": None, "assignment": assignment,
                "solver_stability": stability, "solver_wall_time_s": 0.0, "params": {}}
    return solver


def _run(solver):
    return reschedule(Instance.from_dict(C07["instance"]), C07["original"], C07["outage"], solver=solver)


@pytest.mark.parametrize("status,failure", [("MODEL_INVALID", "model_invalid"),
                                            ("INFEASIBLE", "suspected_model_error_infeasible")])
def test_model_invalid_and_infeasible_are_engineering_failures(status, failure):
    r = _run(_fake(status))
    assert r["engineering_failure"] is True and r["engineering_failure_reason"] == failure
    assert r["suspected_model_error"] is True
    assert r["fallback_used"] and r["final"] == r["fallback_schedule"]  # operational continuity preserved
    assert r["final_admissible"] and r["final_validation"]["valid"]
    assert r["final_validation"]["metrics"]["stability"] <= r["d_max"]


def test_invalid_candidate_is_engineering_failure_not_success():
    # B2 on M2 at t=4 overlaps the frozen A1 [0,6) on M2; claims a better objective than the repair.
    r = _run(_fake("OPTIMAL", assignment={"B2": ("M2", 4)}, objective=1, stability=1))
    assert r["fallback_reason"] == "candidate_invalid"
    assert r["engineering_failure"] is True and r["engineering_failure_reason"] == "invalid_candidate"
    assert not r["candidate_validation"]["valid"]
    assert r["final"] == r["fallback_schedule"] and r["final_admissible"]


def test_time_limit_without_solution_is_ordinary_fallback():
    r = _run(_fake("UNKNOWN"))
    assert r["fallback_reason"] == "no_solution_unknown"
    assert r["engineering_failure"] is False and r["suspected_model_error"] is False
    assert r["final"] == r["fallback_schedule"] and r["final_admissible"]


def test_real_solver_on_c07_has_no_engineering_failure():
    from frs.solver import solve_reschedule
    m1 = reschedule(Instance.from_dict(C07["instance"]), C07["original"], C07["outage"], heuristics=("A",))
    assert m1["engineering_failure"] is False and m1["fallback_used"] is False  # CP-SAT beats the repair (5 -> 3)
    assert m1["final_validation"]["metrics"]["total_tardiness"] == 3
    r = _run(solve_reschedule)  # Baseline B already reaches 3, so CP-SAT does not strictly improve
    assert r["engineering_failure"] is False and r["fallback_reason"] == "not_improved" and r["best_heuristic"] == "B"
    assert r["final_validation"]["metrics"]["total_tardiness"] == 3


def test_override_parameter_removed():
    with pytest.raises(TypeError):
        reschedule(Instance.from_dict(C07["instance"]), C07["original"], C07["outage"], d_max_override=0)
