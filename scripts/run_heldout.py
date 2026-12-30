"""Milestone 3 batch runner: one supervised step per launch, permanent state, no automatic retry.

  run_heldout.py manifest                                      write docs/M3_HELD_OUT_MANIFEST.json (no data generated)
  run_heldout.py status | check                                read-only; check also tests RAM, disk and preconditions
  run_heldout.py freeze   --reviewed-commit <40-char hash>     once, before anything is generated
  run_heldout.py generate --batch <b> --reviewed-commit <hash> [--note <text>]
  run_heldout.py evaluate --batch <b> --reviewed-commit <hash> [--note <text>]
  run_heldout.py finalize --reviewed-commit <hash>             hash all primary evidence
  run_heldout.py repeat   --reviewed-commit <hash> [--note <text>]   timing repeat of batch 0, once, after finalize

Order: generate 0..5, then evaluate 0..5, so every instance is fixed and hashed before any outcome exists.
State is derived from files that are never overwritten:
  refused gate only            nothing ran; the same step may be launched again later, with a --note
  passed gate, not complete    a worker may have started: the whole experiment stops for independent review
  complete.json                step finished and hashed; it can never run again
A rehearsal uses --manifest and --workspace outside the repository and seeds of the rehearsal partition.

Exit code: 0 ok | 2 gate or RAM/disk refusal | 3 step not allowed in this state | 4 abort, failure or incomplete output
           5 precondition failed (no gate recorded) | 6 another launch holds the lock
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(Path(__file__).resolve().parent)]

from replay_decisions import evidence_mismatches  # noqa: E402

from frs import heldout, policy  # noqa: E402
from frs.resources import GIB, snapshot  # noqa: E402
from frs.supervisor import supervise  # noqa: E402

MANIFEST = ROOT / "docs" / "M3_HELD_OUT_MANIFEST.json"
EV = ROOT / "evidence" / "m3"
REPEAT_EV = ROOT / "evidence" / "m3_timing_repeat"
WORKER = ROOT / "scripts" / "heldout_worker.py"
DIRS = {"generate": "generation", "evaluate": "evaluation", "repeat": "evaluation"}
CLEAN_PATHS = ("src", "scripts", "tests", "docs", "requirements.txt", "instances", "evidence/m2", "evidence/m2c")


class Refused(Exception):
    def __init__(self, code: int, why):
        super().__init__(why)
        self.code = code


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_new(path: Path, obj) -> None:
    """Create a JSON record; an existing file is never overwritten."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(obj, indent=1) + "\n")


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


