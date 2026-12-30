"""Approved resource policy (second revision): thresholds, boundary behaviour and precautionary abort."""
import importlib.util
import os
import signal
import sys
import time
from pathlib import Path

import pytest

from frs import policy
from frs.policy import GIB, MIB, entry_check, in_run_check

ROOT = Path(__file__).resolve().parents[1]
OK_RAM, OK_RSS = 3 * GIB, 100 * MIB


def test_approved_values():
    assert policy.ENTRY_MIN_AVAILABLE_GIB == 3.0
    assert policy.PRECAUTION_MIN_AVAILABLE_GIB == 2.25
    assert policy.HARD_MIN_AVAILABLE_GIB == 2.0
    assert policy.PRECAUTION_MAX_RSS_MIB == 512
    assert policy.HARD_MAX_RSS_MIB == 1024
    assert policy.ENTRY_MIN_DISK_GIB == 2.0
    assert policy.SAMPLE_INTERVAL_S == 0.05  # nominal, deadline-based (M2)
    assert (policy.SOLVER_WORKERS, policy.SOLVER_SEED, policy.SOLVER_TIME_LIMIT_S) == (1, 12345, 2.0)
    assert policy.SUPERVISORY_TIMEOUT_S == 120.0


@pytest.mark.parametrize("ram,disk,passed", [
    (3 * GIB, 2 * GIB, True),            # exactly at both entry thresholds
    (3 * GIB - 1, 2 * GIB, False),       # one byte short of RAM (raw-byte comparison)
    (3 * GIB, 2 * GIB - 1, False),       # one byte short of disk
    (int(3.349 * GIB), 300 * GIB, True),  # attempt-7 measurement now passes
    (int(2.9 * GIB), 300 * GIB, False),
])
def test_entry_gate(ram, disk, passed):
    assert entry_check(ram, disk)["passed"] is passed


def test_normal_sample_continues():
    assert in_run_check(OK_RSS, OK_RAM, 1.0) is None


@pytest.mark.parametrize("rss,ram,level", [
    (512 * MIB, OK_RAM, None),                  # exactly at precautionary RSS: continue
    (512 * MIB + 1, OK_RAM, "precautionary"),
    (1024 * MIB, OK_RAM, "precautionary"),      # at hard cap but above precautionary
    (1024 * MIB + 1, OK_RAM, "hard"),
    (OK_RSS, int(2.25 * GIB), None),            # exactly at precautionary RAM: continue
    (OK_RSS, int(2.25 * GIB) - 1, "precautionary"),
    (OK_RSS, 2 * GIB, "precautionary"),         # at hard floor but below precautionary
    (OK_RSS, 2 * GIB - 1, "hard"),
    (1100 * MIB, int(2.2 * GIB), "hard"),       # hard breach reported over precautionary
])
def test_in_run_thresholds(rss, ram, level):
    r = in_run_check(rss, ram, 1.0)
    assert (r[0] if r else None) == level


def test_supervisory_timeout():
    assert in_run_check(OK_RSS, OK_RAM, 120.0) is None
    assert in_run_check(OK_RSS, OK_RAM, 120.01)[0] == "timeout"


