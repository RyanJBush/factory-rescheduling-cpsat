"""Held-out plan, batch runner and analyzer. Everything runs in temporary directories with rehearsal seeds (from
990000000) or without any scenario at all. No held-out scenario is generated, solved or read here."""
import csv
import hashlib
import json
import random
import shutil
import sys
from collections import Counter
from pathlib import Path

import pytest

from frs import devplan, generator, heldout, policy
from frs.generator import pilot_scenarios

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import analyze_heldout as an  # noqa: E402
import run_heldout as rh  # noqa: E402

GIB = 2 ** 30


def ram(gib=8.0):
    return lambda path=None: {"available_ram_bytes": int(gib * GIB), "free_disk_bytes": 50 * GIB, "available_ram_gib": gib, "free_disk_gib": 50.0}


# ---- plan and manifest ---------------------------------------------------------------------------------------
def test_official_plan():
    p = heldout.plan()
    assert len(p) == len({r["id"] for r in p}) == len({r["seed"] for r in p}) == 96
    assert [r["seed"] for r in p] == [700_000_000 + 1000 * k for k in range(96)]
    for r in p:
        assert r["k"] == 16 * r["replicate_index"] + r["configuration_index"] and r["batch"] == r["replicate_index"]
        assert (r["size"], r["flexibility"], r["outage_level"], r["due_profile"]) == devplan.DEV_DESIGN[r["configuration_index"]]
    assert set(Counter(r["configuration_index"] for r in p).values()) == {6}
    assert Counter((r["batch"], r["configuration_index"]) for r in p) == Counter({(b, c): 1 for b in range(6) for c in range(16)})
    assert {r["size"] for r in p} == {"small", "medium"} and {r["set"] for r in p} == {"held_out"}
    assert p == heldout.plan()


def test_seed_partitions_are_disjoint():
    ranges = sorted(heldout.PARTITIONS.values())
    assert all(a[1] <= b[0] for a, b in zip(ranges, ranges[1:]))
    seeds = {r["seed"] for r in heldout.plan()}
    used = {s[-1] for s in pilot_scenarios()} | {s[5] for s in devplan.dev_scenarios()} | {900_000_001}
    assert not seeds & used and {heldout.partition_of(s) for s in seeds} == {"held_out"}
    assert {heldout.partition_of(s) for s in used} == {"pilot", "development", "characterization"}
    assert {heldout.partition_of(r["seed"]) for r in heldout.plan(heldout.REHEARSAL_BASE_SEED)} == {"rehearsal"}


def test_execution_order_is_a_fixed_permutation_that_leaves_seeds_alone():
    m = {"scenarios": heldout.plan()}
    orders = [[r["configuration_index"] for r in heldout.batch_rows(m, b)] for b in range(6)]
    for b, o in enumerate(orders):
        want = list(range(16))
        random.Random(31_415_926 + b).shuffle(want)
        assert o == want and sorted(o) == list(range(16))
    assert len(set(map(tuple, orders))) == 6
    assert orders[0] == [8, 10, 11, 9, 2, 15, 12, 1, 14, 3, 0, 7, 4, 5, 6, 13]  # pinned: guards against a changed shuffle


def test_saved_manifest_is_current_and_changes_are_noticed(monkeypatch):
    """The recorded environment stands in for this computer's, so the test also runs on other systems. A differing one is still noticed."""
    m = heldout.load_manifest(rh.MANIFEST)
    monkeypatch.setattr(heldout, "environment", lambda: dict(m["environment"]))
    assert heldout.manifest_problems(m, ROOT) == [] and m["n_planned"] == 96 and m["scenarios"] == heldout.plan()
    assert not any(k in json.dumps(m) for k in ("durations", "assignments", "outage\""))  # a plan, no data
    for change in ({"scenarios": m["scenarios"][:-1]}, {"scenarios": [{**m["scenarios"][0], "seed": 700_000_001}, *m["scenarios"][1:]]},
                   {"parameters": {**m["parameters"], "evaluation_timeout_s": 999}}, {"extra": 1}, {"kind": "other"},
                   {"environment": {**m["environment"], "ortools": "0"}}, {"frozen_sources_sha256_lf": {}}):
        assert heldout.manifest_problems({**m, **change}, ROOT)