class Experiment:
    def __init__(self, manifest_path: Path = MANIFEST, ev: Path = EV, repeat_ev: Path = REPEAT_EV, *, worker: Path = WORKER, probe=snapshot,
                 in_run_check=policy.in_run_check):
        self.manifest_path, self.ev, self.repeat_ev = Path(manifest_path), Path(ev), Path(repeat_ev)
        self.worker, self.probe, self.in_run_check = worker, probe, in_run_check
        self.manifest = heldout.load_manifest(self.manifest_path)
        self.official = self.manifest.get("kind") == "official"
        here = (self.manifest_path.resolve(), self.ev.resolve(), self.repeat_ev.resolve(), Path(worker).resolve())
        if self.official and here != (MANIFEST.resolve(), EV.resolve(), REPEAT_EV.resolve(), WORKER.resolve()):
            raise Refused(5, "the official manifest may only be used with the official worker and directories")
        if not self.official and any(p.is_relative_to(ROOT) for p in here[1:3]):
            raise Refused(5, "a rehearsal must write outside the repository")
        self.batches = range(heldout.n_batches(self.manifest))
        self.steps = [(p, b) for p in ("generate", "evaluate") for b in self.batches]
        self.lock = self.ev.with_name(self.ev.name + ".lock")

    # ---- paths and state ---------------------------------------------------------------------------------
    def home(self, phase: str, b: int) -> Path:
        return self.repeat_ev if phase == "repeat" else self.ev / f"batch_{b}"

    def out(self, phase: str, b: int) -> Path:
        return self.home(phase, b) / DIRS[phase]

    def instances(self, b: int) -> Path:
        return self.ev / f"batch_{b}" / "instances"

    def gates(self, phase: str, b: int) -> list[Path]:
        return sorted((self.home(phase, b) / "gates").glob(f"gate_*_{phase}_*.json"))

    def state(self, phase: str, b: int) -> str:
        g, out = self.gates(phase, b), self.out(phase, b)
        passed = [p for p in g if p.stem.endswith("_passed")]
        if (out / "complete.json").is_file() and len(passed) == 1:
            return "completed"
        if passed or out.exists() or (phase == "generate" and self.instances(b).exists()):
            return "stopped"
        return "refused" if g else "not_started"

    def next_step(self) -> tuple[tuple | None, str]:
        states = {s: self.state(*s) for s in self.steps}
        stopped = [s for s in self.steps if states[s] == "stopped"]
        if stopped:
            return None, f"STOPPED at {stopped[0][0]} batch {stopped[0][1]}: started but not completed; independent review needed"
        todo = [s for s in self.steps if states[s] != "completed"]
        return (todo[0], "") if todo else (None, "all primary steps are completed")

    # ---- evidence hashes ---------------------------------------------------------------------------------
    def _files(self, phase: str, b: int) -> list[Path]:
        roots = [self.out(phase, b)] + ([self.instances(b)] if phase == "generate" else [])
        return sorted(p for r in roots for p in r.rglob("*") if p.is_file() and p.name != "complete.json") + self.gates(phase, b)

    def _previous(self, phase: str, b: int) -> Path:
        if phase == "repeat":
            return self.ev / "primary_sha256.json"
        i = self.steps.index((phase, b))
        return self.out(*self.steps[i - 1]) / "complete.json" if i else self.ev / "frozen.json"

    def verify_step(self, phase: str, b: int) -> list[str]:
        """Problems of one completed step: changed, missing or additional files, or a broken chain of records."""
        rec, base = json.loads((self.out(phase, b) / "complete.json").read_text(encoding="utf-8")), self.home(phase, b)
        now = {p.relative_to(base).as_posix(): sha(p) for p in self._files(phase, b)}
        prev = self._previous(phase, b)
        out = [f"{phase} {b}: {n} changed, missing or unexpected" for n in sorted(set(now) | set(rec["sha256"])) if now.get(n) != rec["sha256"].get(n)]
        if not prev.is_file() or sha(prev) != rec["previous_record_sha256"]:
            out.append(f"{phase} {b}: the preceding record changed")
        return out

    def verify_completed(self) -> list[str]:
        return [x for s in self.steps if self.state(*s) == "completed" for x in self.verify_step(*s)]

    def primary_files(self) -> dict:
        return {p.relative_to(self.ev).as_posix(): sha(p) for p in sorted(self.ev.rglob("*")) if p.is_file() and p.name != "primary_sha256.json"}

    def unrecorded_files(self) -> list[str]:
        """Files in the evidence directory that belong to no step."""
        known = {self.ev / "frozen.json"} | {self.out(*s) / "complete.json" for s in self.steps} | {f for s in self.steps for f in self._files(*s)}
        return [f"unexpected file {n}" for n in self.primary_files() if self.ev / n not in known]

    def verify_final(self) -> list[str]:
        f = self.ev / "primary_sha256.json"
        if not f.is_file():
            return ["the primary evidence is not finalized"]
        rec, now = json.loads(f.read_text(encoding="utf-8"))["sha256"], self.primary_files()
        return [f"primary evidence: {n} changed, missing or unexpected" for n in sorted(set(now) | set(rec)) if now.get(n) != rec.get(n)]

    # ---- preconditions -----------------------------------------------------------------------------------
    def problems(self, commit: str | None) -> list[str]:
        """Read-only. Everything that must hold before a gate may be recorded."""
        out = heldout.manifest_problems(self.manifest, ROOT)
        if self.official:
            if commit is None or len(commit) != 40 or _git("rev-parse", "HEAD") != commit:
                out.append("HEAD is not the reviewed commit (give the full 40-character hash)")
            dirty = _git("status", "--porcelain", "--", *CLEAN_PATHS)
            if dirty:
                out.append(f"uncommitted changes in code, protocol or evidence: {dirty.splitlines()[:3]}")
            try:
                changed = _git("diff", "--name-only", heldout.FROZEN_COMMIT, "HEAD", "--", *heldout.FROZEN_FILES)
            except subprocess.CalledProcessError:  # e.g. the published repository, which starts without the development history
                changed = ""
                out.append("the frozen optimization commit is not in this repository")
            if changed:
                out.append("a frozen source file differs from the reviewed optimization system")
            bad = evidence_mismatches()
            if bad:
                out.append(f"original Milestone 2 evidence changed: {bad[:3]}")
        return out

    def _identity(self, commit: str | None) -> dict:
        return {"reviewed_commit": commit if self.official else "rehearsal", "manifest_sha256": sha(self.manifest_path),
                "protocol_sha256": sha(ROOT / self.manifest["protocol"]) if self.official else None, "kind": self.manifest["kind"]}

    def _require(self, commit: str | None) -> None:
        found = self.problems(commit)
        if found:
            raise Refused(5, found)
        f = self.ev / "frozen.json"
        if not f.is_file():
            raise Refused(5, "not frozen yet: run the freeze command first")
        rec = json.loads(f.read_text(encoding="utf-8"))
        if {k: rec.get(k) for k in self._identity(commit)} != self._identity(commit):
            raise Refused(5, "commit, manifest or protocol differ from the frozen record")

    def freeze(self, commit: str | None) -> int:
        found = self.problems(commit)
        if found:
            raise Refused(5, found)
        if self.ev.exists() or self.repeat_ev.exists():
            raise Refused(3, "evidence already exists; freezing happens once, before anything else")
        write_new(self.ev / "frozen.json", {**self._identity(commit), "frozen_optimization_commit": heldout.FROZEN_COMMIT,
                                            "environment": heldout.environment(), "steps": self.steps, "measured": self.probe(str(ROOT))})
        return 0

    # ---- launch ------------------------------------------------------------------------------------------
    def launch(self, phase: str, b: int, commit: str | None = None, note: str | None = None) -> int:
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise Refused(6, f"another launch is active or was killed ({self.lock.name} exists); do not delete it without review") from None
        try:
            os.write(fd, str(os.getpid()).encode())
            return self._launch(phase, b, commit, note)
        finally:
            os.close(fd)
            self.lock.unlink()

    def _allowed(self, phase: str, b: int) -> None:
        if phase == "repeat":
            bad = self.verify_final()
            if bad:
                raise Refused(5, bad[:3])
            if self.state(phase, b) in ("completed", "stopped"):
                raise Refused(3, f"the timing repeat is {self.state(phase, b)}; it runs once")
            return
        if (self.ev / "primary_sha256.json").exists():
            raise Refused(3, "the primary experiment is finalized")
        step, why = self.next_step()
        if step != (phase, b):
            raise Refused(3, why or f"{phase} batch {b} is {self.state(phase, b)}; the next step is {step[0]} batch {step[1]}")
        bad = self.verify_completed()
        if bad:
            raise Refused(5, bad[:3])

    def _launch(self, phase: str, b: int, commit: str | None, note: str | None) -> int:
        self._require(commit)
        self._allowed(phase, b)
        earlier = self.gates(phase, b)
        if earlier and not (note and note.strip()):
            raise Refused(5, "an earlier gate was refused: say in --note what changed since then")
        pre = self.probe(str(ROOT))
        ids = [r["id"] for r in heldout.batch_rows(self.manifest, b)]
        gate = {"phase": phase, "batch": b, "attempt": len(earlier) + 1, "note": note, **self._identity(commit), "scenario_ids": ids,
                "parameters": self.manifest["parameters"], "earlier_refusals": [p.name for p in earlier], "measured": pre,
                "comparison": "raw bytes vs threshold * 2**30", **policy.entry_check(pre["available_ram_bytes"], pre["free_disk_bytes"])}
        path = self.home(phase, b) / "gates" / f"gate_{len(earlier) + 1:02d}_{phase}_{'passed' if gate['passed'] else 'refused'}.json"
        write_new(path, gate)
        if not gate["passed"]:
            print(f"ENTRY GATE REFUSED ({pre['available_ram_gib']} GiB RAM, {pre['free_disk_gib']} GiB disk). Nothing was started; {path.name} is kept.")
            return 2
        # From here on the step counts as started. Every exit without complete.json stops the experiment.
        out = self.out(phase, b)
        out.mkdir(parents=True)
        mode = "generate" if phase == "generate" else "evaluate"
        argv = [sys.executable, str(self.worker), mode, str(self.manifest_path), str(b), str(path), str(self.instances(b))]
        timeout = self.manifest["parameters"]["generation_timeout_s" if mode == "generate" else "evaluation_timeout_s"]
        sv = supervise(argv + ([str(out)] if mode == "evaluate" else []), out / "worker_stdout.log", cwd=str(ROOT),
                       check=lambda rss, avail, el: self.in_run_check(rss, avail, el, timeout_s=timeout))
        with open(out / "resource_samples.csv", "x", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["k", "target_s", "t_s", "probe_s", "worker_tree_rss_mib", "system_available_gib"])
            w.writerows([x["k"], x["target_s"], x["t_s"], x["probe_s"], round(x["rss"] / 2**20, 2), round(x["available"] / GIB, 4)] for x in sv["samples"])
        write_new(out / "supervision.json", {
            "phase": phase, "batch": b, "returncode": sv["rc"], "abort": sv["abort"], "abort_level": sv["abort_level"], "kill_report": sv["kill_report"],
            "wall_s": round(sv["wall"], 3), "phase_timeout_s": timeout, "sampling": sv["stats"], "pre": pre, "post": self.probe(str(ROOT)),
            "policy": policy.as_dict()})
        lacking = [f"return code {sv['rc']}, abort {sv['abort']}"] if sv["rc"] != 0 or sv["abort"] else self.incomplete(phase, b, ids)
        print(json.dumps({"phase": phase, "batch": b, "returncode": sv["rc"], "abort": sv["abort"], "wall_s": round(sv["wall"], 2),
                          "peak_rss_mib": sv["stats"]["peak_worker_tree_rss_mib"], "min_available_gib": sv["stats"]["min_available_gib"]}))
        if lacking:
            print("STOPPED for independent review; do not launch anything again:", lacking[:3])
            return 4
        base = self.home(phase, b)
        write_new(out / "complete.json", {"phase": phase, "batch": b, "previous_record_sha256": sha(self._previous(phase, b)),
                                          "sha256": {p.relative_to(base).as_posix(): sha(p) for p in self._files(phase, b)}})
        return 0

    def incomplete(self, phase: str, b: int, ids: list[str]) -> list[str]:
        """Exactly one record per planned scenario, in order, with its file; documented generation failures are allowed."""
        def rows(p):
            return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.is_file() else []
        gen = rows(self.instances(b) / "generation_log.jsonl")
        ok = [r["id"] for r in gen if r.get("ok") is True]
        out = [] if [r["id"] for r in gen] == ids else ["generation log does not list the planned scenarios exactly once in order"]
        if {p.stem for p in self.instances(b).glob("*.json")} != set(ok):
            out.append("instance files do not match the generation log")
        if phase != "generate":
            res = rows(self.out(phase, b) / "results.jsonl")
            if [r["id"] for r in res] != ids or [r["id"] for r in res if not r.get("missing_instance")] != ok:
                out.append("evaluation summary does not match the planned and generated scenarios")
            if {p.name for p in (self.out(phase, b) / "results").glob("*")} != {f"{i}_result.json" for i in ok}:
                out.append("result files do not match the generated scenarios")
        return out

    def finalize(self, commit: str | None = None) -> int:
        self._require(commit)
        step, why = self.next_step()
        if step is not None or why.startswith("STOPPED"):
            raise Refused(3, why or f"{step[0]} batch {step[1]} is not completed")
        if self.lock.exists():
            raise Refused(6, "a launch is active")
        bad = self.verify_completed() + self.unrecorded_files()
        if bad:
            raise Refused(5, bad[:3])
        if (self.ev / "primary_sha256.json").exists():
            raise Refused(3, "already finalized")
        write_new(self.ev / "primary_sha256.json", {**self._identity(commit), "sha256": self.primary_files()})
        return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=("manifest", "status", "check", "freeze", "generate", "evaluate", "finalize", "repeat"))
    ap.add_argument("--batch", type=int)
    ap.add_argument("--reviewed-commit")
    ap.add_argument("--note")
    ap.add_argument("--manifest", type=Path, default=MANIFEST)
    ap.add_argument("--workspace", type=Path, help="rehearsal only: directory outside the repository")
    a = ap.parse_args(argv)
    if a.command == "manifest":
        if a.manifest.exists():
            print(f"STOP: {a.manifest.name} already exists")
            return 3
        heldout.write_manifest(a.manifest, heldout.build_manifest(ROOT))
        return 0
    if a.command in ("generate", "evaluate") and a.batch is None:
        ap.error("--batch is required")
    try:
        x = Experiment(a.manifest, *((a.workspace / "m3", a.workspace / "m3_timing_repeat") if a.workspace else (EV, REPEAT_EV)))
        if a.command == "status" or a.command == "check":
            for s in x.steps + [("repeat", 0)]:
                print(f"{s[0]:9s} batch {s[1]}: {x.state(*s)}")
            print("next:", x.next_step())
            if a.command == "status":
                return 0
            found = x.problems(a.reviewed_commit) + x.verify_completed()
            print("frozen:", (x.ev / "frozen.json").is_file())
            m = snapshot(str(ROOT))
            print(f"Available RAM {m['available_ram_gib']} GiB (need {policy.ENTRY_MIN_AVAILABLE_GIB}); free disk {m['free_disk_gib']} GiB (need {policy.ENTRY_MIN_DISK_GIB})")
            print(*(["PROBLEMS:"] + found if found else ["PRECONDITIONS OK"]), sep="\n  ")
            return 5 if found else 0 if policy.entry_check(m["available_ram_bytes"], m["free_disk_bytes"])["passed"] else 2
        if a.command == "freeze":
            return x.freeze(a.reviewed_commit)
        if a.command == "finalize":
            return x.finalize(a.reviewed_commit)
        return x.launch(a.command, 0 if a.command == "repeat" else a.batch, a.reviewed_commit, a.note)
    except Refused as exc:
        print("REFUSED:", exc)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
