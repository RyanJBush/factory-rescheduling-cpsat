"""Corrected Milestone 2 development evaluation (M2C). One attempt only.

  python scripts/run_m2c_eval.py check                          read-only readiness check; records nothing
  python scripts/run_m2c_eval.py run --reviewed-commit <hash> --objective-claim <rule>   one supervised evaluation

--objective-claim must name the rule the code uses (frs.pipeline.OBJECTIVE_CLAIM), so that the reviewer's decision
between "raw_objective" and "returned_variables" is explicit.

Uses the 20 saved original instances unchanged (hash-checked; nothing is generated) and the unchanged supervised
evaluate phase of run_dev.py: same gate, abort limits, timeout, seeds, workers and solver limits, no retries.
Everything is written to evidence/m2c/corrected_eval/; the original evidence is never written. That directory is
created exclusively before the gate, and any existing one (gate refusal, partial output, abort, complete run)
blocks every later launch. Nothing removes it.

Exit code: 0 ok | 2 gate or RAM/disk refusal | 3 output already exists | 4 abort or worker failure | 5 precondition failed
"""
from __future__ import annotations

import argparse
import inspect
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_dev  # noqa: E402
from replay_decisions import evidence_mismatches  # noqa: E402

from frs import policy  # noqa: E402
from frs import pipeline  # noqa: E402
from frs.resources import snapshot  # noqa: E402
from frs.solver import solve_reschedule  # noqa: E402

OUT = run_dev.ROOT / "evidence" / "m2c" / "corrected_eval"


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=run_dev.ROOT, capture_output=True, text=True, check=True).stdout.strip()


def problems(reviewed_commit: str | None) -> list:
    out = []
    bad = evidence_mismatches()
    if bad:
        out.append(f"original evidence differs from the reviewed archive: {bad[:3]}")
    if inspect.signature(solve_reschedule).parameters["tardiness"].default != "exact":
        out.append("the solver does not use the exact tardiness model")
    extra = {p.name for p in (run_dev.ROOT / "instances").iterdir() if p.is_dir()} - {"characterization", "dev", "pilot"}
    if extra:
        out.append(f"unexpected instance sets: {sorted(extra)}")
    if reviewed_commit is not None:
        if len(reviewed_commit) != 40 or _git("rev-parse", "HEAD") != reviewed_commit:
            out.append("HEAD is not the reviewed commit (give the full 40-character hash)")
        dirty = _git("status", "--porcelain", "--", "src", "scripts", "tests", "docs", "instances", "evidence/m2")
        if dirty:
            out.append(f"uncommitted changes in code or evidence: {dirty.splitlines()[:3]}")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mode", choices=("check", "run"))
    ap.add_argument("--reviewed-commit")
    ap.add_argument("--objective-claim", choices=("raw_objective", "returned_variables"))
    a = ap.parse_args(argv)
    if a.mode == "run" and not (a.reviewed_commit and a.objective_claim):
        ap.error("run needs --reviewed-commit and --objective-claim")
    if a.objective_claim and a.objective_claim != pipeline.OBJECTIVE_CLAIM:
        print(f"STOP: the code uses objective claim {pipeline.OBJECTIVE_CLAIM!r}, not {a.objective_claim!r}")
        return 5
    if OUT.exists():
        print("STOP: the corrected evaluation was already attempted. It runs once; do not run it again.")
        return 3
    found = problems(a.reviewed_commit)
    if found:
        print("STOP (no gate attempt recorded):", *found, sep="\n  ")
        return 5
    m = snapshot(str(run_dev.ROOT))
    print(f"Available RAM {m['available_ram_gib']} GiB (need {policy.ENTRY_MIN_AVAILABLE_GIB}); "
          f"free disk {m['free_disk_gib']} GiB (need {policy.ENTRY_MIN_DISK_GIB})")
    if not policy.entry_check(m["available_ram_bytes"], m["free_disk_bytes"])["passed"]:
        print("STOP: below the entry gate. Nothing was started and no gate attempt was recorded.")
        return 2
    if a.mode == "check":
        print(f"PRECONDITIONS OK; objective claim rule in code: {pipeline.OBJECTIVE_CLAIM}")
        return 0
    try:
        OUT.mkdir(parents=True, exist_ok=False)
    except FileExistsError:  # a second launcher won the race
        print("STOP: the corrected evaluation was already attempted.")
        return 3
    run_dev.EV, run_dev.RUN = OUT, OUT / "dev_run"  # versioned output; instances stay instances/dev
    run_dev.generation_complete = lambda: (True, "")  # original instances, verified by hash above
    return run_dev.main("evaluate")


if __name__ == "__main__":
    raise SystemExit(main())
