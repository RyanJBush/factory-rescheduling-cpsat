# Reproducibility

## What can be reproduced

| Goal | Command | Expected |
|---|---|---|
| Published statistics from saved data | `python scripts/verify_evidence.py` | "All checks passed", mean 4.7513 |
| Also recalculate both heuristics | `python scripts/independent_check.py evidence/m3 evidence/m3_timing_repeat docs/M3_HELD_OUT_MANIFEST.json evidence/m3_analysis evidence/m3_timing_analysis check.json --heuristics` | `"inconsistencies": []` in the output |
| Behaviour of the code | `python -m pytest -q` | all tests pass |
| One new scenario | `python demo/server.py`, view "Try a new scenario" | a checked schedule |

`independent_check.py` uses only the standard library and does not load the optimizer.

**Not bit-for-bit reproducible:** solves that stop at the 2-second limit. A faster or slower computer can find a different schedule. Proven optimal values do not change. The benchmark is therefore preserved as evidence, and its runner refuses to start again over existing results.

## Integrity of the evidence

- SHA-256 values are recorded for the original and corrected development runs and all 265 files of the final run.
- `.gitattributes` turns off line-ending conversion for `evidence/` and `instances/`.
- Git had converted 59 older files from CRLF to LF when they were committed. They now have their original bytes again. No value changed. Both hashes per file: `evidence/line_ending_restoration.json`.
- The 15 source files used in the benchmark are compared with the hashes recorded before it.
- Commit IDs named in the evidence and in older documents belong to the development repository. The published repository starts from its final state, so those commits are not in it. The hashes above do not depend on them.

## Environment

The benchmark ran on Windows 11, Python 3.12.5 and OR-Tools 9.15.6755. `requirements.txt` pins every package. Tests also ran on Python 3.13 (Windows) and on Ubuntu 24.04 in WSL with Python 3.12. Logs: `evidence/m4_checks/`.

## Troubleshooting

| Problem | Solution |
|---|---|
| `verify_evidence.py` reports "changed" files | Line endings were converted, usually by an editor or a ZIP tool. Clone again with Git. |
| No matching version of a package | Use Python 3.12 or 3.13 (64-bit). |
| Port 8000 is in use | `python demo/server.py --port 8080` |
| "This view needs the local server" | The page was opened as a file. Start `python demo/server.py`. |
| Live mode says a solve is running | It handles one request at a time. Wait up to 12 seconds. |
| An experiment runner refuses to start | Less than 3 GiB of memory is free. That is intended; tests and demo do not need it. |
| Linux: a kill report lists a process as alive | The process is dead, but its parent had not collected it yet (a zombie). It disappears when the parent ends. The supervisor is frozen with the experiment, so this wording was not changed. |
| WSL: a solver test fails now and then with UNKNOWN or "not OPTIMAL" | The clock inside WSL can jump by several seconds, and the solver's time limit then ends too early. Seen on one computer: in 6,770 repeated solves, all 3 early stops coincided with a clock jump (`evidence/m4_checks/wsl_clock_test.txt`). With a steady clock, 12 of 12 repeats of the affected tests passed. Restarting WSL did not help on that computer. Run the test again. |
