# Second review of the held-out evidence
Done by a separate AI reviewer agent that did not write the project code and did not open the analysis code. It wrote its own calculation from the protocol and the raw files. It did not run the optimizer. Its scripts are in this folder; local paths were replaced afterwards.

| Check | Result |
|---|---|
| 96 planned IDs and seeds, 16 configurations × 6, order | pass |
| Instance in each result equals the instance file | 96 of 96 |
| Hashes of 265 primary files, chain of 12 completion records, repeat hashes | pass, 0 mismatches |
| Frozen protocol, manifest and 15 source files | identical |
| Feasibility, tardiness, displacement, budget, admissibility, selection, final schedule | 0 violations |
| Right-shift repair recomputed from its rule | 96 of 96 identical |
| Tardiness variables of the solver, per job | no mismatch |
| Bounds against known feasible values | 0 violations (a consistency check, not a proof) |
| Reported objective too high | ho_27 (871 against 870), ho_95 (526 against 525), 8 original schedules; all FEASIBLE and flagged |
| Mean 4.7513, median 2.625, SD 5.5714, interval 3.6224 to 5.8802, 82 improved, 14 tied | equal to the official analysis |
| Timing repeat | 15 of 16 identical, ho_11 differs by 1 minute |

Objections of a sceptical reader, most important first:
1. The comparator is weak: two simple rules, and EDD is over the budget in 63 of 96 scenarios. The result does not show an advantage over a strong repair heuristic or local search.
2. The test could hardly fail on "lower end above 0", because improvement is never negative by design. The size of the effect matters more than "criterion met".
3. The population is narrow and synthetic, with the same configurations as in development. The pre-registration rests on a local commit, without an external timestamp. A rehearsal on the same configurations was seen before.
4. The mean hides large differences between configurations (0.48 to 15.49).
5. 23 schedules are not proven optimal, and timing was repeated once on the same computer.

Not checked by this reviewer: regeneration of instances from seeds and the EDD rule itself (both are covered by `scripts/independent_check.py`), the truth of the solver's optimality proofs, and the test suite.