def test_frozen_parameters_and_corrected_method():
    p = heldout.parameters()
    assert p["rescheduling"] == {"time_limit_s": 2.0, "workers": 1, "seed": 12345, "tardiness_formulation": "exact",
                                 "objective_claim": "returned_variables", "heuristics": ["A", "B"]}
    assert p["original_schedule"] == {"deterministic_limit": 2.0, "wall_cap_s": 10.0, "seed": 12345, "workers": 1,
                                      "objective": "lexicographic", "tardiness_formulation": "exact"}
    assert (p["generation_timeout_s"], p["evaluation_timeout_s"]) == (600.0, 240.0)
    r = p["resource_policy"]
    assert (r["ENTRY_MIN_AVAILABLE_GIB"], r["ENTRY_MIN_DISK_GIB"], r["PRECAUTION_MIN_AVAILABLE_GIB"], r["HARD_MIN_AVAILABLE_GIB"],
            r["PRECAUTION_MAX_RSS_MIB"], r["HARD_MAX_RSS_MIB"], r["SAMPLE_INTERVAL_S"]) == (3.0, 2.0, 2.25, 2.0, 512, 1024, 0.05)


def test_official_manifest_cannot_be_used_elsewhere_or_unreviewed(tmp_path):
    with pytest.raises(rh.Refused):
        rh.Experiment(rh.MANIFEST, tmp_path / "m3", tmp_path / "rep")
    with pytest.raises(rh.Refused):
        rh.Experiment(worker=tmp_path / "other.py")
    before = rh.EV.exists()
    for commit in (None, "abc", "0" * 40):
        x = rh.Experiment()
        assert any("reviewed commit" in p for p in x.problems(commit))
        for act in (lambda: x.freeze(commit), lambda: x.launch("generate", 0, commit), lambda: x.finalize(commit)):
            with pytest.raises(rh.Refused) as e:
                act()
            assert e.value.code == 5
    assert rh.EV.exists() == before
    m = tmp_path / "reh.json"
    heldout.write_manifest(m, heldout.build_manifest(ROOT, "rehearsal", 1))
    with pytest.raises(rh.Refused):
        rh.Experiment(m)  # a rehearsal must stay outside the repository


# ---- batch runner with a stub worker ---------------------------------------------------------------------------
STUB = '''
import json, sys, time
from pathlib import Path
mode, manifest, b, gate, inst, *run = sys.argv[1:]
here = Path(__file__).parent
with open(here / "started.txt", "a") as fh: fh.write(f"{mode} {b}\\n")
fault = (here / "fault.txt").read_text() if (here / "fault.txt").exists() else ""
ids = [r["id"] for r in sorted((r for r in json.load(open(manifest))["scenarios"] if r["batch"] == int(b)), key=lambda r: r["position_in_batch"])]
if fault == "sleep": time.sleep(20)
if fault == "partial": ids = ids[:5]
if fault == "swapped": ids = ids[::-1]
if mode == "generate":
    d = Path(inst); d.mkdir(parents=True)
    for i in ids:
        (d / f"{i}.json").write_text("{}")
        with open(d / "generation_log.jsonl", "a") as fh: fh.write(json.dumps({"id": i, "ok": True}) + "\\n")
else:
    d = Path(run[0]); (d / "results").mkdir()
    for i in ids:
        (d / "results" / f"{i}_result.json").write_text("{}")
        with open(d / "results.jsonl", "a") as fh: fh.write(json.dumps({"id": i}) + "\\n")
    if fault == "extra": (d / "results" / "other_result.json").write_text("{}")
if fault == "crash": sys.exit(3)
'''


class Lab:
    def __init__(self, tmp, batches=2):
        self.tmp, self.worker, self.manifest = tmp, tmp / "stub.py", tmp / "manifest.json"
        self.worker.write_text(STUB)
        heldout.write_manifest(self.manifest, heldout.build_manifest(ROOT, "rehearsal", batches))

    def x(self, gib=8.0, check=lambda *a, **k: None):
        return rh.Experiment(self.manifest, self.tmp / "m3", self.tmp / "rep", worker=self.worker, probe=ram(gib), in_run_check=check)

    def fault(self, kind):
        (self.tmp / "fault.txt").write_text(kind)

    def started(self):
        f = self.tmp / "started.txt"
        return f.read_text().split("\n")[:-1] if f.exists() else []

    def primary(self):
        assert self.x().freeze(None) == 0
        assert [self.x().launch(*s) for s in self.x().steps] == [0] * len(self.x().steps)


def refused(fn, code):
    with pytest.raises(rh.Refused) as e:
        fn()
    assert e.value.code == code, e.value
    return str(e.value)


