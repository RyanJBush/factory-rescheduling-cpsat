"""The evidence verifier accepts the saved evidence and notices changed and missing files."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("verify_evidence", ROOT / "scripts" / "verify_evidence.py")
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)


def test_saved_evidence_passes(capsys):
    assert verify.main() == 0
    assert "All checks passed" in capsys.readouterr().out


def test_changed_line_ending_and_missing_file_are_reported(tmp_path):
    name = "evidence/m3/frozen.json"
    expected = {name: verify.recorded_hashes()["Held-out evaluation"][name], "gone.json": "0"}
    (tmp_path / "evidence/m3").mkdir(parents=True)
    copy = tmp_path / name
    copy.write_bytes((ROOT / name).read_bytes())
    assert verify.differences(expected, tmp_path) == ["gone.json: missing"]
    copy.write_bytes(copy.read_bytes().replace(b"\n", b"\r\n"))
    assert verify.differences(expected, tmp_path) == [f"{name}: changed", "gone.json: missing"]


def test_changed_manifest_analysis_or_emptied_record_is_reported(tmp_path):
    """Without fixed values for these files, a consistent edit of a record and its files would pass."""
    for name in verify.PINNED:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    assert verify.differences(verify.PINNED, tmp_path) == []
    (tmp_path / "evidence/m3/primary_sha256.json").write_text('{"sha256": {}}')
    for name in ("docs/M3_HELD_OUT_MANIFEST.json", "evidence/m3_analysis/heldout_primary.json"):
        (tmp_path / name).write_bytes((tmp_path / name).read_bytes().replace(b"1", b"2", 1))
    assert len(verify.differences(verify.PINNED, tmp_path)) == 3
