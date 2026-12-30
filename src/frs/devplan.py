"""Milestone 2 development scenario design (pre-registered in docs/DEV_EVALUATION_PLAN.md before any run).

Seed partitions (disjoint by construction; checked in tests):
  Milestone 1 pilot           20_261_211 + 1000 k   (k < 8)
  Milestone 1 characterization 900_000_001
  M2 development (this file)  300_000_000 + 1000 k  (k < 1000)
  Held-out (M3)               reserved 700_000_000 + 1000 k; NOT generated in Milestone 2
"""
from __future__ import annotations

DEV_BASE_SEED = 300_000_000
HELD_OUT_RESERVED_BASE = 700_000_000  # documented reservation only; never used in Milestone 2

DEV_DESIGN = [(s, f, o, d) for s in ("small", "medium") for f in ("low", "high")
              for o in ("short", "long") for d in ("standard", "tight")]
STRESS_DESIGN = [("large", f, o, "standard") for f in ("low", "high") for o in ("short", "long")]

GENERATION_TIMEOUT_S = 600.0   # phase-specific supervisory timeout (20 originals, each <= 10 s wall cap)
EVALUATION_TIMEOUT_S = 240.0   # 20 scenarios x (2 s budgeted solve + 2 s unconstrained diagnostic) + overhead


def dev_scenarios():
    """Yield (name, size, flex, outage_level, due_profile, seed, set_name); index k fixes the seed."""
    design = [(x, "dev") for x in DEV_DESIGN] + [(x, "stress") for x in STRESS_DESIGN]
    for k, ((s, f, o, d), set_name) in enumerate(design):
        prefix = "dev" if set_name == "dev" else "stress"
        yield f"{prefix}_{k + 1:02d}_{s}_{f}_{o}_{d}", s, f, o, d, DEV_BASE_SEED + 1000 * k, set_name