@pytest.fixture
def lab(tmp_path):
    return Lab(tmp_path)


def test_complete_sequence_and_no_repetition(lab):
    refused(lambda: lab.x().launch("generate", 0), 5)  # not frozen
    assert lab.x().freeze(None) == 0
    refused(lambda: lab.x().freeze(None), 3)
    refused(lambda: lab.x().launch("evaluate", 0), 3)
    refused(lambda: lab.x().launch("generate", 1), 3)
    assert lab.x().launch("generate", 0) == 0
    refused(lambda: lab.x().launch("generate", 0), 3)
    refused(lambda: lab.x().launch("evaluate", 0), 3)  # all instances are fixed before the first outcome
    assert lab.x().launch("generate", 1) == 0 and lab.x().launch("evaluate", 0) == 0
    refused(lambda: lab.x().launch("evaluate", 0), 3)
    refused(lambda: lab.x().finalize(), 3)
    refused(lambda: lab.x().launch("repeat", 0), 5)
    assert lab.x().launch("evaluate", 1) == 0
    refused(lambda: lab.x().launch("repeat", 0), 5)  # completed, but not finalized
    assert lab.x().finalize() == 0
    refused(lambda: lab.x().finalize(), 3)
    refused(lambda: lab.x().launch("evaluate", 1), 3)
    primary = lab.x().primary_files()
    assert lab.x().launch("repeat", 0) == 0
    refused(lambda: lab.x().launch("repeat", 0), 3)
    assert lab.started() == ["generate 0", "generate 1", "evaluate 0", "evaluate 1", "evaluate 0"]
    assert lab.x().primary_files() == primary and lab.x().verify_final() == [] and lab.x().verify_step("repeat", 0) == []
    assert not lab.x().instances(0).is_relative_to(lab.tmp / "rep") and not list((lab.tmp / "rep").rglob("instances"))
    assert not lab.x().lock.exists()


def test_refused_gate_starts_nothing_is_kept_and_allows_a_documented_relaunch(lab):
    lab.x().freeze(None)
    assert lab.x(gib=2.99).launch("generate", 0) == 2
    x = lab.x()
    first = x.gates("generate", 0)[0]
    content = first.read_bytes()
    assert lab.started() == [] and x.state("generate", 0) == "refused" and not x.out("generate", 0).exists() and not x.instances(0).exists()
    refused(lambda: x.launch("generate", 0), 5)  # no explanation given
    refused(lambda: x.launch("generate", 0, note="  "), 5)
    assert lab.x(gib=2.0).launch("generate", 0, note="closed a browser") == 2
    assert x.launch("generate", 0, note="more memory free") == 0
    assert first.read_bytes() == content
    g = [json.loads(p.read_text()) for p in x.gates("generate", 0)]
    assert [(r["attempt"], r["passed"], r["note"]) for r in g] == [(1, False, None), (2, False, "closed a browser"), (3, True, "more memory free")]
    same = ("scenario_ids", "parameters", "reviewed_commit", "manifest_sha256", "phase", "batch")
    assert all({k: r[k] for k in same} == {k: g[0][k] for k in same} for r in g)
    assert len(g[0]["scenario_ids"]) == 16 and lab.started() == ["generate 0"]


@pytest.mark.parametrize("kind", ["crash", "partial", "swapped"])
def test_failed_or_partial_batch_stops_the_experiment(lab, kind):
    lab.x().freeze(None)
    lab.fault(kind)
    assert lab.x().launch("generate", 0) == 4
    lab.fault("")
    before = lab.x().primary_files()
    assert lab.x().state("generate", 0) == "stopped"
    for step in (("generate", 0), ("generate", 1), ("evaluate", 0)):
        assert "STOPPED" in refused(lambda: lab.x().launch(*step, note="try again"), 3)
    assert "STOPPED" in refused(lambda: lab.x().finalize(), 3)
    refused(lambda: lab.x().launch("repeat", 0), 5)
    assert lab.started() == ["generate 0"] and lab.x().primary_files() == before


def test_unexpected_result_file_stops_the_evaluation(lab):
    lab.x().freeze(None)
    assert lab.x().launch("generate", 0) == lab.x().launch("generate", 1) == 0
    lab.fault("extra")
    assert lab.x().launch("evaluate", 0) == 4 and lab.x().next_step()[1].startswith("STOPPED at evaluate batch 0")


