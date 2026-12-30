"""Lightweight resource gates and process-tree sampling (psutil)."""
from __future__ import annotations

import shutil
import threading
import time

import psutil

GIB = 2 ** 30


def snapshot(path: str = ".") -> dict:
    """Raw byte values are used for every gate comparison; the *_gib fields are rounded for display only."""
    vm = psutil.virtual_memory()
    du = shutil.disk_usage(path)
    return {"available_ram_bytes": int(vm.available), "free_disk_bytes": int(du.free),
            "available_ram_gib": round(vm.available / GIB, 3), "total_ram_gib": round(vm.total / GIB, 3),
            "ram_percent_used": vm.percent, "free_disk_gib": round(du.free / GIB, 2),
            "logical_cpus": psutil.cpu_count(), "timestamp": time.time()}


def tree_rss(proc: psutil.Process) -> int:
    """Aggregate RSS of a process and all of its descendants (bytes)."""
    total = 0
    try:
        procs = [proc] + proc.children(recursive=True)
    except psutil.Error:
        return 0
    for p in procs:
        try:
            total += p.memory_info().rss
        except psutil.Error:
            pass
    return total


class Sampler(threading.Thread):
    """Background sampler of process-tree RSS and system available memory."""

    def __init__(self, pid: int, interval: float = 0.1):
        super().__init__(daemon=True)
        self.proc = psutil.Process(pid)
        self.interval = interval
        self.samples = []
        self._halt = threading.Event()

    def run(self):
        t0 = time.perf_counter()
        while not self._halt.is_set():
            self.samples.append((round(time.perf_counter() - t0, 3), tree_rss(self.proc), psutil.virtual_memory().available))
            self._halt.wait(self.interval)

    def stop(self) -> dict:
        self._halt.set()
        self.join()
        if not self.samples:
            return {"n": 0}
        return {"n": len(self.samples), "peak_tree_rss_mib": round(max(s[1] for s in self.samples) / 2 ** 20, 1),
                "min_available_ram_gib": round(min(s[2] for s in self.samples) / GIB, 3)}
