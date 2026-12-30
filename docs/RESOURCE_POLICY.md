# Pilot resource policy and its single revision

## Original policy (Milestone 0/1, retained for the record)
| Setting | Value |
|---|---|
| Entry available RAM | **≥ 4 GiB** |
| Entry free disk | ≥ 2 GiB |
| In-run available RAM | ≥ 2 GiB |
| Worker process-tree RSS | ≤ 1 GiB |
| Execution | 1 solver worker, seed 12345, 2 s per instance, sequential, 120 s supervisory timeout |

Under this policy, six separately authorised entry-gate attempts were refused (2.724–3.718 GiB available).
The records are in `evidence/pilot/gate_check_01..06_refused.json`.

## Characterization evidence (separate, measurement-only)
Reviewer-authorised in the Milestone 1 recovery authorisation.

**Scenario:** `char_01_medium_high_long`
- Medium size (16 jobs × 4 ops on 6 machines), high flexibility, long outage.
- Generated once with seed 900000001 from the reserved characterization partition, using the unchanged generator. No scenario was selected from several.

**Policy for the characterization run:**
- Entry: available RAM ≥ 3.5 GiB, free disk ≥ 2 GiB.
- During the run: available RAM ≥ 2 GiB, worker RSS ≤ 1 GiB.
- 30 s supervisory timeout, 50 ms sampling, one attempt.

**Result (`evidence/characterization/run_01/`):**

| Measurement | Value |
|---|---|
| Entry available RAM | 3.562 GiB |
| Process exit status | 0; no abort |
| Wall time, including interpreter start and OR-Tools import | 0.75 s |
| Imports | 0.55 s |
| Pipeline end-to-end | 0.049 s |
| CP-SAT | OPTIMAL in 0.044 s |
| Peak sampled worker process-tree RSS | **89.5 MiB** |
| Minimum system available RAM | **3.46 GiB** |
| Final schedule | independently valid, within D_max; no engineering failure |

All six acceptance conditions passed:
- complete pipeline
- valid final schedule
- no invalid candidate or suspected model error
- peak RSS ≤ 512 MiB
- minimum available RAM ≥ 2.5 GiB
- no gate tripped

**Caveat.** This is preliminary single-run evidence, not a proven worst-case bound. CP-SAT proved optimality in 0.04 s, so the run did not measure memory during a full 2 s search on a harder instance. The official pilot's in-run guards (1 GiB RSS limit, 2 GiB RAM floor) remain the real protection.

## Revision (conditionally authorised; conditions met)
Official pilot **entry** available RAM: **4 GiB → 3.5 GiB**. Nothing else changes:

| Setting | Value |
|---|---|
| In-run available RAM | ≥ 2 GiB |
| Worker process-tree RSS | ≤ 1 GiB |
| Entry free disk | ≥ 2 GiB |
| Solver workers | 1 |
| Solver seed | 12345 |
| Rescheduling time limit | 2 s per instance |
| Supervisory timeout | 120 s |
| Execution | sequential |
| Scenarios | the eight saved scenarios (hashes in `evidence/pilot_instance_hashes.json`) |
| Objective | stability-constrained tardiness |

Gate comparisons use raw bytes. The official run writes to `evidence/pilot/official_run/` and refuses to run a second time.

## Outcome of the first revision
One official gate check was made under the 3.5 GiB entry gate (attempt 7). It was refused at 3.349 GiB; see `evidence/pilot/gate_check_07_refused.json`.

## Second revision (reviewer-approved after commit `76da723`)
**Justification:** the same characterization evidence as above: 89.5 MiB peak worker RSS, 3.46 GiB minimum available RAM and 0.75 s total runtime.
This remains preliminary resource evidence, not a proven worst-case bound.

The values are implemented in `src/frs/policy.py` (the single source of truth) and tested in `tests/test_resource_policy.py`.

| Setting | Value | Change |
|---|---|---|
| Entry available RAM | **≥ 3.0 GiB** | was 4.0, then 3.5 |
| Entry free disk | ≥ 2 GiB | unchanged |
| Precautionary in-run available RAM abort | **< 2.25 GiB** | new |
| Hard in-run available RAM floor | < 2.0 GiB | unchanged |
| Precautionary sampled worker process-tree RSS abort | **> 512 MiB** | new |
| Hard sampled worker process-tree RSS cap | > 1 GiB | unchanged |
| Sampling interval | 100 ms | unchanged |
| Solver | 1 worker, seed 12345, 2 s wall clock per instance | unchanged |
| Supervisory timeout | 120 s | unchanged |
| Execution | sequential, no automatic retries | unchanged |

**Rules:**
- Every breach, precautionary or hard, aborts the run.
- Only the worker process tree started by the supervisor is terminated.
- `supervisor.json` records `abort_level` (`precautionary`, `hard` or `timeout`).
- A value exactly at a threshold continues.
- All comparisons use raw bytes.

**Unchanged:** the eight saved scenarios, generator, seeds, formulation, objective, stability budget and scientific acceptance criteria.

**If this gate fails:** the thresholds are not lowered again. The recommendation is a lower-overhead execution environment, such as the Claude Code CLI in a terminal with the desktop apps closed.

## Milestone 2: sampling and termination (implementation change; thresholds unchanged)
All thresholds from revision 2 remain in force:

| Setting | Value |
|---|---|
| Entry RAM | 3.0 GiB |
| Entry disk | 2 GiB |
| Precautionary available-RAM abort | 2.25 GiB |
| Hard available-RAM abort | 2.0 GiB |
| Precautionary RSS abort | 512 MiB |
| Hard RSS abort | 1 GiB |
| Solver | 1 worker, seed 12345, 2 s limit |
| Execution | sequential, no retries |

### Sampling
- Moved to `frs.supervisor`.
- Nominal interval 50 ms. Sample `k` is due at `t0 + k·50 ms`. After each probe the supervisor sleeps only until the next deadline, so probe time no longer adds to the interval (Milestone 1 slept a full 100 ms after each probe; realised median was 107 ms).
- Deadlines missed because of a slow probe are skipped and counted. They are never burst-sampled.
- Recorded per sample: target time, actual time, worker process-tree RSS, available RAM and probe duration.
- Recorded per run: median, p95 and max realised interval; missed deadlines; probe overhead; supervisor RSS; abort reason.
- This is best-effort scheduling on a general-purpose OS. No hard real-time guarantee is claimed.

### Termination
Fixes the Linux exit-status defect found in the M1 review.
- Descendants are killed and waited through psutil, bounded at 5 s.
- The root child is killed and then waited **only** through its own `Popen`, also bounded at 5 s. So `Popen` reports the true signal status (`-9` on POSIX) instead of 0.
- Reported: surviving descendants, root wait timeout, kill errors.

### Phase timeouts
`in_run_check(..., timeout_s=...)` accepts a phase-specific supervisory timeout. The default is 120 s. Development generation uses a documented longer timeout (`docs/DEV_EVALUATION_PLAN.md`). RAM and RSS thresholds do not change.

The official Milestone 1 pilot ran with the earlier in-file supervisor (commit `484cc1b`). Its evidence is unchanged, and `run_pilot.py` still refuses a second official run.