def test_resource_abort_stops_the_experiment(lab):
    lab.x().freeze(None)
    lab.fault("sleep")
    low = lambda rss, avail, el, timeout_s: policy.in_run_check(rss, int(2.1 * GIB), el, timeout_s=timeout_s)  # noqa: E731
    assert lab.x(check=low).launch("generate", 0) == 4
    rec = json.loads((lab.x().out("generate", 0) / "supervision.json").read_text())
    assert rec["abort_level"] == "precautionary" and rec["phase_timeout_s"] == 600.0 and lab.x().state("generate", 0) == "stopped"
    refused(lambda: lab.x().launch("generate", 0, note="again"), 3)


def test_supervisor_crash_leaves_a_stopped_state(lab):
    lab.x().freeze(None)

    def boom(*a, **k):
        raise RuntimeError("supervisor died")
    with pytest.raises(RuntimeError):
        lab.x(check=boom).launch("generate", 0)
    assert lab.x().state("generate", 0) == "stopped"
    refused(lambda: lab.x().launch("generate", 0, note="again"), 3)


def test_only_one_launch_at_a_time(lab):
    lab.x().freeze(None)
    inner = []

    def probe(path=None):
        if not inner:
            inner.append(refused(lambda: lab.x().launch("generate", 0), 6))
        return ram()()
    x = lab.x()
    x.probe = probe
    assert x.launch("generate", 0) == 0 and len(inner) == 1 and lab.started() == ["generate 0"]
    x.lock.write_text("left by a killed launch")
    refused(lambda: lab.x().launch("generate", 1), 6)
    assert x.lock.exists()


@pytest.mark.parametrize("victim", ["m3/batch_0/instances/*.json", "m3/batch_0/generation/supervision.json", "m3/batch_0/gates/*.json", "m3/frozen.json"])
def test_corruption_is_found_before_the_next_step(lab, victim):
    lab.x().freeze(None)
    lab.x().launch("generate", 0)
    f = sorted(lab.tmp.glob(victim))[0]
    f.write_bytes(f.read_bytes() + b" ")
    assert lab.x().verify_completed()
    refused(lambda: lab.x().launch("generate", 1), 5)
    assert lab.started() == ["generate 0"]


def test_final_hashes_detect_changed_missing_and_added_files(lab):
    lab.primary()
    stray = lab.tmp / "m3" / "batch_1" / "note.txt"
    stray.write_text("x")
    assert "unexpected file" in refused(lambda: lab.x().finalize(), 5)
    stray.unlink()
    assert lab.x().finalize() == 0 and lab.x().verify_final() == []
    f = lab.x().out("evaluate", 1) / "results.jsonl"
    data = f.read_bytes()
    for change in (lambda: f.write_bytes(data + b"\n"), f.unlink, lambda: stray.write_text("x")):
        change()
        assert len(lab.x().verify_final()) == 1
        refused(lambda: lab.x().launch("repeat", 0), 5)
        f.write_bytes(data)
        stray.unlink(missing_ok=True)
    assert lab.x().verify_final() == []


def test_changed_manifest_or_frozen_record_is_refused(lab):
    lab.x().freeze(None)
    m = heldout.load_manifest(lab.manifest)
    lab.manifest.write_text(json.dumps(m))  # same content, other bytes
    assert "frozen record" in refused(lambda: lab.x().launch("generate", 0), 5)
    m["scenarios"][0]["seed"] = 700_000_000
    lab.manifest.write_text(json.dumps(m))
    assert "outside the rehearsal partition" in refused(lambda: lab.x().launch("generate", 0), 5)
    assert lab.started() == []


def test_worker_needs_its_own_passed_gate(tmp_path):
    import heldout_worker as w
    m = tmp_path / "m.json"
    heldout.write_manifest(m, heldout.build_manifest(ROOT, "rehearsal", 1))
    good = {"passed": True, "phase": "generate", "batch": 0, "manifest_sha256": hashlib.sha256(m.read_bytes()).hexdigest()}
    for bad in ({"passed": False}, {"phase": "evaluate"}, {"batch": 1}, {"manifest_sha256": "0"}):
        (tmp_path / "g.json").write_text(json.dumps({**good, **bad}))
        assert w.main(["generate", str(m), "0", str(tmp_path / "g.json"), str(tmp_path / "inst")]) == 6
    assert not (tmp_path / "inst").exists()
    rows = w.scenarios(heldout.build_manifest(ROOT), 3)  # tuples only; nothing is generated
    assert [r[5] for r in rows] == [r["seed"] for r in heldout.batch_rows({"scenarios": heldout.plan()}, 3)] and {r[6] for r in rows} == {"held_out"}


