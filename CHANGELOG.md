# Changelog

## 1.0.0
- Held-out benchmark: 96 scenarios, rules fixed in advance, evidence and independent recalculation.
- Local interactive demo with all 96 scenarios and an optional live mode.
- `scripts/verify_evidence.py` checks the published results without optimizing.
- Statement of what the disruption budget does not limit: changes of machine and the number of moved operations.
- Evidence stored byte for byte; 59 files restored to their original line endings.
- After the benchmark: `run_heldout.py` refuses cleanly in a repository without the development history.
- MIT license.
- CI for Ubuntu and Windows, linting, documentation.

## Before 1.0.0
- Exact tardiness in the model, and separate accounting for solver values (after an error found in the development run).
- Development evaluation, second rule (EDD), fallback to the best admissible heuristic.
- Pilot: model, validator, resource limits.
