"""Record (``record``) or verify (``verify``) SHA-256 of the eight saved pilot instances.

The reference file evidence/pilot_instance_hashes.json was recorded at commit e6d1393, before any
Milestone 1 recovery change, and must never be regenerated afterwards.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "evidence" / "pilot_instance_hashes.json"


def current() -> dict:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "instances" / "pilot").glob("pilot_*.json"))}


def main(mode: str) -> int:
    cur = current()
    if mode == "record":
        if REF.exists():
            print("refusing to overwrite existing reference hashes")
            return 1
        REF.write_text(json.dumps({"recorded_at_commit": sys.argv[2], "sha256": cur}, indent=2))
        print(f"recorded {len(cur)} hashes")
        return 0
    ref = json.loads(REF.read_text())["sha256"]
    ok = cur == ref
    print(f"{len(cur)} instances; byte-identical to reference: {ok}")
    for k in sorted(set(ref) | set(cur)):
        if ref.get(k) != cur.get(k):
            print("  MISMATCH", k)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