# ---- analysis: pure part on made-up records ----------------------------------------------------------------------
def _recs(gain=lambda k: float(k % 7), plan=None, **over):
    out = []
    for r in plan or heldout.plan():
        g = gain(r["k"])
        out.append({**r, an.GAIN: g, "in_primary_statistics": True, "engineering_failure": False, "T_B": 5, "strict_policy_improvement_per_job": g,
                    "strict_policy_rejects": False, **over.get(r["id"], {})})
    return out


def test_sensitivities_identify_exclusions_and_leave_the_primary_alone():
    p = heldout.plan()
    over = {p[3]["id"]: {"engineering_failure": True}, p[4]["id"]: {"engineering_failure": True, "T_B": None},
            p[13]["id"]: {"strict_policy_improvement_per_job": 0.0, "strict_policy_rejects": True}}
    rows = an.rows_of(_recs(lambda k: 50.0 if k == 40 else float(k % 7), **over))
    before = an.estimates(rows, 96, 16)
    s = an.sensitivities(rows, 96, 16)
    assert s["without_largest_gain"]["excluded"] == [p[40]["id"]]
    assert s["without_three_largest_gains"]["excluded"] == [p[40]["id"], p[6]["id"], p[13]["id"]]  # ties: smaller k first
    assert s["without_engineering_failures"]["excluded"] == [p[3]["id"], p[4]["id"]] and s["without_invalid_baseline_b"]["excluded"] == [p[4]["id"]]
    strict = s["strict_raw_objective_policy"]
    assert strict["candidates_rejected_only_by_strict_policy"] == [p[13]["id"]] and strict["pooled"]["n"] == 96
    assert strict["pooled"]["mean"] == pytest.approx(before["pooled"]["mean"] - 6 / 96)
    assert [s[k]["pooled"]["n"] for k in ("without_largest_gain", "without_three_largest_gains", "without_engineering_failures")] == [95, 93, 94]
    assert an.estimates(rows, 96, 16) == before and before["pooled"]["n"] == 96  # engineering failures stay in the primary
    assert "none replaces" in s["label"]


# ---- analysis of a real miniature experiment ---------------------------------------------------------------------
FAST = {"ORIGINAL_DET_LIMIT": 0.05, "SOLVER_TIME_LIMIT_S": 0.2}
FAST_WORKER = f'''
import sys
sys.path[:0] = [r"{ROOT / 'src'}", r"{ROOT / 'scripts'}"]
from frs import generator, policy
generator.ORIGINAL_DET_LIMIT, policy.SOLVER_TIME_LIMIT_S = {FAST['ORIGINAL_DET_LIMIT']}, {FAST['SOLVER_TIME_LIMIT_S']}
import heldout_worker
raise SystemExit(heldout_worker.main(sys.argv[1:]))
'''


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    """32 rehearsal scenarios through freeze, generation, evaluation, finalize and repeat with the real generator,
    solver, supervisor and gates, but shorter solver limits."""
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(generator, "ORIGINAL_DET_LIMIT", FAST["ORIGINAL_DET_LIMIT"])
        mp.setattr(policy, "SOLVER_TIME_LIMIT_S", FAST["SOLVER_TIME_LIMIT_S"])
        lab = Lab(tmp_path_factory.mktemp("mini"))
        lab.worker.write_text(FAST_WORKER)
        lab.primary()
        assert lab.x().finalize() == 0 and lab.x().launch("repeat", 0) == 0
        yield lab


@pytest.fixture
def copy(mini, tmp_path):
    for n in ("m3", "rep", "manifest.json", "stub.py"):
        (shutil.copytree if (mini.tmp / n).is_dir() else shutil.copy)(mini.tmp / n, tmp_path / n)
    c = Lab.__new__(Lab)
    c.tmp, c.worker, c.manifest = tmp_path, tmp_path / "stub.py", tmp_path / "manifest.json"
    return c


def reseal(x):
    """Make edited evidence look as if the worker had written it (new hashes for every record)."""
    for s in x.steps:
        f, base = x.out(*s) / "complete.json", x.home(*s)
        rec = json.loads(f.read_text())
        rec |= {"previous_record_sha256": rh.sha(x._previous(*s)), "sha256": {p.relative_to(base).as_posix(): rh.sha(p) for p in x._files(*s)}}
        f.write_text(json.dumps(rec))
    f = x.ev / "primary_sha256.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "sha256": x.primary_files()}))


