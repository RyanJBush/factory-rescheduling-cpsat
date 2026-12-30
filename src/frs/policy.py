"""Official pilot resource policy (second revision, reviewer-approved after commit 76da723).

Justification: the full-pipeline characterization (evidence/characterization/run_01) peaked at 89.5 MiB
worker RSS, kept >= 3.46 GiB system RAM available and took 0.75 s. These are preliminary measurements,
not a proven worst-case bound; the in-run thresholds below are the protection.

All comparisons use raw bytes; GiB/MiB values are for configuration and display only.
"""
from __future__ import annotations

GIB = 2 ** 30
MIB = 2 ** 20

ENTRY_MIN_AVAILABLE_GIB = 3.0          # was 4.0 (original) -> 3.5 (first revision) -> 3.0
ENTRY_MIN_DISK_GIB = 2.0
PRECAUTION_MIN_AVAILABLE_GIB = 2.25    # precautionary in-run abort
HARD_MIN_AVAILABLE_GIB = 2.0           # hard in-run floor
PRECAUTION_MAX_RSS_MIB = 512           # precautionary sampled worker process-tree RSS abort
HARD_MAX_RSS_MIB = 1024                # hard sampled worker process-tree RSS cap
SAMPLE_INTERVAL_S = 0.05               # nominal 50 ms, deadline-based (M2; was 100 ms sleep-after-probe in M1)
SUPERVISORY_TIMEOUT_S = 120.0
SOLVER_WORKERS = 1
SOLVER_SEED = 12345
SOLVER_TIME_LIMIT_S = 2.0


def entry_check(available_ram_bytes: int, free_disk_bytes: int) -> dict:
    ram_ok = available_ram_bytes >= ENTRY_MIN_AVAILABLE_GIB * GIB
    disk_ok = free_disk_bytes >= ENTRY_MIN_DISK_GIB * GIB
    return {"ram_ok": ram_ok, "disk_ok": disk_ok, "passed": ram_ok and disk_ok}


def in_run_check(rss_bytes: int, available_ram_bytes: int, elapsed_s: float,
                 timeout_s: float = SUPERVISORY_TIMEOUT_S) -> tuple[str, str] | None:
    """Return None to continue, or (level, reason) with level in {"hard", "precautionary", "timeout"}.

    Hard breaches are reported in preference to precautionary ones; every breach aborts the run
    (no retries). Thresholds are strict: exactly at a limit continues.
    """
    if rss_bytes > HARD_MAX_RSS_MIB * MIB:
        return "hard", f"worker process-tree RSS {rss_bytes / MIB:.1f} MiB > hard cap {HARD_MAX_RSS_MIB} MiB"
    if available_ram_bytes < HARD_MIN_AVAILABLE_GIB * GIB:
        return "hard", f"available RAM {available_ram_bytes / GIB:.3f} GiB < hard floor {HARD_MIN_AVAILABLE_GIB} GiB"
    if elapsed_s > timeout_s:
        return "timeout", f"supervisory timeout {timeout_s} s exceeded"
    if rss_bytes > PRECAUTION_MAX_RSS_MIB * MIB:
        return "precautionary", f"worker process-tree RSS {rss_bytes / MIB:.1f} MiB > precautionary {PRECAUTION_MAX_RSS_MIB} MiB"
    if available_ram_bytes < PRECAUTION_MIN_AVAILABLE_GIB * GIB:
        return ("precautionary",
                f"available RAM {available_ram_bytes / GIB:.3f} GiB < precautionary {PRECAUTION_MIN_AVAILABLE_GIB} GiB")
    return None


def as_dict() -> dict:
    return {k: v for k, v in globals().items() if k.isupper() and k not in ("GIB", "MIB")}
