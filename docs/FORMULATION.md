# Mathematical formulation (Milestone 2; Milestone 1 notes retained)

## Sets and data
- Jobs `J`; each job `j` has an ordered list of operations `o_{j,1} … o_{j,n_j}` and a due date `d_j` (integer minutes).
- Machines `M`. Operation `o` may run on eligible machines `M_o ⊆ M`, `|M_o| ≥ 1`, with positive integer duration `p_{o,m}`.
- All jobs are released at `t = 0`; all jobs have equal priority (unit weights).
- Intervals are half-open: `[S_o, E_o)` with `E_o = S_o + p_{o,m(o)}`.
- Original schedule `S⁰`: a feasible assignment `(m⁰_o, S⁰_o, E⁰_o)` for every operation.
- Outage: failed machine `f`, downtime `[t_o, t_r)`, `0 ≤ t_o < t_r`. Simulated outage time is unrelated to solver run time.

## Outage classification (at simulated instant `t_o`)
| class | condition | treatment |
|---|---|---|
| completed | `E⁰_o ≤ t_o` | fixed, unchanged |
| frozen (healthy in-progress) | `S⁰_o < t_o < E⁰_o`, `m⁰_o ≠ f` | fixed, unchanged |
| interrupted | `S⁰_o < t_o < E⁰_o`, `m⁰_o = f` | fragment `[S⁰_o, t_o)` on `f` recorded as lost work; full restart, `S_o ≥ t_o` |
| unstarted | `S⁰_o ≥ t_o` (incl. `= t_o`) | reschedulable, `S_o ≥ t_o` |

Reschedulable set `U` = interrupted ∪ unstarted. Boundary rules follow from half-open intervals: an op ending at `t_o` is complete; an op starting at `t_o` has not started; an op may start on `f` exactly at `t_r`.

## Rescheduling model (CP-SAT) for `o ∈ U`
Variables: `S_o, E_o ∈ [t_o, H]`, `x_{o,m} ∈ {0,1}` for `m ∈ M_o`, optional interval `I_{o,m} = (S_o, p_{o,m}, x_{o,m})`, `T_j ≥ 0`, `dev_o ≥ 0`.

1. Exactly one machine: `Σ_m x_{o,m} = 1`.
2. `E_o = S_o + p_{o,m}` if `x_{o,m}`.
3. Machine capacity: `NoOverlap({I_{o,m}} ∪ {frozen intervals on m with E⁰ > t_o} ∪ {[t_o, t_r) if m = f})`.
4. Precedence: `S_{o_{j,k+1}} ≥ E_{o_{j,k}}` (constant `E⁰` when the predecessor is completed/frozen).
5. Tardiness: `T_j = max(0, C_j − d_j)`, `C_j = E_{o_{j,n_j}}` (`AddMaxEquality`; exact since Milestone 2C). Before M2C the model used only `T_j ≥ C_j − d_j`, `T_j ≥ 0`; see `docs/M2C_TARDINESS_CORRECTION_2026-12-29.md`.
6. Stability: `dev_o = |S_o − S⁰_o|` (`AddAbsEquality`), `D(S) = Σ_{o∈U} dev_o ≤ D_max`.
7. Objective: **minimise `Σ_j T_j`** (total tardiness).

`H = max(t_r, max fixed end, max_{o∈U} S⁰_o) + Σ_{o∈U} max_m p_{o,m}`. The right-shift repair always fits inside `H`.

**Optimisation objective vs statistical endpoint.** Inside one instance the solver minimises total tardiness `Σ T_j`. The cross-instance endpoint is *average job tardiness* `Σ T_j / |J|` per instance, computed by the independent validator; for a fixed instance the two differ only by the constant `1/|J|`, so they have the same minimiser.

## Stability budget
`D_max = D(repair)`: the stability metric of the validated original-order right-shift repair. The repair itself satisfies every constraint above with `D = D_max`, so the budgeted model is always feasible. A reported `INFEASIBLE` is therefore treated as a suspected model error, not a timeout.

## Right-shift repair (reference)
Operations keep their original machine and their original order on every machine. They are processed in order of original start. Each `o ∈ U` gets
`S_o = max(S⁰_o, t_o, E_pred(job), E_prev(machine), t_r if m⁰_o = f)`.
The last term applies because a start `≥ t_o` on `f` cannot overlap `[t_o, t_r)` unless it is at or after `t_r`.