def edit(path, fn):
    d = json.loads(path.read_text())
    fn(d)
    path.write_text(json.dumps(d))


def edit_rows(path, fn):
    rows = [json.loads(x) for x in path.read_text().splitlines()]
    path.write_text("".join(json.dumps(r) + "\n" for r in fn(rows)))


def test_clean_experiment(mini, tmp_path):
    out, recs = an.analyze_primary(mini.x())
    a = out["assessment"]
    assert out["integrity_issues"] == [] and out["exit_code"] == 0
    assert (a["1_execution"], a["2_evidence"], a["4_estimability"]) == ("completed", "complete", "estimable")
    assert a["3_schedule_validity"]["valid_pairs"] == 32 and a["5_success_criterion"]["verdict"] in ("met", "not_met")
    assert "NOT EVIDENCE" in out["label"] and [r["k"] for r in recs] == list(range(32))
    x = [r[an.GAIN] for r in recs]  # recomputed from the saved schedules, without the analyzer
    for r in recs:
        d = json.loads((mini.x().out("evaluate", r["batch"]) / "results" / f"{r['id']}_result.json").read_text())
        inst = d["scenario"]["instance"]

        def late(s):
            end = {e["op"]: e["end"] for e in s["executions"]}
            return sum(max(0, end[j["ops"][-1]["id"]] - j["due"]) for j in inst["jobs"])
        assert r[an.GAIN] == (late(d["result"]["fallback_schedule"]) - late(d["result"]["final"])) / len(inst["jobs"])
        assert d["scenario"]["generator_version"] == "m2c" and d["scenario"]["tardiness_formulation"] == "exact"
        assert d["result"]["solver"]["tardiness_formulation"] == "exact" and d["result"]["objective_accounting"]["objective_claim"] == "returned_variables"
    assert out["primary"]["mean"] == pytest.approx(sum(x) / 32) == pytest.approx(out["supplementary"]["stratified"]["mean"])
    assert an.run(mini.x(), "primary", tmp_path / "o") == 0
    assert len(list(csv.DictReader(open(tmp_path / "o" / "heldout_primary.csv")))) == 32
    assert an.run(mini.x(), "primary", tmp_path / "o") == 3 and an.run(mini.x(), "primary", mini.x().ev / "o") == 3


def test_analysis_does_not_need_the_optimizer_and_changes_nothing(mini):
    before = mini.x().primary_files()
    an.analyze_primary(mini.x())
    an.analyze_repeat(mini.x())
    assert mini.x().primary_files() == before and mini.x().verify_final() == []


def test_repeat_is_compared_but_never_pooled(mini, copy):
    out, rows = an.analyze_repeat(mini.x())
    assert out["exit_code"] == 0 and out["n_compared"] == len(rows) == 16 and {r["k"] for r in rows} == set(range(16))
    assert out["heuristic_changes_must_be_empty"] == [] and "NEVER POOLED" in out["label"]
    primary, _ = an.analyze_primary(copy.x())
    shutil.rmtree(copy.tmp / "rep")
    assert an.analyze_primary(copy.x())[0] == primary


