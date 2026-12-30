# Milestone 3 held-out evaluation plan (pre-registration)

Status: **draft for independent review**. No held-out scenario has been generated or solved. The plan becomes binding when it is committed after approval and frozen (section 17). Machine-readable part: `docs/M3_HELD_OUT_MANIFEST.json`. The Milestone 2 plan (`docs/DEV_EVALUATION_PLAN.md`) stays unchanged.

## 1. Question
After a machine outage, does the frozen CP-SAT rescheduling system lower tardiness compared with the best admissible simple heuristic, without moving operations further from the original schedule than right-shift repair does, within a 2 s solver limit?

## 2. Experimental unit and scenario population
- **Unit:** one scenario (instance, original schedule, one outage). Jobs are not replicates.
- **Population:** what the existing generator produces for 16 configurations, `{small, medium} × {low, high flexibility} × {short, long outage} × {standard, tight due dates}`, in the order of `devplan.DEV_DESIGN`.
- All 16 are kept. None was chosen or dropped because of development performance.
- Large (stress) scenarios are not part of this experiment.

## 3. Sample, seeds and batches
**96 scenarios = 16 configurations × 6 seeds.**

| Item | Rule |
|---|---|
| Index | `k = 16 · replicate_index + configuration_index`, k = 0..95 |
| Seed | `700_000_000 + 1000 · k` |
| Batch | `replicate_index` (0..5); each batch has every configuration once |
| Order inside a batch | `random.Random(31_415_926 + batch).shuffle(range(16))`, listed in the manifest |

- The order only prevents slow drift of the computer from lining up with the configurations. It does not change which seed a scenario gets.
- The seed range is disjoint from the pilot, development, characterization, test and rehearsal ranges (`heldout.PARTITIONS`).
- **Why 96:** resampling the 16 corrected development improvements met the criterion in at least 99.6% of draws from n = 32 onwards. 96 gives six seeds per configuration, so variation inside a configuration can be estimated. This calculation assumes that held-out scenarios behave like development scenarios.

## 4. Methods compared
1. **A**, right-shift repair. It defines the stability budget `D_max = D(A)`.
2. **B**, earliest-due-date dispatch. It is admissible only if valid and `D(B) ≤ D_max`.
3. **Comparator h\***: the admissible heuristic with the lowest (T, D), A first on ties.
4. **Final**: the CP-SAT candidate if it is valid, within budget, passes objective accounting and has strictly lower total tardiness than h\*; otherwise h\*.
5. **Diagnostic only**: CP-SAT without the stability budget. It is never returned and never a comparator.

## 5. Frozen system
Optimization code: commit `bd90fc102353eebcf8d2df31b50ecf099ffb84f5`. The runner refuses to start if any file in `heldout.FROZEN_FILES` differs.

| Part | Setting |
|---|---|
| Tardiness | exact, `T_j = max(0, C_j − d_j)` |
| Rescheduling solve | 2.0 s wall limit, 1 worker, seed 12345, hint = h\* |
| Objective claim | `returned_variables`, checked per job, with raw and recomputed values both stored |
| Tolerated exception | only a FEASIBLE incumbent whose reported objective is too high and that is correct in every other respect; always recorded |
| Original schedule | lexicographic objective (Correction E), exact tardiness, deterministic limit 2.0, 10 s wall cap, 1 worker, seed 12345 |

An original schedule that is only FEASIBLE when its budget ends is used and recorded. The analyzer checks for every scenario that the instance and outage follow from the planned seed and that the corrected generator and accounting rule were used.

## 6. Execution
- Twelve primary steps: generation of batches 0..5, then evaluation of batches 0..5. All instances are fixed and hashed before the first outcome exists.
- Each step is one supervised worker process with its own entry gate. Scenarios run one at a time.
- Resource policy (unchanged): entry 3.0 GiB available RAM and 2.0 GiB disk; precautionary abort at 2.25 GiB RAM or 512 MiB worker memory; hard abort at 2.0 GiB or 1024 MiB; sampling every 0.05 s.
- Time limits per step (unchanged): 600 s generation, 240 s evaluation.

## 7. Interruptions
| Event | Consequence |
|---|---|
| Gate refused, no worker started | The record is kept forever. The same step may be launched again later by hand, with a written note. Commit, manifest, seeds, settings and thresholds must be identical (checked). |
| Worker started, then abort, crash, time-out or incomplete output | The whole experiment stops for independent review. No rerun, no resumption. |
| Step completed | Its files are hashed and it can never run again. |

Each step also checks the hashes of all completed steps first. A lock file prevents two launches at once. Read-only commands (`status`, `check`) leave no official record.

## 8. Primary estimand and success criterion
`Δ_i = (T(h*)_i − T(final)_i) / n_jobs_i`, in simulated minutes per job.

**Estimand:** the mean of Δ with equal weight for each of the 16 configurations. With 96 valid pairs this equals the plain mean.

**Success requires both** (thresholds unchanged):
1. mean Δ ≥ 1, and
2. lower end of the two-sided 95% Student t-interval > 0.

**Known limitation.** The final schedule can never be worse than h\*, because the system falls back to h\*. So Δ_i ≥ 0 by construction, and condition 2 is easy to meet once there are several improvements. Condition 1 carries most of the information. A positive result shows how large the gain is, not that harm was possible and did not happen.

## 9. Primary interval
`mean ± t(0.975, n−1) · s / √n`, with the sample standard deviation `s` over all valid pairs. The t value is computed for the actual n (`heldout_stats.t_critical`), not taken from the Milestone 2 table. For n = 96 it is 1.98525.

