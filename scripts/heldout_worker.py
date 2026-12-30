"""Milestone 3 worker for one batch. Started by run_heldout.py only.

  heldout_worker.py generate <manifest> <batch> <gate record> <instances dir>
  heldout_worker.py evaluate <manifest> <batch> <gate record> <instances dir> <run dir>

Uses the frozen generate and evaluate functions of dev_worker.py; only the list of scenarios is replaced. It refuses to
start without the passed gate record of exactly this phase, batch and manifest.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dev_worker  # noqa: E402  (also puts src on the path)

from frs.heldout import batch_rows, load_manifest  # noqa: E402


def scenarios(manifest: dict, batch: int) -> list[tuple]:
    return [tuple(r[k] for k in ("id", "size", "flexibility", "outage_level", "due_profile", "seed", "set")) for r in batch_rows(manifest, batch)]


def main(argv: list[str]) -> int:
    mode, manifest_path, batch, gate_path, *dirs = argv
    gate = json.loads(Path(gate_path).read_text(encoding="utf-8"))
    sha = hashlib.sha256(Path(manifest_path).read_bytes()).hexdigest()
    allowed = {"generate": ("generate",), "evaluate": ("evaluate", "repeat")}[mode]
    if not (gate["passed"] is True and gate["phase"] in allowed and gate["batch"] == int(batch) and gate["manifest_sha256"] == sha):
        print("REFUSED: no matching passed gate record")
        return 6
    rows = scenarios(load_manifest(Path(manifest_path)), int(batch))
    dev_worker.dev_scenarios = lambda: iter(rows)
    return dev_worker.generate(Path(dirs[0])) if mode == "generate" else dev_worker.evaluate(Path(dirs[0]), Path(dirs[1]))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
