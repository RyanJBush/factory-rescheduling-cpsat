"""Milestone 3 held-out plan: configurations, seeds, batches, execution order and the machine-readable manifest.

Pure bookkeeping. Nothing here generates an instance or calls a solver. Pre-registration: docs/M3_HELD_OUT_EVALUATION_PLAN.md.

  k = 16 * replicate_index + configuration_index,  seed = 700_000_000 + 1000 * k,  batch = replicate_index

configuration_index follows devplan.DEV_DESIGN. Within a batch the scenarios run in a fixed random order (own seed), so
that slow drift of the machine is not aligned with the configuration order. The order does not affect which seed a
scenario gets.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import random
from pathlib import Path

from . import generator, policy
from .devplan import DEV_DESIGN, EVALUATION_TIMEOUT_S, GENERATION_TIMEOUT_S, HELD_OUT_RESERVED_BASE
from .pipeline import OBJECTIVE_CLAIM

FROZEN_COMMIT = "bd90fc102353eebcf8d2df31b50ecf099ffb84f5"
FROZEN_FILES = tuple(f"src/frs/{n}.py" for n in (
    "accounting", "devplan", "dispatch", "generator", "model", "outage", "pipeline", "policy", "repair", "resources",
    "solver", "supervisor", "validator")) + ("scripts/dev_worker.py", "requirements.txt")
N_REPLICATES = 6
SEED_STEP = 1000
ORDER_SEED = 31_415_926       # execution order only
BOOTSTRAP_SEED = 27_182_818   # stratified bootstrap only
BOOTSTRAP_DRAWS = 20_000
REHEARSAL_BASE_SEED = 990_000_000
# Seed ranges [first, last + 1) already used or reserved. Held-out seeds must not fall in any other range.
PARTITIONS = {"handcrafted_and_synthetic_tests": (0, 1_000_000), "pilot": (20_261_211, 20_270_000),
              "development": (300_000_000, 301_000_000), "held_out": (700_000_000, 700_096_000),
              "characterization": (900_000_001, 900_000_002), "synthetic_plan_ids": (980_000_000, 981_000_000),
              "rehearsal": (990_000_000, 991_000_000)}
PACKAGES = ("ortools", "numpy", "psutil", "protobuf", "pytest")


def partition_of(seed: int) -> str | None:
    return next((n for n, (lo, hi) in PARTITIONS.items() if lo <= seed < hi), None)


def plan(base_seed: int = HELD_OUT_RESERVED_BASE, n_replicates: int = N_REPLICATES, prefix: str = "ho",
         set_name: str = "held_out") -> list[dict]:
    """All planned scenarios in order of k."""
    rows, m = [], len(DEV_DESIGN)
    for r in range(n_replicates):
        order = list(range(m))
        random.Random(ORDER_SEED + r).shuffle(order)
        for c, (size, flex, outage, due) in enumerate(DEV_DESIGN):
            k = m * r + c
            rows.append({"k": k, "id": f"{prefix}_{k:02d}_r{r}_{size}_{flex}_{outage}_{due}", "configuration_index": c,
                         "replicate_index": r, "batch": r, "position_in_batch": order.index(c), "size": size, "flexibility": flex,
                         "outage_level": outage, "due_profile": due, "seed": base_seed + SEED_STEP * k, "set": set_name})
    return rows


def batch_rows(manifest: dict, batch: int) -> list[dict]:
    """Scenarios of one batch in execution order."""
    return sorted((r for r in manifest["scenarios"] if r["batch"] == batch), key=lambda r: r["position_in_batch"])


def n_batches(manifest: dict) -> int:
    return 1 + max(r["batch"] for r in manifest["scenarios"])


def source_hash(path: Path) -> str:
    """SHA-256 with LF line ends, so that a Windows checkout and the Git blob agree."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def environment() -> dict:
    return {"python": platform.python_version(), "system": platform.system(), **{p: importlib.metadata.version(p) for p in PACKAGES}}


def parameters() -> dict:
    """Frozen settings, read from the frozen modules (never restated by hand)."""
    return {"rescheduling": {"time_limit_s": policy.SOLVER_TIME_LIMIT_S, "workers": policy.SOLVER_WORKERS, "seed": policy.SOLVER_SEED,
                             "tardiness_formulation": "exact", "objective_claim": OBJECTIVE_CLAIM, "heuristics": ["A", "B"]},
            "original_schedule": {"deterministic_limit": generator.ORIGINAL_DET_LIMIT, "wall_cap_s": generator.ORIGINAL_TIME_LIMIT_S,
                                  "seed": generator.ORIGINAL_SEED, "workers": 1, "objective": "lexicographic", "tardiness_formulation": "exact"},
            "resource_policy": policy.as_dict(), "generation_timeout_s": GENERATION_TIMEOUT_S, "evaluation_timeout_s": EVALUATION_TIMEOUT_S}


def build_manifest(root: Path, kind: str = "official", n_replicates: int = N_REPLICATES) -> dict:
    if kind not in ("official", "rehearsal"):
        raise ValueError(kind)
    rows = plan() if kind == "official" else plan(REHEARSAL_BASE_SEED, n_replicates, "reh", "rehearsal")
    return {"kind": kind, "experiment": "Milestone 3 held-out evaluation" if kind == "official" else "REHEARSAL, NOT EVIDENCE",
            "protocol": "docs/M3_HELD_OUT_EVALUATION_PLAN.md", "n_planned": len(rows), "n_configurations": len(DEV_DESIGN),
            "n_batches": 1 + rows[-1]["batch"], "seed_rule": f"seed = {rows[0]['seed']} + {SEED_STEP} * k; k = 16 * replicate_index + configuration_index",
            "order_rule": f"random.Random({ORDER_SEED} + batch).shuffle(range(16)); the resulting positions are listed and binding",
            "bootstrap": {"draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED, "generator": "numpy default_rng (PCG64)"},
            "timing_repeat": {"k": list(range(len(DEV_DESIGN))), "batch": 0}, "parameters": parameters(), "environment": environment(),
            "frozen_commit": FROZEN_COMMIT, "frozen_sources_sha256_lf": {f: source_hash(root / f) for f in FROZEN_FILES}, "scenarios": rows}


def manifest_problems(manifest: dict, root: Path) -> list[str]:
    """Differences between a saved manifest and the code, the frozen sources and the installed environment."""
    out = []
    kind = manifest.get("kind")
    if kind not in ("official", "rehearsal"):
        return [f"unknown manifest kind {kind!r}"]
    want = build_manifest(root, kind, manifest.get("n_batches", 0) or 1)
    out += [f"manifest field {k!r} differs from the code or environment" for k in want if manifest.get(k) != want[k]]
    out += [f"unexpected manifest field {k!r}" for k in manifest if k not in want]
    bad = {partition_of(r["seed"]) for r in manifest.get("scenarios", [])} - {"held_out" if kind == "official" else "rehearsal"}
    if bad:
        out.append(f"seeds outside the {kind} partition: {sorted(map(str, bad))}")
    return out


def load_manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def write_manifest(path: Path, manifest: dict) -> None:
    path.write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8", newline="\n")
