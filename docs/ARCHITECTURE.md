# Architecture

## Modules in `src/frs`

| Module | Responsibility |
|---|---|
| `model`, `generator` | Data types; synthetic scenarios from a seed |
| `outage` | Classifies operations at the outage: completed, frozen, interrupted, open |
| `repair`, `dispatch` | Right-shift repair (A) and earliest due date rule (B) |
| `solver` | CP-SAT models for the original schedule and for rescheduling |
| `validator` | Recalculates everything from raw data; imports nothing else from `frs` |
| `accounting` | Compares the solver's values with recalculated ones |
| `pipeline` | The decision: rules, budget, solve, checks, selection, reason for a fallback |
| `policy`, `resources`, `supervisor` | Memory and disk limits; runs a worker process and stops it at a limit |
| `heldout`, `heldout_stats` | Plan, seeds and statistics of the final benchmark |
| `devplan`, `devstats`, `bruteforce` | Development plan and statistics; exhaustive reference solver |

## Decisions and their reasons

- **The disruption limit is a constraint, not a penalty.** A weight between tardiness and movement would need a price that nobody can justify here. The movement of the simplest repair is a limit that always has a solution. It counts shifted minutes only, not changes of machine.
- **The validator is separate.** A mistake shared by solver and check would stay invisible. The validator works on plain dictionaries and derives the outage classification again.
- **Fallback to the best admissible heuristic.** A time-limited solver can return nothing or something unusable. The system always has a checked schedule.
- **A hint is not a guarantee.** CP-SAT receives the schedule of the best admissible heuristic as a hint. It may still end with a worse one, so the comparison happens afterwards.
- **One process per batch, supervised.** The benchmark ran on a laptop with little free memory. Before each batch the runner requires 3 GiB of free memory and 2 GiB of disk. It samples every 50 ms and stops the worker when free memory falls below 2.25 GiB. Refused and aborted runs are saved as well. See [resource policy](RESOURCE_POLICY.md).

## Demo

`demo/build_data.py` turns the saved evidence into `demo/static/data.js`. `verify_evidence.py` checks that this file is current. `demo/server.py` serves the page on the local computer only. In live mode it solves one scenario at a time, with fixed choices, a 2 s rescheduling limit and up to 10 s for the original plan. It writes no files, and its seeds are not used by any benchmark.
