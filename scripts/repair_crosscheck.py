"""Solver-free cross-check of repair tardiness and D_max on the eight saved pilot scenarios.

NOT the pilot: no CP-SAT is called. Runs classify -> right-shift repair -> independent validator only,
and compares with the reviewer's independently reproduced diagnostics.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from frs.model import Instance  # noqa: E402
from frs.outage import classify  # noqa: E402
from frs.repair import right_shift  # noqa: E402
from frs.validator import validate_revised  # noqa: E402

REVIEWER = {"pilot_01": (50, 274), "pilot_02": (141, 500), "pilot_03": (0, 110), "pilot_04": (15, 124),
            "pilot_05": (102, 304), "pilot_06": (561, 1677), "pilot_07": (27, 323), "pilot_08": (183, 1386)}

rows = []
for p in sorted((ROOT / "instances" / "pilot").glob("pilot_*.json")):
    sc = json.loads(p.read_text())
    key = p.name[:8]
    ctx = classify(Instance.from_dict(sc["instance"]), sc["original"], sc["outage"])
    rep = right_shift(ctx)
    v = validate_revised(sc["instance"], sc["original"], sc["outage"], rep)
    t, d = v["metrics"].get("total_tardiness"), v["metrics"].get("stability")
    rt, rd = REVIEWER[key]
    rows.append({"id": key, "repair_valid": v["valid"], "repair_tardiness": t, "d_max": d,
                 "reviewer_tardiness": rt, "reviewer_d_max": rd, "agree": (t, d) == (rt, rd),
                 "n_reschedulable": len(ctx.U)})
out = {"note": "Solver-free repair cross-check; not the official pilot (pilot blocked at entry gate).",
       "all_agree": all(r["agree"] for r in rows), "all_repairs_valid": all(r["repair_valid"] for r in rows),
       "total_repair_tardiness": sum(r["repair_tardiness"] for r in rows), "rows": rows}
(ROOT / "evidence" / "repair_crosscheck.json").write_text(json.dumps(out, indent=2))
for r in rows:
    print(r["id"], r["repair_valid"], r["repair_tardiness"], r["d_max"], "agree" if r["agree"] else "DIFF")
print("ALL_AGREE" if out["all_agree"] else "DISCREPANCY", "total", out["total_repair_tardiness"])