def test_repeat_reports_a_worse_and_a_better_second_run(mini, copy):
    x = copy.x()
    f = next(p for p in sorted((x.out("evaluate", 0) / "results").glob("*")) if json.loads(p.read_text())["result"]["final_source"] == "cpsat")
    name = f.stem.removesuffix("_result")

    def to_fallback(d):  # what the second run would have recorded with a time-out before any solution
        r, s = d["result"], d["summary"]
        h = r["best_heuristic"]
        r["solver"] |= {"status": "UNKNOWN", "objective": None, "best_bound": None, "raw_objective_value": None, "raw_best_bound": None, "solver_job_tardiness": None}
        r["objective_accounting"] |= {k: None for k in ("raw_solver_objective", "solver_best_bound", "recomputed_total_tardiness", "objective_at_returned_variables",
                                                        "verified_objective", "objective_discrepancy", "discrepancy_cause", "unrounded_objective", "unrounded_best_bound")}
        r["objective_accounting"] |= {"solver_status": "UNKNOWN", "issues": [], "exception_invoked": False, "per_job_agreement": None}
        r |= {"candidate": None, "candidate_validation": None, "final": r["fallback_schedule"], "final_source": h, "fallback_used": True, "fallback_reason": "no_solution_unknown"}
        b = r["baselines"][h]
        s |= {"solver_status": "UNKNOWN", "solver_objective": None, "solver_best_bound": None, "final_source": h, "fallback_used": True,
              "fallback_reason": "no_solution_unknown", "final_total_tardiness": b["total_tardiness"], "final_stability": b["stability"],
              "final_moved": b["moved"], "final_reassigned": b["reassigned"]}
    g = x.out("repeat", 0) / "results" / f.name
    edit(g, to_fallback)
    row = json.loads(g.read_text())["summary"]
    edit_rows(x.out("repeat", 0) / "results.jsonl", lambda R: [row if r["id"] == name else r for r in R])
    out, rows = an.analyze_repeat(x)
    r = next(r for r in rows if r["id"] == name)
    assert out["n_compared"] == 16 and out["exit_code"] == 1  # hashes of the repeat no longer match
    assert name in out["status_changes"] and name in out["acceptance_changes"] and not r["same_candidate_schedule"]
    assert r["difference_T_final"] > 0 and r["difference_improvement_per_job"] < 0
    assert out["absolute_difference_improvement_per_job"]["max"] >= -r["difference_improvement_per_job"]
    assert an.analyze_primary(x)[0]["primary"] == an.analyze_primary(mini.x())[0]["primary"]


def test_generation_failure_is_kept_in_the_denominator(copy):
    x = copy.x()
    name = heldout.batch_rows(x.manifest, 1)[4]["id"]
    (x.instances(1) / f"{name}.json").unlink()
    (x.out("evaluate", 1) / "results" / f"{name}_result.json").unlink()
    edit_rows(x.instances(1) / "generation_log.jsonl", lambda R: [{"id": name, "ok": False, "error": "no schedule"} if r["id"] == name else r for r in R])
    edit_rows(x.out("evaluate", 1) / "results.jsonl", lambda R: [{"id": name, "missing_instance": True} if r["id"] == name else r for r in R])
    assert x.incomplete("evaluate", 1, [r["id"] for r in heldout.batch_rows(x.manifest, 1)]) == []  # a documented failure does not stop the batch
    reseal(x)
    out, recs = an.analyze_primary(x)
    a = out["assessment"]
    assert out["exit_code"] == 4 and a["2_evidence"] == "complete" and out["integrity_issues"] == []
    assert (out["primary"]["n"], out["primary"]["n_planned"]) == (31, 32) and "conditional" in out["primary"]["note"]
    assert "no schedule" in a["3_schedule_validity"]["not_in_statistics"][name]
    assert a["5_success_criterion"]["verdict"] == "indeterminate_pending_review"
    r = next(r for r in recs if r["id"] == name)
    assert r.get(an.GAIN) is None and r["seed"] >= 990_000_000
    assert out["supplementary"]["stratified"]["estimability"] == "mean_only"  # one observation left in that configuration
    assert out["descriptive"]["by_configuration"][r["configuration_index"]]["missing"] == [name]


def _corrupt(kind, x, name):
    b = 0
    inst, res = x.instances(b) / f"{name}.json", x.out("evaluate", b) / "results" / f"{name}_result.json"
    logs, sums = x.instances(b) / "generation_log.jsonl", x.out("evaluate", b) / "results.jsonl"

    def scenario(fn):
        edit(inst, fn)
        edit(res, lambda d: fn(d["scenario"]))
    if kind == "invalid_final":
        edit(res, lambda d: d["result"]["final"]["executions"][-1].update(end=10 ** 6))
    elif kind == "legacy_generator":
        scenario(lambda s: s.update(generator_version="m2", tardiness_formulation="legacy_lower_bound"))
    elif kind == "legacy_policy":
        edit(res, lambda d: d["result"]["objective_accounting"].update(objective_claim="raw_objective"))
    elif kind == "original_policy":
        scenario(lambda s: s["original_objective_accounting"].update(objective_claim="raw_objective"))
    elif kind == "original_value":
        scenario(lambda s: s["original_objective_accounting"].update(verified_objective=1))
    elif kind == "other_instance":
        scenario(lambda s: s["instance"]["jobs"][0].update(due=s["instance"]["jobs"][0]["due"] + 1))
    elif kind == "other_outage":
        scenario(lambda s: s["outage"].update(end=s["outage"]["end"] + 1))
    elif kind == "duplicate":
        edit_rows(sums, lambda R: R + [r for r in R if r["id"] == name])
    elif kind == "missing_result":
        res.unlink()
    elif kind == "contradictory":
        edit_rows(logs, lambda R: [{"id": name, "ok": False} if r["id"] == name else r for r in R])


