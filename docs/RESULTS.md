# Results and how to read them

Source: `evidence/m3_analysis/heldout_primary.json`. Recalculate with `python scripts/verify_evidence.py`.

## Question and design

How many minutes of tardiness per job does the final schedule save, compared with the best admissible heuristic? *Tardiness* is the number of minutes a job finishes past its deadline, and 0 if it is on time. *Admissible* means valid and within the disruption budget. The two heuristics are right-shift repair and the earliest-due-date rule (EDD).

96 scenarios: 16 combinations of size, machine choice, outage length and due dates, with 6 seeds each. The sample, limits, statistics and success criterion were committed before any of these scenarios was generated ([pre-registration](M3_HELD_OUT_EVALUATION_PLAN.md)). The text still calls itself a draft: it was approved in that form and left unedited. A rehearsal of 32 scenarios with other seeds of the same combinations had shown improvements before the plan was final; no setting or threshold was changed because of it. The commit that fixed the plan is in the development history, not in this repository. All 96 scenarios were evaluated, with no failures and no exclusions.

## Primary result

| | Minutes per job |
|---|---|
| Mean | 4.7513 |
| 95% t-interval | 3.6224 to 5.8802 |
| Median | 2.625 |
| Middle half of the scenarios | 0.92 to 7.72 |
| Smallest and largest | 0 and 31.25 |

82 scenarios improved and 14 stayed equal. In all 14 the solver proved that nothing better exists within the budget. The gain was at least one minute per job in 71 scenarios.

Two percentages describe the same schedules. Both were calculated afterwards and are descriptive:

| | Best admissible heuristic | Final schedule | Reduction |
|---|---|---|---|
| Total tardiness, all scenarios added | 21,218 min | 14,807 min | 30.2% |
| Tardiness per job, every scenario counted equally | 15.51 min | 10.76 min | 30.6% |

The first gives more weight to scenarios with much tardiness. This project quotes the first, 30.2%.

## What the gain costs

The budget limits the total shift of start times, nothing else. In 76 of the 82 improved scenarios the new schedule moves work to other machines (median 5 operations, at most 26). In 60 of them it changes more start times than right-shift repair does (median 13.5 against 9 operations). Where changing a machine is expensive, the benefit would be smaller.

![Distribution of the improvement](images/demo-results.png)

## Does the conclusion depend on the method?

| Variant | Mean | 95% interval |
|---|---|---|
| Stratified by combination | 4.7513 | 3.8325 to 5.6701 |
| Bootstrap | 4.7513 | 3.9687 to 5.5586 |
| Without the largest gain | 4.4724 | 3.4781 to 5.4666 |
| Without the three largest | 4.0974 | 3.2397 to 4.9552 |
| Rejecting every solver value that does not match exactly | 4.6159 | 3.4856 to 5.7461 |

## Where the gain is larger

Descriptive only; the experiment was not designed to compare these groups.

| Factor | Mean gain |
|---|---|
| 16 jobs / 8 jobs | 7.19 / 2.31 |
| Little / much machine choice | 5.82 / 3.68 |
| Long / short outage | 5.40 / 4.11 |
| Tight / standard due dates | 6.45 / 3.06 |

## Objections worth taking seriously

1. **The comparison is easy.** EDD exceeds the budget in 63 of 96 scenarios, so the heuristic to beat is often plain right-shift repair. In 7 of these 63, EDD had less tardiness than the final schedule, but only by breaking the budget. The result is therefore about schedules within the budget, not about EDD in general. A good local search could close part of the gap.
2. **The lower end above 0 is almost automatic.** The fallback makes a negative value impossible. The size of the gain is the finding.
3. **The mean is pulled up by large gains.** The median is little more than half of it.
4. **Optimality is not always proven.** 73 solves were proven optimal. For the other 23, the median gap between the schedule and the proven lower bound is 61%. The bound is weak, so the true distance is unknown.
5. **One generator and one computer.** Nothing here says how the method behaves in a real factory.

## Timing

Solves stopped by the clock can vary. 16 scenarios were repeated afterwards on the same computer and are kept separate. 15 schedules were identical. One had one minute less tardiness in total.

## Earlier development results

These guided the design and are not part of the result above.

| Run on 16 development scenarios | Mean gain |
|---|---|
| Original run, with the model error | 3.21 |
| Corrected model | 7.03 |

The gain on new scenarios (4.75) is below the corrected development value.
