"""Read-only preflight for an owner-launched development phase. Runs nothing and records no gate attempt.

  python scripts/dev_preflight.py generate|evaluate

The binding gate is still the recorded one inside run_dev.py; this check only avoids spending an attempt that
would be refused, and stops a second launch of a phase that already has output.
Exit code: 0 ready | 2 RAM or disk below the entry gate | 3 phase already has output | 5 prerequisite missing
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_dev  # noqa: E402  (also puts src on the path)

from frs import policy  # noqa: E402
from frs.devplan import dev_scenarios  # noqa: E402
from frs.resources import snapshot  # noqa: E402


def generation_accounted() -> tuple[bool, str]:
    """Clean supervision record plus exactly one log row per planned scenario (failures are allowed, gaps are not)."""
    ok, why = run_dev.generation_complete()
    if not ok:
        return False, why
    try:
        rows = [json.loads(x) for x in (run_dev.INST / "generation_log.jsonl").read_text().splitlines() if x.strip()]
        ids, failed = sorted(r["id"] for r in rows), [r["id"] for r in rows if not r["ok"]]
    except (OSError, ValueError, KeyError) as exc:
        return False, f"generation log unreadable ({type(exc).__name__})"
    if ids != sorted(s[0] for s in dev_scenarios()):
        return False, "the generation log does not list every planned scenario exactly once"
    return True, f"{len(ids) - len(failed)} scenarios generated, {len(failed)} documented failures {failed}"


def main(phase: str) -> int:
    if phase not in ("generate", "evaluate"):
        raise SystemExit(f"unknown phase {phase}")
    out = [run_dev.INST, run_dev.EV / "dev_generation"] if phase == "generate" else [run_dev.RUN]
    if any(p.exists() for p in out):
        print(f"STOP: {phase} already has output. Do not run it again; return the existing files for review.")
        return 3
    if phase == "evaluate":
        ok, why = generation_accounted()
        print(("Generation: " if ok else "STOP: ") + why)
        if not ok:
            return 5
    m = snapshot(str(run_dev.ROOT))
    gate = policy.entry_check(m["available_ram_bytes"], m["free_disk_bytes"])
    print(f"Available RAM {m['available_ram_gib']} GiB (need {policy.ENTRY_MIN_AVAILABLE_GIB}); "
          f"free disk {m['free_disk_gib']} GiB (need {policy.ENTRY_MIN_DISK_GIB})")
    if not gate["passed"]:
        print("STOP: below the entry gate. Nothing was started and no gate attempt was recorded.")
        return 2
    print(f"READY: {phase}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