Improvements are skewed to the right. In the planning calculation the interval covered the true mean in about 93.5% of draws at n = 96, slightly below 95%.

## 10. Supplementary analyses (none replaces the primary result)
1. **Whether the lower end is ≥ 1.** Reported, not a criterion.
2. **Configuration-stratified interval.** Weights `W_h = 1/16`, `SE = √(Σ W_h² s_h² / n_h)`, Welch–Satterthwaite degrees of freedom.
   - A configuration with zero variance is listed and adds nothing to SE. If all have zero variance, the interval is called degenerate.
   - A configuration with one valid pair: mean only, no interval. With none: not estimable.
3. **Stratified bootstrap.** 20,000 draws, resampling inside each configuration, equally weighted mean, percentile interval, `numpy` PCG64 seed 27_182_818. With six values per configuration it tends to be too narrow.
4. **Sensitivities**, on saved results only; the number and IDs of excluded scenarios are reported:
   - without the largest gain; without the three largest gains (ties: smaller k first)
   - without engineering failures; without scenarios with an invalid Baseline B
   - strict `raw_objective` rule: a saved candidate with any reported/recomputed difference is replaced by h\*
5. **Descriptive:** median, SD, quartiles, range; improved and tied counts; share ≥ 1; share of the total gain from the largest one and three; zero-tardiness counts; results per configuration and factor; heuristic choice; B admissibility; solver statuses; fallback reasons; engineering failures; accepted exceptions; raw and verified gaps; runtime and memory.

All intervals are reported whatever they show. The verdict uses section 9 only.

## 11. Failures and missing data
| Case | In the statistics? | Handling |
|---|---|---|
| Generation failed | no | ID, seed and reason kept; stays in the planned 96; no replacement |
| Engineering failure with a valid fallback | **yes** | flagged; sensitivity without it |
| Invalid schedule or comparator, missing or contradictory evidence | no | ID and reason reported; never counted as zero |
| Problem only in the unconstrained diagnostic | yes | reported; the pair does not depend on it |

If fewer than 96 valid pairs exist, estimates are labelled conditional on the available pairs and missing configurations are listed. The verdict is then **indeterminate pending independent review**, whatever the numbers show.

## 12. Five separate statements in the report
1. **Execution:** did all steps finish and get finalized?
2. **Evidence:** is every planned scenario accounted for, with matching hashes and no contradiction?
3. **Schedule validity:** how many pairs passed the independent checks?
4. **Estimability:** can the mean and interval be computed?
5. **Criterion:** met, not met or indeterminate. Only a complete, clean set of 96 pairs can give met or not met.

## 13. Interpretation
- **Met:** the system lowered mean tardiness by at least one minute per job on this synthetic population. State the estimate, interval, share of ties and concentration of the gains. It is not evidence for real factories, other sizes, other outage types or other time limits.
- **Not met:** report it as the main result. No retuning followed by a second test on these seeds.
- **Indeterminate:** report what is missing and why; the reviewer decides what happens next.
- The held-out result is never pooled with these separate results:
  - original development evaluation: mean 3.20703125
  - retrospective replay: mean 6.81640625
  - corrected development evaluation: mean 7.02734375

## 14. Timing variability (only after the primary evidence is finalized)
The 2 s limit is wall-clock time, so a second run can differ. The 16 saved scenarios k = 0..15 are evaluated **once** more with identical settings, behind their own gate, into `evidence/m3_timing_repeat/`. Nothing is regenerated.

Reported: differences in total tardiness and improvement (median and maximum absolute), status, acceptance, discrepancy and runtime, and the share of identical candidate schedules. The repeat never changes the primary result, and the better run is never chosen.

## 15. Evidence
- `evidence/m3/frozen.json`: commit, manifest hash, protocol hash, environment.
- `evidence/m3/batch_<b>/`: instances, generation, evaluation, all gate records, and a `complete.json` per step with SHA-256 hashes, chained to the preceding step.
- `evidence/m3/primary_sha256.json`: hashes of everything above.
- Analysis output goes to a new directory outside the evidence. Outcomes cannot be displayed by the analyzer before finalizing, except for an experiment that has stopped.

## 16. Environment and expected compute
- Windows 11, 24 logical CPUs, 15.71 GiB RAM. Python 3.12.5, OR-Tools 9.15.6755, NumPy 2.5.5, psutil 7.2.2, protobuf 6.33.6, pytest 9.2.0. The runner refuses other Python or package versions.
- Measured in a rehearsal with other seeds and identical settings: about 80 s generation and 18 s evaluation per batch.
- Expected: about 8 min generation, 2 min evaluation, 20 s timing repeat. If every solve reached its limit: about 16, 6.5 and 1 min.
- Refused memory gates can add waiting time.

## 17. Freezing
1. The reviewer approves the code, this plan and the manifest.
2. One local commit contains exactly the approved files. Its full hash is the reviewed commit.
3. `run_heldout.py check --reviewed-commit <hash>` must report no problems.
4. `run_heldout.py freeze --reviewed-commit <hash>` writes `frozen.json`, once.
5. Until the timing repeat is finished, nothing is committed or changed. Every step compares the commit, manifest and protocol with the frozen record.

## 18. Limitations
- Synthetic instances, one outage per scenario, known duration, no other disturbances.
- Two simple heuristics as comparators; the hint and the fallback both use the better one.
- Six seeds per configuration: results for single configurations are descriptive.
- Same configurations as in development. The seeds are new, the scenario types are not.
- A rehearsal of the tooling evaluated 32 scenarios of the same configurations with seeds from 990_000_000. Its improvements were seen before this plan was final. No setting, threshold or analysis rule was changed because of them.
- Wall-clock limits make results depend on the computer.
