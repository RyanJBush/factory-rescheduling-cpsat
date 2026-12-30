"""Core data model for the flexible job-shop rescheduling pilot.

Conventions
-----------
* Time is integer simulated minutes; every job is released at t = 0.
* Intervals are half-open: an operation occupies [start, end), end = start + duration.
* An operation's duration depends on the machine it runs on (``durations[machine]``).
* All schedule artifacts are plain JSON-compatible dicts so that the independent
  validator (``frs.validator``) never needs to import these classes.

Artifact formats
----------------
instance  = {"name", "machines": [m...], "jobs": [{"id", "due", "ops": [{"id", "durations": {m: d}}]}], "meta": {...}}
original  = {"assignments": [{"op", "machine", "start", "end"}]}
outage    = {"machine", "start", "end"}            # downtime [start, end)
revised   = {"executions": [{"op", "machine", "start", "end", "status"}],
             "fragments":  [{"op", "machine", "start", "end"}]}
status in {"completed", "frozen", "rescheduled"}; fragments hold interrupted, lost processing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class Operation:
    id: str
    job: str
    index: int  # position inside the job (0-based)
    durations: dict  # machine -> positive int duration


@dataclass(frozen=True)
class Job:
    id: str
    due: int
    ops: tuple


@dataclass(frozen=True)
class Instance:
    name: str
    machines: tuple
    jobs: tuple
    meta: dict

    # ---- construction -------------------------------------------------
    @staticmethod
    def from_dict(d: dict) -> "Instance":
        jobs = []
        for j in d["jobs"]:
            ops = tuple(
                Operation(id=o["id"], job=j["id"], index=k, durations={m: int(v) for m, v in o["durations"].items()})
                for k, o in enumerate(j["ops"])
            )
            jobs.append(Job(id=j["id"], due=int(j["due"]), ops=ops))
        return Instance(name=d.get("name", ""), machines=tuple(d["machines"]), jobs=tuple(jobs), meta=dict(d.get("meta", {})))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "machines": list(self.machines),
            "jobs": [
                {"id": j.id, "due": j.due, "ops": [{"id": o.id, "durations": dict(o.durations)} for o in j.ops]}
                for j in self.jobs
            ],
            "meta": dict(self.meta),
        }

    # ---- helpers -------------------------------------------------------
    @property
    def operations(self) -> list:
        return [o for j in self.jobs for o in j.ops]

    def op_map(self) -> dict:
        return {o.id: o for o in self.operations}

    def job_map(self) -> dict:
        return {j.id: j for j in self.jobs}

    def check_well_formed(self) -> None:
        ids = [o.id for o in self.operations]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate operation ids")
        ms = set(self.machines)
        for o in self.operations:
            if not o.durations:
                raise ValueError(f"{o.id}: no eligible machine")
            for m, d in o.durations.items():
                if m not in ms:
                    raise ValueError(f"{o.id}: unknown machine {m}")
                if not isinstance(d, int) or d <= 0:
                    raise ValueError(f"{o.id}: duration must be a positive int")


def job_completions(instance: Instance, executions: Iterable[dict]) -> dict:
    """Completion time of each job = end of its last operation's successful execution."""
    end = {e["op"]: e["end"] for e in executions}
    return {j.id: end[j.ops[-1].id] for j in instance.jobs}


def total_tardiness(instance: Instance, executions: Iterable[dict]) -> int:
    comp = job_completions(instance, executions)
    return sum(max(0, comp[j.id] - j.due) for j in instance.jobs)


def average_tardiness(instance: Instance, executions: Iterable[dict]) -> float:
    return total_tardiness(instance, executions) / len(instance.jobs)


def stability(revised_executions: Iterable[dict], original_start: dict, reschedulable: Iterable[str]) -> int:
    """D(S) = sum over o in U of |revised_start_o - original_start_o|."""
    start = {e["op"]: e["start"] for e in revised_executions}
    return sum(abs(start[o] - original_start[o]) for o in reschedulable)