## Baseline B: EDD flexible dispatch
Full rule and tie-breakers: `docs/BASELINES.md` and `frs.dispatch`. B may reassign machines and reorder operations, but it ignores the stability budget. It is admissible only if `D(B) ≤ D_max`; its unrestricted tardiness and stability are always reported.

## Decision rule (Milestone 2, Candidate C)
1. Validate A and set `D_max = D(A)`.
2. Validate B and determine its admissibility.
3. The best admissible heuristic `h*` minimises `(Σ T, D, A before B)`. It is the operational fallback and the CP-SAT solution hint. A hint is not a guaranteed incumbent.
4. CP-SAT minimises `Σ_j T_j` subject to `D ≤ D_max`. Total tardiness is the sole optimisation objective; stability is a constraint only.
5. The candidate is returned only if the independent validator accepts it (claimed objective, claimed stability and `D ≤ D_max`; since M2C the claimed objective is the total of the returned tardiness variables, see `frs.pipeline.OBJECTIVE_CLAIM`), its objective accounting has no issue **and** `T(candidate) < T(h*)` strictly. Otherwise `h*` is returned, with the reason recorded (`not_improved`, `candidate_invalid`, `objective_accounting_inconsistent`, `no_solution_<status>`) and `final_source ∈ {A, B, cpsat}`.

`heuristics=("A",)` reproduces the Milestone 1 rule, where the repair was the only fallback. The Milestone 1 pilot worker is pinned to that mode.

## Original-schedule construction (generator only; Correction E)
Original schedules come from a bounded CP-SAT pass minimising `K · Σ_j T_j + Σ_o E_o`, with the same exact `T_j` (since Milestone 2C).

**Milestone 2 default, lexicographic:** `K = |O| · H + 1`, with `H = Σ_o max_m d_om`.
- Every `E_o ∈ [0, H]`, so `0 ≤ Σ E ≤ |O| · H`.
- For schedules with integer tardiness `T₁ < T₂`, `K·T₂ + E₂ ≥ K·T₁ + K > K·T₁ + E₁`.
- So any reduction in total tardiness outweighs every possible change in compactness: tardiness first, compactness second.

**Integer range:** the objective is at most `K · |J| · H + |O| · H`. `frs.solver.original_objective_weight` asserts this is `< 2⁵³`, so the double that CP-SAT reports stays exact. The largest development configuration (24 × 5, durations ≤ 30) is several orders of magnitude below that bound.

**Priority is not optimality:** the weight fixes the *priority* of the objective terms. Under the bounded budget (deterministic time 2.0, 10 s wall cap) a `FEASIBLE` status still means the original schedule is not proven optimal in either term.

**Legacy mode:** `K = H + 1` (`objective="legacy_h_plus_1"`) is not lexicographic.
- Regression test `tests/test_original_objective.py` gives a 4-operation counterexample where it accepts one unit of tardiness to save 8 units of completion time.
- It is kept only so the 8 saved Milestone 1 instances regenerate byte-identically (`evidence/m2/m1_legacy_reproducibility.json`). The M1 instances themselves are unchanged.

## Operational fallback vs engineering failure
The fallback keeps operations running. It is not proof of correct engineering.
These outcomes are flagged as engineering failures, and any benchmark containing one cannot be reported as successful:
- an invalid CP-SAT candidate
- a `MODEL_INVALID` status
- an `INFEASIBLE` status (impossible in principle, because A satisfies the budgeted model)
- an invalid Baseline B schedule (B is then excluded from selection)

A time limit reached without a solution (`UNKNOWN`), or a candidate that does not strictly improve on `h*`, is an ordinary fallback.
Every returned schedule is re-validated against `D ≤ D_max` before it is returned.

## Independent verification
- `frs.validator`: imports nothing from the rest of the package. It re-derives the classification, metrics and all feasibility rules from the raw JSON.
- `frs.bruteforce`: exhaustive enumeration of every machine and every integer start in `[t_o, H]`. Enumeration is exact because all data are integers. A horizon-sensitivity re-run at `H + 15` gives the same optima.
