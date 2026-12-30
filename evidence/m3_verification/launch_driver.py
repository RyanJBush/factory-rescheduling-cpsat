"""Operational driver: read-only memory watch, then one official launch per step. Stops at the first non-zero exit. No outcome is read."""
import subprocess,sys,time,json,psutil
from pathlib import Path
phase,batches,H=sys.argv[1],[int(b) for b in sys.argv[2].split(",")],sys.argv[3]; budget=time.time()+3600
def ready():
    """Six readings in 3 s, all at least 3.15 GiB (margin above the unchanged 3.0 GiB gate). Prefers 3.5 for the first 20 s."""
    t0=time.time()
    while time.time()<budget:
        m=min(psutil.virtual_memory().available/2**30 for _ in range(6) if not time.sleep(.5))
        if m>=3.5 or (m>=3.15 and time.time()-t0>20): return m
        time.sleep(2)
    return None
for b in batches:
    m=ready()
    if m is None: print("NOT LAUNCHED: memory stayed below the margin; no official record written",flush=True); sys.exit(9)
    print(time.strftime("%H:%M:%S"),f"preflight {m:.2f} GiB -> {phase} {b}",flush=True)
    a=[sys.executable,"scripts/run_heldout.py",phase]+(["--batch",str(b)] if phase!="repeat" else [])+["--reviewed-commit",H]
    r=subprocess.run(a,capture_output=True,text=True); print(r.stdout.strip(),r.stderr.strip()[-800:],f"exit {r.returncode}",flush=True)
    if r.returncode: sys.exit(r.returncode)
