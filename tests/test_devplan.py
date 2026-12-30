"""Development design: seed partitions, design size, and a smoke test of the worker on a NON-development seed."""
import importlib.util
import json
from pathlib import Path

from frs import devplan
from frs.generator import BASE_SEED, PILOT_DESIGN


def test_design_and_seed_partitions_are_disjoint():
    sc = list(devplan.dev_scenarios())
    assert len(sc) == 20 and sum(s[-1] == "dev" for s in sc) == 16 and sum(s[-1] == "stress" for s in sc) == 4
    dev_seeds = {s[5] for s in sc}
    pilot = {BASE_SEED + 1000 * i for i in range(len(PILOT_DESIGN))}
    assert len(dev_seeds) == 20 and not dev_seeds & pilot and 900_000_001 not in dev_seeds
    assert all(devplan.DEV_BASE_SEED <= s < devplan.HELD_OUT_RESERVED_BASE for s in dev_seeds)
    assert len({s[0] for s in sc}) == 20


def test_worker_generate_and_evaluate_smoke(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("dev_worker", Path(__file__).resolve().parents[1] / "scripts" / "dev_worker.py")
    w = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(w)
    fake = [("smoke_small", "small", "high", "short", "tight", 123, "dev")]  # seed outside every partition
    monkeypatch.setattr(w, "dev_scenarios", lambda: iter(fake))
    inst, run = tmp_path / "inst", tmp_path / "run"
    assert w.generate(inst) == 0 and w.evaluate(inst, run) == 0
    row = json.loads((run / "results.jsonl").read_text().splitlines()[0])
    assert row["final_valid"] and row["final_admissible"] and row["due_profile"] == "tight"
    assert row["A"]["admissible"] and row["unconstrained_valid"]
    sc = json.loads((inst / "smoke_small.json").read_text())
    assert sc["original_objective"] == "lexicographic" and sc["instance"]["meta"]["due_profile"] == "tight"


def test_evaluate_refused_before_generation_without_gate_record(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("run_dev", Path(__file__).resolve().parents[1] / "scripts" / "run_dev.py")
    rd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rd)
    monkeypatch.setattr(rd, "EV", tmp_path / "ev")
    monkeypatch.setattr(rd, "INST", tmp_path / "inst")
    monkeypatch.setattr(rd, "RUN", tmp_path / "ev" / "dev_run")
    assert rd.main("evaluate") == 5
    assert not (tmp_path / "ev").exists()  # no gate record, no run directory
    (tmp_path / "inst").mkdir()
    (tmp_path / "ev" / "dev_generation").mkdir(parents=True)
    (tmp_path / "ev" / "dev_generation" / "supervision.json").write_text(json.dumps({"returncode": -9, "abort": "x"}))
    assert rd.main("evaluate") == 5 and not list((tmp_path / "ev").glob("dev_gate_*"))