@pytest.mark.parametrize("kind,code", [
    ("invalid_final", "final_schedule_invalid"), ("legacy_generator", "original_not_built_by_corrected_generator"),
    ("legacy_policy", "objective_claim_not_as_authorised"), ("original_policy", "original_accounting_policy_differs"),
    ("original_value", "original_accounting_differs_from_schedule"), ("other_instance", "instance_does_not_follow_from_seed"),
    ("other_outage", "outage_does_not_follow_from_seed"), ("duplicate", "duplicate_evaluation_record"), ("missing_result", None),
    ("contradictory", "contradictory_generation_record")])
def test_bad_evidence_is_excluded_and_makes_the_result_indeterminate(copy, kind, code):
    x = copy.x()
    name = heldout.batch_rows(x.manifest, 0)[2]["id"]
    _corrupt(kind, x, name)
    reseal(x)
    out, recs = an.analyze_primary(x)
    r = next(r for r in recs if r["id"] == name)
    assert not r["in_primary_statistics"] and out["primary"]["n"] == 31 and (code is None or code in r["integrity_issues"])
    assert name in out["assessment"]["3_schedule_validity"]["not_in_statistics"]
    assert out["assessment"]["5_success_criterion"]["verdict"] == "indeterminate_pending_review" and out["exit_code"] in (1, 3)


def test_unexpected_result_and_changed_hash_make_the_result_indeterminate(copy):
    x = copy.x()
    d = x.out("evaluate", 1) / "results"
    shutil.copy(sorted(d.glob("*"))[0], d / "stranger_result.json")
    out, _ = an.analyze_primary(x)
    assert {"unexpected_id", "evidence_hash_mismatch"} <= {i["code"] for i in out["integrity_issues"]} and out["exit_code"] == 1
    assert out["primary"]["n"] == 32 and out["assessment"]["5_success_criterion"]["verdict"] == "indeterminate_pending_review"


def test_running_experiment_shows_no_outcomes_and_stopped_one_is_indeterminate(copy, capsys):
    x = copy.x()
    (x.ev / "primary_sha256.json").unlink()
    assert an.run(x, "primary", copy.tmp / "o") == 3 and an.run(x, "primary", copy.tmp / "o", stopped=True) == 3
    assert an.run(x, "repeat", copy.tmp / "o") == 3 and "mean" not in capsys.readouterr().out and not (copy.tmp / "o").exists()
    last = heldout.batch_rows(x.manifest, 1)[-3:]
    run = x.out("evaluate", 1)
    (run / "complete.json").unlink()
    edit(run / "supervision.json", lambda d: d.update(returncode=1, abort="available RAM", abort_level="hard"))
    for r in last:
        (run / "results" / f"{r['id']}_result.json").unlink()
    edit_rows(run / "results.jsonl", lambda R: R[:-3])
    assert an.run(x, "primary", copy.tmp / "o") == 3 and an.run(x, "primary", copy.tmp / "o", stopped=True) == 3
    out = json.loads((copy.tmp / "o" / "heldout_primary.json").read_text())
    assert out["assessment"]["1_execution"] == "not_completed" and out["assessment"]["2_evidence"] == "incomplete"
    assert out["primary"]["n"] == 29 and out["assessment"]["5_success_criterion"]["verdict"] == "indeterminate_pending_review"
    assert set(out["assessment"]["3_schedule_validity"]["not_in_statistics"]) == {r["id"] for r in last}


def test_strict_policy_replays_saved_candidates():
    f = ROOT / "evidence" / "m2c" / "corrected_eval" / "dev_run" / "results"  # corrected DEVELOPMENT evidence, read only
    got = {}
    for p in sorted(f.glob("dev_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        r, n = d["result"], len(d["scenario"]["instance"]["jobs"])
        gain = (r["baselines"][r["best_heuristic"]]["total_tardiness"] - d["summary"]["final_total_tardiness"]) / n
        got[p.stem[:6]] = (gain, *an.strict_policy_gain(d, {an.GAIN: gain}))
    assert sorted(k for k, v in got.items() if v[2]) == ["dev_14", "dev_16"]  # the two recorded exceptions
    assert all(v[1] == (0.0 if v[2] else v[0]) for v in got.values())
