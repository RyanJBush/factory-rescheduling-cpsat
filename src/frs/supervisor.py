"""Supervised execution of one worker subprocess with deadline-based resource sampling.

Sampling (Milestone 2 correction): sample k is scheduled at t0 + k * interval. After each probe the
supervisor sleeps only until the next deadline, so probe time no longer stretches the interval. If a
probe overruns one or more deadlines, the missed deadlines are skipped (counted, never burst-sampled).
This is best-effort scheduling on a general-purpose OS: no hard real-time guarantee is claimed; the
realised timestamps and intervals are recorded so the achieved rate can be audited.

Termination (Milestone 1 review finding, Linux): ``psutil.wait_procs`` must not wait on the ROOT child,
because on POSIX it can reap the child before ``subprocess.Popen.wait`` reads its exit status (Popen then
reports 0 for a killed process). Descendants are killed and waited through psutil; the root is killed and
then waited ONLY through its own Popen object. All waits are bounded and failures are reported.
"""
from __future__ import annotations

import statistics
import subprocess
import time
from pathlib import Path

import psutil

from . import policy
from .resources import tree_rss

KILL_WAIT_S = 5.0


def default_probe(proc: psutil.Process) -> tuple[int, int]:
    return tree_rss(proc), psutil.virtual_memory().available


def terminate_tree(popen: subprocess.Popen, root: psutil.Process, *, wait_s: float = KILL_WAIT_S) -> dict:
    """Kill the root child and every descendant. Returns a report; never raises for already-exited processes."""
    try:
        descendants = root.children(recursive=True)
    except psutil.Error:
        descendants = []
    for p in descendants:
        try:
            p.kill()
        except psutil.NoSuchProcess:
            pass
        except psutil.Error as exc:  # e.g. AccessDenied
            return {"descendants": len(descendants), "error": f"kill descendant {p.pid}: {exc!r}", **_root_kill(popen, wait_s)}
    _, alive = psutil.wait_procs(descendants, timeout=wait_s)  # descendants only (not the root)
    report = {"descendants": len(descendants), "descendants_alive_after_wait": [p.pid for p in alive], "error": None}
    report.update(_root_kill(popen, wait_s))
    return report


def _root_kill(popen: subprocess.Popen, wait_s: float) -> dict:
    try:
        popen.kill()
    except OSError:
        pass  # already exited
    try:
        rc = popen.wait(timeout=wait_s)  # Popen reaps its own child, preserving the true exit status
        return {"root_returncode": rc, "root_wait_timed_out": False}
    except subprocess.TimeoutExpired:
        return {"root_returncode": None, "root_wait_timed_out": True}


def supervise(argv: list[str], log_path: Path, *, cwd: str | None = None, probe=default_probe,
              check=policy.in_run_check, interval: float = policy.SAMPLE_INTERVAL_S) -> dict:
    """Run argv, sample on a fixed deadline grid, abort on the first breach reported by ``check``."""
    t0 = time.perf_counter()
    samples, abort, abort_level, kill_report, missed = [], None, None, None, 0
    with open(log_path, "w") as log:
        popen = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, cwd=cwd)
        root = psutil.Process(popen.pid)
        k = 0
        while popen.poll() is None:
            t_target = t0 + k * interval
            t_probe = time.perf_counter()
            rss, avail = probe(root)
            probe_s = time.perf_counter() - t_probe
            el = t_probe - t0
            samples.append({"k": k, "target_s": round(t_target - t0, 4), "t_s": round(el, 4), "rss": int(rss),
                            "available": int(avail), "probe_s": round(probe_s, 5)})
            breach = check(rss, avail, el)
            if breach:
                abort_level, abort = breach
                kill_report = terminate_tree(popen, root)
                break
            k += 1
            now = time.perf_counter()
            while t0 + k * interval <= now:  # skip deadlines already missed; never burst
                k += 1
                missed += 1
            time.sleep(max(0.0, t0 + k * interval - time.perf_counter()))
        rc = popen.wait() if kill_report is None else kill_report["root_returncode"]
    wall = time.perf_counter() - t0
    ts = [s["t_s"] for s in samples]
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    probes = [s["probe_s"] for s in samples]
    stats = {
        "target_interval_s": interval, "n_samples": len(samples), "missed_deadlines": missed,
        "median_interval_s": round(statistics.median(gaps), 4) if gaps else None,
        "max_interval_s": round(max(gaps), 4) if gaps else None,
        "p95_interval_s": round(sorted(gaps)[int(0.95 * (len(gaps) - 1))], 4) if gaps else None,
        "median_probe_s": round(statistics.median(probes), 5) if probes else None,
        "max_probe_s": round(max(probes), 5) if probes else None,
        "supervisor_rss_mib_end": round(psutil.Process().memory_info().rss / 2 ** 20, 1),
        "peak_worker_tree_rss_mib": round(max((s["rss"] for s in samples), default=0) / 2 ** 20, 2),
        "min_available_gib": round(min((s["available"] for s in samples), default=0) / 2 ** 30, 4),
    }
    return {"rc": rc, "samples": samples, "abort": abort, "abort_level": abort_level, "wall": wall,
            "kill_report": kill_report, "stats": stats}
