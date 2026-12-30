# Milestone 2 development evaluation plan (pre-registered)

This plan was committed **before** any development scenario was generated or evaluated. Results from it are **development results**. They are not held-out evidence, and they are not the final experiment.

## 1. Scenarios (`frs.devplan`)

**Development set: 16 scenarios**, the full factorial `{small, medium} × {low, high flexibility} × {short, long outage} × {standard, tight due dates}`.
- small = 8 jobs × 3 operations on 4 machines; medium = 16 × 4 on 6 machines (as in Milestone 1).
- Due-date profiles use `d_j = ceil(P_j + c_j · W / M)`:
  - standard: `c_j ~ U(0.4, 1.0)`, the Milestone 1 profile
  - tight: `c_j ~ U(0.1, 0.5)`
- Outage severity: duration `0.10 · Cmax` (short) or `0.30 · Cmax` (long). The start is `U(0.2, 0.5) · Cmax`, as in Milestone 1.

**Stress set: 4 scenarios.**
- large = 24 jobs × 5 operations on 8 machines × `{low, high}` × `{short, long}`, standard due dates.
- Justification: the brief asks whether larger configurations add difficulty and diversity. Four scenarios measure feasibility, runtime and resources at that size without making the development set dominated by one configuration.

**Seeds and names.**
- Seed of scenario `k` (0-based, in the order above) = `300_000_000 + 1000·k`. This partition is disjoint from the pilot seeds (`20_261_211 + 1000·k`) and the characterization seed (`900_000_001`).
- Held-out seeds `700_000_000 + 1000·k` are reserved only. **No held-out instance is generated in Milestone 2.**
- There is one scenario per cell and no seed is replaced or re-drawn.
  - If generation fails, the scenario is reported as a generation failure and kept in the denominator.
  - If its original schedule is only `FEASIBLE` within the budget, that is recorded, not repaired.

**Original schedules.**
- Lexicographic objective (Correction E), deterministic-time budget 2.0, 10 s wall cap, seed 12345, 1 worker.
- Each is validated independently.

## 2. Methods per scenario
1. **A:** right-shift repair, which also defines `D_max = D(A)`.
2. **B:** EDD dispatch. Its unrestricted metrics are reported, along with whether it is admissible.
3. **Best admissible heuristic `h*`.**
4. **CP-SAT:** budgeted (`D ≤ D_max`); 2 s wall limit, 1 worker, seed 12345; hint = `h*`.
5. **Final:** Candidate C. The candidate is used only if it is valid, admissible and strictly better than `h*`.
6. **Diagnostic only:** unconstrained CP-SAT (no stability budget, same parameters, hint = A). It measures how restrictive the budget is. It is **never** a returned schedule and never a comparator for success.

## 3. Execution and resources
Policy revision 2 thresholds are unchanged:
- Entry gate before each phase: 3.0 GiB available RAM, 2 GiB disk.
- In-run aborts: precautionary 2.25 GiB / 512 MiB RSS; hard 2.0 GiB / 1 GiB RSS.
- Sampling: 50 ms deadline-based.
- Execution: sequential, no retries.

Two supervised phases, each in a worker subprocess (`scripts/run_dev.py`):
- **Generation:** 20 scenarios → `instances/dev/`. Supervisory timeout 600 s. The longer timeout is phase-specific and documented here; it is needed because 20 original solves each have a 10 s wall cap.
- **Evaluation:** 20 scenarios → `evidence/m2/dev_run/`. Supervisory timeout 240 s.

Every gate attempt is recorded. A failed gate or an abort stops the run. The failure evidence is kept, the run is not retried automatically, and the thresholds are not changed. The owner may then re-launch from a fresh-boot, lightweight terminal.

## 4. Analysis (`scripts/analyze_dev.py`)
Every number is recomputed from the saved raw schedules. The analysis uses the independent validator, plus its own tardiness and stability calculation that does not import the pipeline.

**Primary development quantity** (the same form as the unchanged §10 success criterion):
- Per scenario, the paired improvement in average tardiness per job of Final over `h*`: `(T(h*) − T(final)) / n_jobs`, in simulated minutes.
- Reported over the 16 development scenarios: mean, standard deviation and a 95% t-interval (`t₀.₉₇₅,₁₅ = 2.131`).
- The stress set is reported separately (n = 4, descriptive only).
- Labelled as development, not evidence for the success criterion.

**Secondary:**
- Improvement over A alone. Reported, but it is **not** used as evidence; the M1 right-shift comparison is explicitly excluded.
- B admissibility rate, and the `D(B) / D_max` distribution.
- Frequency of `T(final) = T(h*)` (heuristic matches CP-SAT), split by whether CP-SAT proved optimality.
- Budget restrictiveness: `T(budgeted optimum) − T(unconstrained)` when both are `OPTIMAL`.
- Zero-tardiness frequency for A, B, `h*` and final.
- `OPTIMAL` rate within 2 s; relative gap otherwise.
- Improvement broken down by size, flexibility, outage severity and due-date profile (descriptive; one scenario per cell).
- Runtime per method; peak worker RSS; minimum available RAM; realised sampling intervals.
- Reassignment and move counts; engineering failures and fallback reasons (all listed).

## 5. Use of results
Results inform only the proposed final configurations for Milestone 3. That proposal follows these rules:
- **Keep easy cases.** A configuration is never dropped because heuristics already do well there, or because CP-SAT does poorly or well.
- A configuration may be dropped only for **feasibility** reasons, judged against the resource policy: generation or evaluation not completing within the limits.
- Any change to scenario parameters proposed for Milestone 3 is a proposal for independent review. It is not applied in Milestone 2.

No held-out instance is generated, no final protocol is frozen, and the success thresholds are unchanged.
