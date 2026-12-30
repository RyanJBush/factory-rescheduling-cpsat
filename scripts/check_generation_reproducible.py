"""Regenerate every pilot scenario in memory and compare the substantive content (instance, original
schedule, outage, original metrics) with the saved files. Timing fields are excluded by design."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.generator import make_scenario, pilot_scenarios  # noqa: E402

KEYS = ("instance", "original", "outage", "original_metrics", "seed", "generator_config")


def main():
    report = {}
    for name, s, f, o, seed in pilot_scenarios():
        saved = json.loads((ROOT / "instances" / "pilot" / f"{name}.json").read_text())
        fresh = json.loads(json.dumps(make_scenario(s, f, o, seed, name, original_objective="legacy_h_plus_1")))
        diff = [k for k in KEYS if saved[k] != fresh[k]]
        report[name] = {"identical": not diff, "differing_keys": diff,
                        "orig_status_saved": saved["original_solve"]["status"], "orig_status_fresh": fresh["original_solve"]["status"]}
        print(name, report[name])
    out = {"all_identical": all(r["identical"] for r in report.values()), "scenarios": report}
    dest = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "evidence" / "generation_reproducibility.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, indent=2))
    print("ALL_IDENTICAL" if out["all_identical"] else "DIFFERENCES FOUND")
    return 0 if out["all_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
