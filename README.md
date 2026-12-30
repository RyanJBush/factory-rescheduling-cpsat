# Factory rescheduling after a machine outage

A machine outage can leave a factory's production schedule infeasible. This project uses Google OR-Tools CP-SAT to repair disrupted schedules while minimizing total job tardiness under a fixed start-time disruption budget. *Tardiness* is the number of minutes a job finishes past its deadline; a job that is on time has 0.

Across 96 held-out synthetic scenarios, the scheduling system reduced average tardiness by 4.75 simulated minutes per job compared with the best admissible heuristic. It improved 82 of 96 schedules while respecting the disruption budget in every evaluated scenario. An independent validator checks every schedule, and the rules of the benchmark were fixed before it ran.

![Demo: a schedule before and after a machine outage](docs/images/demo.gif)

## Result

The comparison is with the best *admissible* heuristic: the better of right-shift repair and an earliest-due-date rule (EDD), counting only schedules within the disruption budget.

| Measure | Value |
|---|---|
| Tardiness saved per job, mean (primary measure) | **4.75 minutes** (95% interval 3.62 to 5.88) |
| Tardiness saved per job, median | 2.63 minutes |
| Total tardiness, all scenarios added | 21,218 to 14,807 minutes (**30.2% less**; calculated afterwards) |
| Strictly better schedule | 82 of 96 scenarios |
| No improvement possible within the budget (proven) | 14 of 96 |
| Decision time, median and maximum | 0.05 s and 2.02 s |

The success criterion was a mean of at least 1 minute and an interval above 0. It was met. The system cannot have more tardiness than the best admissible heuristic, because it falls back to it. So the size of the gain says more than the fact that the criterion was met.

**What this does not show.** The data is generated, not from a factory. The comparison is with two simple heuristics, not with a strong local search or a commercial scheduler. EDD without the budget is not beaten everywhere: it broke the budget in 63 of 96 scenarios, and in 7 of those it had less tardiness than the final schedule. The new schedule usually moves some work to other machines (76 of the 82 improved schedules), which right-shift repair never does. Details: [results and how to read them](docs/RESULTS.md).

## Quick start

Python 3.12 or 3.13. No account, GPU or paid service.

```
git clone https://github.com/RyanJBush/factory-rescheduling-cpsat.git
cd factory-rescheduling-cpsat
python -m venv .venv
```

Activate the environment with `.venv\Scripts\activate` on Windows or `source .venv/bin/activate` on Linux. Then:

```
python -m pip install -r requirements.txt
python demo/server.py
```

Open http://127.0.0.1:8000. The saved scenarios also work without a server: open `demo/static/index.html`.

| Command | What it does | Time |
|---|---|---|
| `python scripts/verify_evidence.py` | Checks the published numbers from the saved evidence, without optimizing | 2 s |
| `python -m pytest -q` | Runs all tests | about 2 min |

## How it works

```mermaid
flowchart LR
    P[Original schedule] --> C[Classify work at the outage:<br>done, running, lost, open]
    C --> A[Right-shift repair]
    A -->|"its total movement = budget"| S[CP-SAT model]
    C --> B[Earliest due date rule]
    A --> H[Best admissible heuristic]
    B --> H
    H -->|hint| S
    S --> V{Independent validator:<br>valid, in budget,<br>strictly better?}
    V -->|yes| N[Use CP-SAT schedule]
    V -->|no| F[Use best heuristic]
```

1. **Classify.** Finished and running work stays. Work interrupted on the failed machine is lost and starts again. All other work can move.
2. **Two simple methods.** *Right-shift* keeps every machine and sequence and only delays work. *Earliest due date* (EDD) builds a new schedule and may change machines.
3. **Budget.** The total shift of start times in the right-shift repair is the limit for every other schedule. The number of moved operations and changes of machine are not limited.
4. **Optimize.** CP-SAT gets at most 2 seconds and one worker thread.
5. **Check and decide.** The validator shares no code with the solver. The CP-SAT schedule is used only if it is valid, within the budget and strictly better.

The model, for open operations $o$, machines $m$ and jobs $j$:

$$\min \sum_j T_j \quad \text{with } T_j = \max(0, C_j - d_j), \quad \sum_o |S_o - S^0_o| \le D_{\max}$$

Each operation gets one eligible machine, machines process one operation at a time, job steps keep their order, and the failed machine is blocked until it returns. Full version: [formulation](docs/FORMULATION.md), [rules](docs/BASELINES.md).

## An error the checks caught

In the development run, CP-SAT sometimes reported more tardiness than its own schedule had. The validator rejected those schedules, and the system fell back to a heuristic.

- **Cause in the model:** tardiness was only bounded from below. A solve stopped early could return a value that was too high. It is now an exact maximum.
- **A second, smaller effect:** even with the exact model, the reported objective of an early-stopped solve can be higher than the value of its own variables. This was observed; the reason inside the solver is a hypothesis, and no OR-Tools bug is claimed.
- **Now:** every value is recalculated from the schedule, both numbers are stored, and only this one harmless case is accepted.

The original run is kept unchanged next to the corrected one. [Full record](docs/M2C_TARDINESS_CORRECTION_2026-12-29.md).

## Repository

| Path | Content |
|---|---|
| `src/frs/` | Model, rules, solver, validator, decision, statistics, supervisor |
| `demo/` | Local web page, Python standard library only |
| `evidence/`, `instances/` | Raw results of every run, including failed and refused ones |
| `scripts/` | Experiment runners, analysis, independent checks |
| `docs/` | [Architecture](docs/ARCHITECTURE.md), [results](docs/RESULTS.md), [reproducibility and troubleshooting](docs/REPRODUCIBILITY.md), [pre-registration](docs/M3_HELD_OUT_EVALUATION_PLAN.md) (kept unedited, still headed "draft"), [all documents](docs/README.md) |

## Tests

565 tests cover the model against exhaustive search on tiny instances, hand-calculated schedules, random schedules, deliberately broken schedules, statistics against separate calculations, resource limits, failure handling and the demo. CI is set up for Ubuntu and Windows. It reads the saved evidence and never reruns the benchmark.

## Limitations

- Synthetic scenarios: 8 or 16 jobs, 4 or 6 machines, one outage of known length, all jobs equally important.
- In 23 of 96 scenarios the solver stopped at its time limit without proving that its schedule is the best possible.
- Time-limited solves can differ slightly between computers and runs. In a repeat of 16 scenarios, one differed, by one minute.
- The rules of the benchmark were fixed in a local Git commit without an outside timestamp. That commit is in the development history, not in this repository. A rehearsal with other seeds of the same combinations had been seen before.
- The budget counts minutes of shifted start times. It does not limit changes of machine or the number of moved operations. In 60 of the 82 improved schedules more start times changed than in right-shift repair.

## Possible next steps

A stronger comparison (local search), uncertain outage length, several outages, and setup times.

## License

[MIT](LICENSE) for the code, documentation and data.

## Built with

[OR-Tools](https://developers.google.com/optimization) (Apache 2.0), [psutil](https://github.com/giampaolo/psutil) (BSD 3-Clause), [pytest](https://pytest.org) (MIT).

Developed with AI-assisted engineering tools, including Claude Code and ChatGPT, for implementation, debugging, experimental design and independent review.
