# Amendment M2C: exact tardiness and objective accounting (2026-12-29)

**Status:** independently reviewed; the exact constraint and the `returned_variables` rule were approved with extra safeguards ("Final claim rule" below). One corrected development evaluation is authorised after the implementation commit.

**Timing:** made after the original development results were known, because of defects found in them. It is therefore a post-hoc correction on development data. The pre-registration `docs/DEV_EVALUATION_PLAN.md` is not edited. The original run (executed at `05fe89a`, preserved in `52b7aef`) stays the official Milestone 2 development result.

## What was wrong
Two separate causes make CP-SAT's reported objective higher than the true value of the schedule it returns. Both need a solve that stops before proving optimality.

1. **Slack in the model (corrected here).** The model had only `T_j ≥ C_j − d_j` and `T_j ≥ 0`. Any larger `T_j` is feasible. Minimisation removes the slack at a proven optimum, but not necessarily in an early-stopped incumbent.
2. **Stale reported objective (found while testing the correction).** With the exact constraint the returned `T_j` are always right, but `objective_value` can still be higher than the objective evaluated at those returned variables.
   - It disappears with presolve off, and with `keep_all_feasible_solutions_in_presolve`.
   - **Hypothesis, not established:** presolve relaxes the maximum to a lower bound, and postsolve repairs the variables without recomputing the reported objective. This rests only on those synthetic experiments. It was not confirmed in CP-SAT documentation or source, and no OR-Tools bug is claimed.

Neither cause makes a schedule infeasible, and neither was seen to under-report.

## Correction
`T_j = max(0, C_j − d_j)`, as `model.add_max_equality(t, [0, C_j − d_j])`, in the original-schedule model and the rescheduling model. For a completed or frozen job `C_j` is a constant.

- Domain `[0, H]` is sufficient: every completion time is at most `H` and due dates are not negative, so `C_j − d_j ≤ H`.
- The set of feasible schedules and the optimal value are unchanged. The search path may change, so results at a time limit may differ in either direction.
- Unchanged: Correction E (`K = |O|·H + 1`), disruption budget, limits, workers, seeds, hints, heuristics, interruption policy, baseline selection, validator, thresholds.
- `tardiness="legacy_lower_bound"` keeps the old model for Milestone 1 regeneration and as a negative control. `scripts/legacy_model_identity.py` shows it is byte-identical to the model at `52b7aef` for all saved pilot and development instances.

## Accounting
`frs.accounting` stores the raw objective, the objective at the returned variables, the recomputed tardiness, their difference and its cause, the bound, the status and feasibility. The raw objective is never replaced.

## Final claim rule
`frs.pipeline.OBJECTIVE_CLAIM = "returned_variables"`. The first version of this rule was too permissive: it ignored the solver status, accepted a missing bound, and compared only totals. All three were found by the independent review and corrected before any commit or run.

An incumbent has an accounting issue, is rejected (`objective_accounting_inconsistent`, or `candidate_invalid` if the validator already rejects it) and counts as an engineering failure if **any** of these holds (`frs.accounting.assess_incumbent`):

| Check | Issue |
|---|---|
| status is not OPTIMAL or FEASIBLE, or an incumbent status has no incumbent | status or evidence issue |
| schedule or disruption budget fails the validator | `schedule_not_feasible` |
| objective or bound missing or not finite, or the unrounded values missing | missing evidence |
| rounded field differs from the unrounded value | `rounded_*_differs_from_unrounded` |
| any job's returned tardiness is missing, unexpected, duplicated, negative, not an integer or not `max(0, C_j − d_j)`, or this check was not possible | `returned_job_tardiness_incorrect`, `per_job_check_missing` |
| total of the returned variables differs from the schedule | `returned_variables_differ_from_schedule` |
| bound above the recomputed tardiness | `bound_above_recomputed_objective` |
| OPTIMAL and objective, bound and recomputed tardiness are not all equal | `optimal_*_inconsistent` |
| reported objective below the schedule | `objective_under_reported` |
| reported objective above the schedule, unless the exception applies | `objective_over_reported_without_valid_exception` |

**The exception** applies only to a FEASIBLE incumbent of the exact model with a reported objective that is too high and no other issue. It is recorded (`exception_invoked`), the raw value stays visible, and the candidate must still be strictly better than `h*`.

- **Tolerance:** 0.001 on the unrounded floating-point values. Objectives are integers below 2^53, which a double holds exactly, so this cannot hide a one-unit difference.
- **Two gaps:** `solver_reported_gap` uses CP-SAT's objective. `verified_schedule_gap` uses the recomputed tardiness with the same bound.
- **Unconstrained diagnostic:** same checks. `budget_cost` is reported only if both solves are OPTIMAL without an issue.
- **Independent analyzer:** `scripts/analyze_dev.py` has its own implementation, does not import `frs.accounting`, and compares its result with the recorded one.
- **Legacy rule:** `"raw_objective"` stays available explicitly. Records without the M2C fields (the original M2 run) are judged by the original rule; missing variables are never inferred, and the analyzer output for that run is unchanged.
- In synthetic result files written before this section (`reschedule_exact_*`), "exact" means the exact model with the legacy claim rule. `final_rule_*` files use the final rule.

## Generation
The correction applies only to future authorised generation. The 20 saved instances, including their original schedules, are used unchanged. New files record the original objective accounting.

**Original schedules, prospective only.** The weighted objective `K·Σ T_j + Σ E_o` now gets the same checks, including every `T_j` and the sum of ends. New files keep the unrounded objective and bound. A tolerated stale objective is recorded; any issue stops that scenario's generation. This was not applied to, and does not reinterpret, the 20 saved originals, which lack these fields.
