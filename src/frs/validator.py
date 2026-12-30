"""Independent schedule validator.

Deliberately self-contained: it imports nothing from the rest of ``frs`` and works on the raw
JSON-compatible artifacts. It re-derives the outage classification and all metrics itself and
never trusts a solver status. Every problem is reported as an ``Issue(code, message)``.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass


@dataclass(frozen=True)
class Issue:
    code: str
    message: str

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return f"{self.code}: {self.message}"


def _is_int(x) -> bool:
    return isinstance(x, int) and not isinstance(x, bool)


def _ops(instance: dict):
    """Yield (job_id, due, index, op_id, durations)."""
    for j in instance["jobs"]:
        for k, o in enumerate(j["ops"]):
            yield j["id"], j["due"], k, o["id"], o["durations"]


def _check_entries(instance: dict, entries: list, label: str) -> tuple[list, dict]:
    """Coverage, eligibility, duration and timestamp checks. Returns (issues, op -> entry)."""
    issues, by_op = [], {}
    dur = {op: d for _, _, _, op, d in _ops(instance)}
    for e in entries:
        op = e.get("op")
        if op not in dur:
            issues.append(Issue("UNKNOWN_OP", f"{label}: unknown operation {op!r}"))
            continue
        if op in by_op:
            issues.append(Issue("DUPLICATE_OP", f"{label}: operation {op} appears more than once"))
            continue
        by_op[op] = e
        s, t, m = e.get("start"), e.get("end"), e.get("machine")
        if not (_is_int(s) and _is_int(t)) or s < 0:
            issues.append(Issue("BAD_TIMESTAMP", f"{label}: {op} has invalid timestamps start={s!r} end={t!r}"))
            continue
        if m not in dur[op]:
            issues.append(Issue("INELIGIBLE_MACHINE", f"{label}: {op} assigned to ineligible machine {m!r}"))
            continue
        if t - s != dur[op][m]:
            issues.append(Issue("BAD_DURATION", f"{label}: {op} on {m} lasts {t - s}, required {dur[op][m]}"))
    for op in dur:
        if op not in by_op:
            issues.append(Issue("MISSING_OP", f"{label}: operation {op} missing"))
    return issues, by_op


def _check_overlap(intervals: list, label: str) -> list:
    """intervals: (machine, start, end, tag). Half-open [start, end)."""
    issues, per = [], defaultdict(list)
    for m, s, t, tag in intervals:
        per[m].append((s, t, tag))
    for m, lst in per.items():
        lst.sort()
        for (s1, t1, a), (s2, t2, b) in zip(lst, lst[1:]):
            if s2 < t1:
                issues.append(Issue("MACHINE_OVERLAP", f"{label}: {a} [{s1},{t1}) overlaps {b} [{s2},{t2}) on {m}"))
    return issues


def _check_precedence(instance: dict, by_op: dict, label: str) -> list:
    issues = []
    for j in instance["jobs"]:
        for prev, nxt in zip(j["ops"], j["ops"][1:]):
            a, b = by_op.get(prev["id"]), by_op.get(nxt["id"])
            if a and b and _is_int(a.get("end")) and _is_int(b.get("start")) and b["start"] < a["end"]:
                issues.append(Issue("PRECEDENCE", f"{label}: {nxt['id']} starts at {b['start']} before {prev['id']} ends at {a['end']}"))
    return issues


def recompute_tardiness(instance: dict, by_op: dict) -> int:
    total = 0
    for j in instance["jobs"]:
        c = by_op[j["ops"][-1]["id"]]["end"]
        total += max(0, c - j["due"])
    return total


def validate_original(instance: dict, original: dict) -> dict:
    """Feasibility of a no-outage schedule."""
    entries = original["assignments"]
    issues, by_op = _check_entries(instance, entries, "original")
    if not issues:
        issues += _check_overlap([(e["machine"], e["start"], e["end"], e["op"]) for e in entries], "original")
        issues += _check_precedence(instance, by_op, "original")
    metrics = {}
    if not issues:
        tt = recompute_tardiness(instance, by_op)
        metrics = {"total_tardiness": tt, "average_tardiness": tt / len(instance["jobs"]),
                   "makespan": max(e["end"] for e in entries)}
    return {"valid": not issues, "errors": [i.__dict__ for i in issues], "metrics": metrics}


def validate_revised(instance: dict, original: dict, outage: dict, revised: dict,
                     claimed: dict | None = None, d_max: int | None = None) -> dict:
    """Validate a post-outage schedule against the original schedule and the outage policy.

    claimed: optional {"total_tardiness": int, "stability": int} reported by the producer.
    d_max:   optional stability budget to enforce.
    """
    issues: list[Issue] = []
    base = validate_original(instance, original)
    if not base["valid"]:
        return {"valid": False, "errors": [{"code": "ORIGINAL_INVALID", "message": "original schedule infeasible"}] + base["errors"],
                "metrics": {}}
    fm, t_o, t_r = outage.get("machine"), outage.get("start"), outage.get("end")
    if not (_is_int(t_o) and _is_int(t_r) and 0 <= t_o < t_r):
        return {"valid": False, "errors": [{"code": "BAD_OUTAGE", "message": f"invalid outage times {outage}"}], "metrics": {}}
    if fm not in instance["machines"]:
        return {"valid": False, "errors": [{"code": "BAD_OUTAGE", "message": f"outage machine {fm!r} is not an instance machine"}],
                "metrics": {}}
    orig = {a["op"]: a for a in original["assignments"]}

    # Independent re-derivation of the outage classification.
    cls = {}
    for op, a in orig.items():
        if a["end"] <= t_o:
            cls[op] = "completed"
        elif a["start"] < t_o:
            cls[op] = "interrupted" if a["machine"] == fm else "frozen"
        else:
            cls[op] = "unstarted"
    U = [op for op, c in cls.items() if c in ("interrupted", "unstarted")]

    execs, frags = revised.get("executions", []), revised.get("fragments", [])
    e_issues, by_op = _check_entries(instance, execs, "revised")
    issues += e_issues

    # Fragments: exactly one per interrupted op, equal to [orig_start, t_o) on the failed machine.
    seen_frag = {}
    for f in frags:
        op = f.get("op")
        fs, fe, fmach = f.get("start"), f.get("end"), f.get("machine")
        # malformed fragments are rejected before any comparison, sorting or overlap arithmetic
        if not (_is_int(fs) and _is_int(fe)) or fs < 0 or fe <= fs or fmach not in instance["machines"]:
            issues.append(Issue("FRAGMENT_MALFORMED", f"fragment {f!r} needs integer 0 <= start < end and a known machine"))
            continue
        if cls.get(op) != "interrupted":
            issues.append(Issue("FRAGMENT_UNEXPECTED", f"fragment recorded for non-interrupted operation {op!r}"))
            continue
        if op in seen_frag:
            issues.append(Issue("FRAGMENT_DUPLICATE", f"more than one fragment for {op}"))
            continue
        seen_frag[op] = f
        exp = (orig[op]["machine"], orig[op]["start"], t_o)
        if (f.get("machine"), f.get("start"), f.get("end")) != exp:
            issues.append(Issue("FRAGMENT_MISMATCH", f"fragment of {op} is {(f.get('machine'), f.get('start'), f.get('end'))}, expected {exp}"))
    for op, c in cls.items():
        if c == "interrupted" and op not in seen_frag:
            issues.append(Issue("FRAGMENT_MISSING", f"interrupted operation {op} has no historical fragment"))

    for op, e in by_op.items():
        if not (_is_int(e.get("start")) and _is_int(e.get("end"))):
            continue
        c, a = cls[op], orig[op]
        same = (e["machine"], e["start"], e["end"]) == (a["machine"], a["start"], a["end"])
        if c == "completed" and not same:
            issues.append(Issue("COMPLETED_MODIFIED", f"completed operation {op} was changed"))
        elif c == "frozen" and not same:
            issues.append(Issue("FROZEN_MODIFIED", f"healthy in-progress operation {op} was changed"))
        elif c == "interrupted" and e["start"] < t_o:
            issues.append(Issue("INTERRUPTED_NOT_RESTARTED", f"interrupted operation {op} starts at {e['start']} < outage start {t_o}"))
        elif c == "unstarted" and e["start"] < t_o:
            issues.append(Issue("START_BEFORE_OUTAGE", f"unstarted operation {op} starts at {e['start']} < outage start {t_o}"))
        expected_status = {"completed": "completed", "frozen": "frozen"}.get(c, "rescheduled")
        if "status" not in e:
            issues.append(Issue("STATUS_MISSING", f"{op} has no status field (required by the artifact schema)"))
        elif e["status"] != expected_status:
            issues.append(Issue("STATUS_MISMATCH", f"{op} labelled {e['status']!r}, expected {expected_status!r}"))
        if e["machine"] == fm and e["start"] < t_r and t_o < e["end"]:
            issues.append(Issue("DOWNTIME_OVERLAP", f"{op} [{e['start']},{e['end']}) overlaps downtime [{t_o},{t_r}) on {fm}"))

    good = [e for e in by_op.values() if _is_int(e.get("start")) and _is_int(e.get("end"))]
    ivs = [(e["machine"], e["start"], e["end"], e["op"]) for e in good]
    ivs += [(f["machine"], f["start"], f["end"], f"fragment:{f['op']}") for f in seen_frag.values()]
    issues += _check_overlap(ivs, "revised")
    issues += _check_precedence(instance, by_op, "revised")

    metrics = {}
    if not any(i.code in ("MISSING_OP", "BAD_TIMESTAMP", "UNKNOWN_OP") for i in issues):
        tt = recompute_tardiness(instance, by_op)
        D = sum(abs(by_op[op]["start"] - orig[op]["start"]) for op in U)
        metrics = {"total_tardiness": tt, "average_tardiness": tt / len(instance["jobs"]), "stability": D,
                   "reschedulable": len(U), "interrupted": sum(c == "interrupted" for c in cls.values()),
                   "frozen": sum(c == "frozen" for c in cls.values()),
                   "completed": sum(c == "completed" for c in cls.values()),
                   "makespan": max(e["end"] for e in good)}
        if claimed:
            if "total_tardiness" in claimed and claimed["total_tardiness"] != tt:
                issues.append(Issue("OBJECTIVE_MISMATCH", f"claimed tardiness {claimed['total_tardiness']} != recomputed {tt}"))
            if "stability" in claimed and claimed["stability"] != D:
                issues.append(Issue("STABILITY_MISMATCH", f"claimed stability {claimed['stability']} != recomputed {D}"))
        if d_max is not None and D > d_max:
            issues.append(Issue("STABILITY_BUDGET_EXCEEDED", f"stability {D} exceeds budget {d_max}"))
    return {"valid": not issues, "errors": [i.__dict__ for i in issues], "metrics": metrics,
            "classification": cls}
