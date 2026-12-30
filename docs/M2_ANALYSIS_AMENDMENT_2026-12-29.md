# Amendment to the Milestone 2 development analysis (2026-12-29)

**Scope:** analysis and reporting only. The pre-registration, `docs/DEV_EVALUATION_PLAN.md`, is not edited. It and `devplan`, `policy`, `generator` and `solver` are identical to `fa9407a`.

**Timing:** made before any development result existed. At the time of writing, `instances/dev/`, `evidence/m2/dev_generation/` and `evidence/m2/dev_run/` do not exist, and all nine gate attempts were refusals.

**Authorisation:** independent review of the 2026-12-29 recovery handoff.

| Change | Why it was needed | Effect on the primary analysis |
|---|---|---|
| All 20 planned scenarios are accounted for | Plan §1 requires failures to be reported and kept in the denominator; the script dropped them | None for a complete run |
| t critical values for n = 2..20 | The interval disappeared silently for n other than 4, 16 and 20 | Same method; df 15 still uses 2.131 |
| Safe output for empty and partial runs | The script crashed with zero results | None |
| Relative gap of the solver incumbent | Required by plan §4 but missing | None; secondary |
| Fallback and engineering-failure reasons | The null reason was counted incorrectly; engineering reasons were not aggregated | None |
| Original-solve termination class | Exposes wall-cap reproducibility risk | None; no scenario is excluded for it |
| Stricter integrity checks; failing observations are excluded and reported | Invalid observations previously stayed in the means | Changes a result only if evidence is invalid |
| Improvement split by `h*` = A or B | Requested by the reviewer | None. **Added after pre-registration; exploratory and descriptive** |

**Unchanged:** primary quantity, comparator, 95% t-interval, success thresholds, scenarios, seeds, budgets, heuristics and resource limits.

**Added tool:** `scripts/dev_preflight.py`, a read-only check for the owner's launch. It does not replace the recorded entry gate in `run_dev.py`.
