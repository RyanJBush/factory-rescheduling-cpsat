"""Deliberately invalid schedules must be rejected with a specific error code (checklist #12)."""
import copy

import pytest

from frs.model import Instance
from frs.outage import classify
from frs.repair import right_shift
from frs.validator import validate_original, validate_revised

from handcrafted import CASES


def _base(name):
    c = CASES[name]
    rev = right_shift(classify(Instance.from_dict(c["instance"]), c["original"], c["outage"]))
    assert validate_revised(c["instance"], c["original"], c["outage"], rev)["valid"]
    return c, rev


def _ex(rev, op):
    return next(e for e in rev["executions"] if e["op"] == op)


def _codes(c, rev, **kw):
    v = validate_revised(c["instance"], c["original"], c["outage"], rev, **kw)
    assert not v["valid"]
    return {e["code"] for e in v["errors"]}


def mut_missing(rev):
    rev["executions"] = [e for e in rev["executions"] if e["op"] != "A2"]


def mut_duplicate(rev):
    rev["executions"].append(dict(_ex(rev, "A2")))


def mut_ineligible(rev):
    e = _ex(rev, "A2"); e["machine"] = "M1"  # A2 is M2-only


def mut_duration(rev):
    _ex(rev, "A2")["end"] += 1


def mut_resumable_restart(rev):
    e = _ex(rev, "A1"); e["end"] = e["start"] + 2  # resumes remaining 2 of 4 minutes: not allowed


def mut_precedence(rev):
    e = _ex(rev, "A2"); e["start"], e["end"] = 8, 11  # starts before A1 ends at 10


def mut_bad_timestamp(rev):
    _ex(rev, "A2")["start"] = 10.5


def mut_negative(rev):
    e = _ex(rev, "A2"); e["start"], e["end"] = -3, 0


def mut_downtime(rev):
    e = _ex(rev, "A1"); e["start"], e["end"] = 5, 9  # overlaps [2,6) on M1


def mut_restart_before_outage(rev):
    e = _ex(rev, "A1"); e["start"], e["end"] = 0, 4  # pretends the interrupted op was never interrupted


def mut_missing_fragment(rev):
    rev["fragments"] = []


def mut_fragment_wrong(rev):
    rev["fragments"][0]["end"] = 3


def mut_fragment_unexpected(rev):
    rev["fragments"].append({"op": "A2", "machine": "M2", "start": 4, "end": 5})


C03_MUTATIONS = [
    (mut_missing, "MISSING_OP"), (mut_duplicate, "DUPLICATE_OP"), (mut_ineligible, "INELIGIBLE_MACHINE"),
    (mut_duration, "BAD_DURATION"), (mut_resumable_restart, "BAD_DURATION"), (mut_precedence, "PRECEDENCE"),
    (mut_bad_timestamp, "BAD_TIMESTAMP"), (mut_negative, "BAD_TIMESTAMP"), (mut_downtime, "DOWNTIME_OVERLAP"),
    (mut_restart_before_outage, "INTERRUPTED_NOT_RESTARTED"), (mut_missing_fragment, "FRAGMENT_MISSING"),
    (mut_fragment_wrong, "FRAGMENT_MISMATCH"), (mut_fragment_unexpected, "FRAGMENT_UNEXPECTED"),
]


@pytest.mark.parametrize("mutate,code", C03_MUTATIONS, ids=[m.__name__ for m, _ in C03_MUTATIONS])
def test_c03_mutations_rejected(mutate, code):
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    rev = copy.deepcopy(rev)
    mutate(rev)
    assert code in _codes(c, rev)


def test_frozen_modified_rejected():
    c, rev = _base("c07_frozen_healthy_inprogress_interrupt_reassign")
    e = _ex(rev, "A1"); e["start"], e["end"] = 1, 7
    assert "FROZEN_MODIFIED" in _codes(c, rev)


def test_completed_modified_rejected():
    c, rev = _base("c07_frozen_healthy_inprogress_interrupt_reassign")
    e = _ex(rev, "B1"); e["start"], e["end"] = 1, 4
    assert "COMPLETED_MODIFIED" in _codes(c, rev)


def test_machine_overlap_rejected():
    c, rev = _base("c07_frozen_healthy_inprogress_interrupt_reassign")
    e = _ex(rev, "B2"); e["machine"], e["start"], e["end"] = "M2", 5, 9  # overlaps frozen A1 [0,6) on M2
    assert "MACHINE_OVERLAP" in _codes(c, rev)


def test_unstarted_before_outage_rejected():
    c, rev = _base("c05_start_exactly_at_outage_reassign")
    e = _ex(rev, "B1"); e["machine"], e["start"], e["end"] = "M2", 2, 8
    assert "START_BEFORE_OUTAGE" in _codes(c, rev)


