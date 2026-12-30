"""Check the published results from the saved evidence. No optimization is run and nothing in the repository is changed.

    python scripts/verify_evidence.py

1. The hash records, protocol, manifest and published analysis against values fixed in this file. Then all recorded evidence
   against those records. (Unrecorded extra files are reported only for the held-out run and its timing repeat.)
2. Frozen source files against the hashes in the experiment manifest (line endings ignored).
3. Independent recalculation of the held-out result, compared with the published analysis.
4. The data file of the demo against the evidence.
Exit code 0: everything agrees. 1: something differs (listed).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# The hash records themselves, the protocol, the manifest and the published analysis. Everything else is checked against these.
PINNED = {
    "evidence/pilot_instance_hashes.json": "c67fa1d0da57f7390f8119845b09e4354adfb9bfa63c9ce5b349166d5bd8aa87",
    "evidence/line_ending_restoration.json": "972bb3ac4a3cce87da5cadd4f4887dc8ad4027102345002a2d45d8a085ef31f8",
    "evidence/m2c/original_evidence_sha256.json": "362dd4b7be4fe3dccdb185bea0d475c41a43bf4ddba15fd74638eaa3ceb1502c",
    "evidence/m2c/corrected_eval_sha256.json": "fa6810035616785b074760c05128b4c9bb109349f27af1bec525d1d024a889a9",
    "evidence/m3/primary_sha256.json": "0b2038ea645687ebb803f482bfc9670dc32d97d1757c0395551de0b0f369212f",
    "evidence/m3_timing_repeat/evaluation/complete.json": "45395053d26f621b7058a3c8ebfc6e9d3626509029ff33af7be8570e5fa2d396",
    "docs/M3_HELD_OUT_EVALUATION_PLAN.md": "4a416d21aabf2b8a5a7287f3c318f5bcc4676583ccf954050dd28cc15c4e0af3",
    "docs/M3_HELD_OUT_MANIFEST.json": "d92b184b2778422034b5f5f1653aa7c7c3eb64ec2dc401f199f68144c61fbabd",
    "evidence/m3_analysis/heldout_primary.csv": "f59954949957fa05e97104b69ad7149fa625b18bf04afde66151256b6d78e0f8",
    "evidence/m3_analysis/heldout_primary.json": "aa9c4c4574df699a8b50e37c077c81fcd752531479d876c014453af47c7a02f8",
    "evidence/m3_timing_analysis/heldout_repeat.csv": "048c2411aee2ac99f282bacb8d204e03bad14c9d8d0d1f069e68debd36badc87",
    "evidence/m3_timing_analysis/heldout_repeat.json": "12dd1fbae070bd93a418fbde825ffcab8b7eb066161a0c39028e59aa20250ebd",
}


def load(path: str) -> dict:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def recorded_hashes(root: Path = ROOT) -> dict[str, dict[str, str]]:
    """{group: {file: expected SHA-256}} from every record in the repository."""

    def read(p):
        return json.loads((root / p).read_text(encoding="utf-8"))

    groups = {
        "Milestone 1 pilot instances": {f"instances/pilot/{f}": h for f, h in read("evidence/pilot_instance_hashes.json")["sha256"].items()},
        "Restored line endings": {f: v["sha256_original_bytes"] for f, v in read("evidence/line_ending_restoration.json")["files"].items()},
        "Development evaluation, original": read("evidence/m2c/original_evidence_sha256.json")["sha256"],
        "Development evaluation, corrected": read("evidence/m2c/corrected_eval_sha256.json")["sha256"],
        "Held-out evaluation": {f"evidence/m3/{f}": h for f, h in read("evidence/m3/primary_sha256.json")["sha256"].items()},
        "Timing repeat": {f"evidence/m3_timing_repeat/{f}": h for f, h in read("evidence/m3_timing_repeat/evaluation/complete.json")["sha256"].items()},
    }
    return groups


def differences(expected: dict[str, str], root: Path = ROOT) -> list[str]:
    out = []
    for name, value in expected.items():
        p = root / name
        if not p.is_file():
            out.append(f"{name}: missing")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != value:
            out.append(f"{name}: changed")
    return out


def frozen_source() -> list[str]:
    sys.path.insert(0, str(ROOT / "src"))
    from frs.heldout import FROZEN_FILES

    saved = load("docs/M3_HELD_OUT_MANIFEST.json")
    recorded = next(v for v in _dicts(saved) if set(FROZEN_FILES) <= set(v))
    return [f"{f}: changed" for f in FROZEN_FILES if hashlib.sha256((ROOT / f).read_bytes().replace(b"\r\n", b"\n")).hexdigest() != recorded[f]]


def _dicts(x):
    if isinstance(x, dict):
        yield x
        for v in x.values():
            yield from _dicts(v)


def recalculation() -> tuple[list[str], str]:
    sys.path.insert(0, str(ROOT / "scripts"))
    import independent_check

    with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
        out = Path(tmp) / "check.json"
        independent_check.main(
            ROOT / "evidence/m3",
            ROOT / "evidence/m3_timing_repeat",
            ROOT / "docs/M3_HELD_OUT_MANIFEST.json",
            ROOT / "evidence/m3_analysis",
            ROOT / "evidence/m3_timing_analysis",
            out,
        )
        r = json.loads(out.read_text(encoding="utf-8"))
    mean, low, high = r["mean_low_high"]["pooled"]
    return r["inconsistencies"], f"n = {r['n_valid']}, mean {mean:.4f}, 95% interval {low:.4f} to {high:.4f}, median {r['median']}, criterion {r['verdict']}"


def main() -> int:
    failed = 0

    def report(name: str, problems: list[str], detail: str = "") -> None:
        nonlocal failed
        failed += bool(problems)
        print(f"{'FAIL' if problems else 'ok  '}  {name}{': ' + detail if detail else ''}")
        for p in problems[:10]:
            print("        " + p)
        if len(problems) > 10:
            print(f"        and {len(problems) - 10} more")

    report("Hash records, protocol and analysis", differences(PINNED), f"{len(PINNED)} files")
    for name, expected in recorded_hashes().items():
        report(name, differences(expected), f"{len(expected)} files")
    report("Frozen source files", frozen_source())
    report("Held-out result recalculated", *recalculation())
    demo = subprocess.run([sys.executable, str(ROOT / "demo" / "build_data.py"), "--check"], capture_output=True, text=True)
    report("Demo data", [] if demo.returncode == 0 else [(demo.stdout + demo.stderr).strip()[-300:]])
    print("\nAll checks passed." if not failed else f"\n{failed} check(s) failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
