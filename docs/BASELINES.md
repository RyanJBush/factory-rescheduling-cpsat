# Heuristic baselines (Milestone 2)

Both baselines are deterministic. They never consult CP-SAT, and their output is accepted only after independent validation by `frs.validator`.

## Shared information assumption
At the outage instant `t_o` every method knows the same things:
- the failed machine and the recovery time `t_r`
- every processing time and machine eligibility
- every due date
- the original schedule

## Fixed commitments (every method)
- **Completed operations** (`end ≤ t_o`): unchanged.
- **Healthy in-progress operations**: frozen in their original interval.
- **Operation interrupted on the failed machine**: a fragment `[s⁰, t_o)` is recorded. The operation restarts at full duration with `start ≥ t_o`.
- **Outage window**: the failed machine is unavailable on `[t_o, t_r)`. A start exactly at `t_r` is allowed.
- **Boundary rules**: `start == t_o` counts as not started; `end == t_o` counts as completed.

## Baseline A: original-order right-shift repair (`frs.repair.right_shift`)
This is the stability reference: `D_max = D(A)`.
- Every reschedulable operation keeps its original machine.
- Operations are processed in original-start order, which preserves each machine's original sequence and every job's precedence.
- Start of each operation `o`:
  `S_o = max(S⁰_o, t_o, end of job predecessor, end of previous operation on the machine, t_r if the machine is the failed one)`.
  The term `S⁰_o` means no operation starts earlier than originally planned.

Tested in `tests/test_baselines.py` with a hand derivation plus 60 random property cases. The property checks are:
- original machine kept
- start never before the original start
- per-machine order unchanged
- independently valid

## Baseline B: EDD flexible dispatch with a Giffler–Thompson window (`frs.dispatch.edd_dispatch`)
Machine availability for new starts: `avail[m] = max(t_o, end of frozen operations on m, t_r if m is the failed machine)`. Machines are loaded append-only.

Each iteration schedules one operation, until every reschedulable operation is placed:
1. **Ready set.** Take each job's first unscheduled operation. Its release time is `t_o`, or the revised end of its job predecessor if that is later.
2. **Machine per ready operation.** For each eligible machine `m`, compute `est = max(release, avail[m])` and `ect = est + d_om`. Choose the machine with the smallest `(ect, est, machine index)`.
3. **Window.** `C* = min ect` over the ready set. The conflict set is `{o : est_o < C*}`.
4. **Priority (EDD).** From the conflict set, choose the operation with the smallest `(job due date, ect, job index)`. Each job has at most one ready operation, so this ordering is total.
5. **Commit.** Schedule the chosen operation at `est` on its machine, then update `avail` and the job's release time.

Notes:
- B ignores the stability budget by design. It is admissible only if `D(B) ≤ D_max`, and its unrestricted metrics are always reported.
- It has not been weakened. It uses alternative machines, earliest completion and an active-schedule window.

Tests (`tests/test_baselines.py`):
- alternative machine beats the failed machine
- equal due dates are broken by job index
- EDD order beats job index
- the interrupted operation restarts exactly at `t_r` when that machine is its only option
- a frozen operation blocks its machine
- downtime boundary at `t_r`
- deterministic repeatability
- 60 random validity cases

## Selection (Candidate C)
See `docs/FORMULATION.md`, "Decision rule". The best admissible heuristic is the fallback and the hint. The final schedule is CP-SAT's only if it strictly lowers total tardiness.