def _run_pilot_module():
    spec = importlib.util.spec_from_file_location("run_pilot_under_test", ROOT / "scripts" / "run_pilot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("probe_reading,expected_level", [
    ((OK_RSS, int(2.2 * GIB)), "precautionary"),   # simulated low available RAM
    ((600 * MIB, OK_RAM), "precautionary"),        # simulated high worker RSS
    ((OK_RSS, int(1.9 * GIB)), "hard"),
])
def test_supervisor_aborts_and_kills_only_its_child(tmp_path, probe_reading, expected_level):
    """A real child (sleeping 30 s) is killed promptly when the probe reports a breach."""
    rp = _run_pilot_module()
    t0 = time.perf_counter()
    sv = rp.supervise([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path / "log.txt",
                      probe=lambda proc: probe_reading, interval=0.05)
    assert sv["abort_level"] == expected_level and sv["abort"]
    assert sv["rc"] != 0                       # terminated, not a clean exit
    if os.name == "posix":                     # review finding: Popen must report the true signal status
        assert sv["rc"] == -signal.SIGKILL
    assert sv["kill_report"]["root_wait_timed_out"] is False and sv["kill_report"]["error"] is None
    assert time.perf_counter() - t0 < 15       # well before the child would have finished
    assert len(sv["samples"]) == 1             # first breaching sample aborts; no retry


def test_supervisor_lets_clean_child_finish(tmp_path):
    rp = _run_pilot_module()
    sv = rp.supervise([sys.executable, "-c", "import time; time.sleep(0.3)"], tmp_path / "log.txt",
                      probe=lambda proc: (OK_RSS, OK_RAM), interval=0.05)
    assert sv["abort"] is None and sv["rc"] == 0 and len(sv["samples"]) >= 2


# ---- Milestone 2: frs.supervisor (deadline sampling, POSIX-safe termination) -------------------------
from frs.supervisor import supervise as sup  # noqa: E402

GRANDCHILD = ("import subprocess, sys, time; "
              "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
              "print(p.pid, flush=True); time.sleep(60)")


def test_descendants_are_killed_and_reported(tmp_path):
    import psutil
    log = tmp_path / "log.txt"

    def probe(proc):  # breach only after the grandchild has started and printed its pid
        ready = log.exists() and log.read_text().strip()
        return (OK_RSS, int(1.9 * GIB)) if ready else (OK_RSS, OK_RAM)
    sv = sup([sys.executable, "-c", GRANDCHILD], log, probe=probe, interval=0.05)
    assert sv["abort_level"] == "hard"
    rep = sv["kill_report"]
    assert rep["descendants"] >= 1 and rep["error"] is None
    gpid = int(log.read_text().split()[0])
    # On POSIX a killed grandchild stays a zombie until its own parent is gone, and psutil counts that as alive. The report may
    # then name it, although it no longer runs. On Windows there are no zombies and the list must be empty.
    assert rep["descendants_alive_after_wait"] == [] or (os.name == "posix" and set(rep["descendants_alive_after_wait"]) == {gpid})
    assert not psutil.pid_exists(gpid) or psutil.Process(gpid).status() == psutil.STATUS_ZOMBIE


def test_clean_exit_status_preserved(tmp_path):
    sv = sup([sys.executable, "-c", "import sys, time; time.sleep(0.2); sys.exit(3)"], tmp_path / "l.txt",
             probe=lambda p: (OK_RSS, OK_RAM), interval=0.05)
    assert sv["rc"] == 3 and sv["abort"] is None and sv["kill_report"] is None


def test_deadline_sampling_is_not_stretched_by_probe_time(tmp_path):
    """Probe costs 30 ms. Sleep-after-probe (M1) would give ~80 ms intervals; deadline grid keeps ~50 ms."""
    def slow_probe(proc):
        time.sleep(0.03)
        return OK_RSS, OK_RAM
    sv = sup([sys.executable, "-c", "import time; time.sleep(2.0)"], tmp_path / "l.txt", probe=slow_probe, interval=0.05)
    st = sv["stats"]
    assert st["target_interval_s"] == 0.05 and st["n_samples"] >= 25
    assert st["median_interval_s"] < 0.065           # would be >= 0.08 under the M1 scheme
    assert st["median_probe_s"] >= 0.025             # probe overhead recorded
    ts = [x["t_s"] for x in sv["samples"]]
    assert ts == sorted(ts) and all("target_s" in x and "probe_s" in x for x in sv["samples"])


def test_overrunning_probe_skips_deadlines_without_bursting(tmp_path):
    def very_slow(proc):
        time.sleep(0.12)
        return OK_RSS, OK_RAM
    sv = sup([sys.executable, "-c", "import time; time.sleep(1.0)"], tmp_path / "l.txt", probe=very_slow, interval=0.05)
    gaps = [b["t_s"] - a["t_s"] for a, b in zip(sv["samples"], sv["samples"][1:])]
    assert sv["stats"]["missed_deadlines"] >= 2
    assert min(gaps) >= 0.11                          # no back-to-back catch-up samples


def test_custom_phase_timeout(tmp_path):
    sv = sup([sys.executable, "-c", "import time; time.sleep(30)"], tmp_path / "l.txt",
             probe=lambda p: (OK_RSS, OK_RAM), interval=0.05,
             check=lambda r, a, el: policy.in_run_check(r, a, el, timeout_s=0.3))
    assert sv["abort_level"] == "timeout" and sv["rc"] != 0 and sv["wall"] < 10