def test_downtime_boundary_one_minute_early_rejected():
    c, rev = _base("c06_start_exactly_at_recovery")
    e = _ex(rev, "B1"); e["start"], e["end"] = 6, 8
    assert "DOWNTIME_OVERLAP" in _codes(c, rev)


def test_objective_and_stability_claims_checked():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    codes = _codes(c, rev, claimed={"total_tardiness": 5, "stability": 11})
    assert {"OBJECTIVE_MISMATCH", "STABILITY_MISMATCH"} <= codes


def test_stability_budget_enforced():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    assert "STABILITY_BUDGET_EXCEEDED" in _codes(c, rev, d_max=11)


def test_status_label_checked():
    c, rev = _base("c07_frozen_healthy_inprogress_interrupt_reassign")
    _ex(rev, "A1")["status"] = "rescheduled"
    assert "STATUS_MISMATCH" in _codes(c, rev)


def test_unknown_outage_machine_rejected():
    """Regression (independent review finding A): an outage on a nonexistent machine was accepted."""
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    v = validate_revised(c["instance"], c["original"], {**c["outage"], "machine": "M9"}, rev)
    assert not v["valid"] and {e["code"] for e in v["errors"]} == {"BAD_OUTAGE"}


def test_outage_with_end_not_after_start_rejected():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    v = validate_revised(c["instance"], c["original"], {**c["outage"], "end": c["outage"]["start"]}, rev)
    assert "BAD_OUTAGE" in {e["code"] for e in v["errors"]}


@pytest.mark.parametrize("start", ["0", 0.0, True, None], ids=["string", "float", "bool", "missing"])
def test_malformed_fragment_timestamp_rejected_cleanly(start):
    """Regression (finding B): a string start raised TypeError; float timestamps compared equal and passed."""
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    rev["fragments"][0]["start"] = start
    if start == 0.0 and not isinstance(start, bool):
        rev["fragments"][0]["end"] = 2.0
    codes = _codes(c, rev)  # must not raise
    assert "FRAGMENT_MALFORMED" in codes
    assert "FRAGMENT_MISSING" in codes  # the malformed fragment does not count as the required record


def test_fragment_on_unknown_machine_rejected():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    rev["fragments"][0]["machine"] = "M9"
    assert "FRAGMENT_MALFORMED" in _codes(c, rev)


def test_missing_status_rejected():
    """Finding B (schema): status is part of the documented artifact format and is now required."""
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    del _ex(rev, "A2")["status"]
    assert "STATUS_MISSING" in _codes(c, rev)


def test_unknown_operation_rejected():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    rev["executions"].append({"op": "ZZ", "machine": "M2", "start": 20, "end": 23, "status": "rescheduled"})
    assert "UNKNOWN_OP" in _codes(c, rev)


def test_duplicate_fragment_rejected():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    rev["fragments"].append(dict(rev["fragments"][0]))
    assert "FRAGMENT_DUPLICATE" in _codes(c, rev)


def test_revised_validation_rejects_invalid_original():
    c, rev = _base("c03_interrupt_no_alternative_downstream")
    bad = copy.deepcopy(c["original"])
    bad["assignments"][1]["start"], bad["assignments"][1]["end"] = 2, 5  # A2 before A1 ends
    v = validate_revised(c["instance"], bad, c["outage"], rev)
    assert not v["valid"] and v["errors"][0]["code"] == "ORIGINAL_INVALID"


def test_every_validator_code_has_a_dedicated_assertion():
    """Coverage accounting: every error code the validator can emit is asserted somewhere in this file."""
    import re
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src" / "frs" / "validator.py"
    emitted = set(re.findall(r'Issue\("([A-Z_]+)"', src.read_text())) | set(re.findall(r'"code": "([A-Z_]+)"', src.read_text()))
    body = Path(__file__).read_text()
    asserted = set(re.findall(r'"([A-Z][A-Z_]{4,})"', body.split("def test_every_validator_code")[0]))
    missing = emitted - asserted
    assert not missing, f"validator codes without a rejection test: {sorted(missing)}"
    assert len(emitted) == 25


def test_invalid_original_rejected():
    c = CASES["c01_no_outage_zero_tardiness"]
    bad = copy.deepcopy(c["original"])
    bad["assignments"][3]["start"], bad["assignments"][3]["end"] = 2, 5  # B2 on M1 overlaps A1 and precedes B1's end
    codes = {e["code"] for e in validate_original(c["instance"], bad)["errors"]}
    assert {"MACHINE_OVERLAP", "PRECEDENCE"} <= codes
