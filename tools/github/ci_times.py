#!/usr/bin/env python3
"""Where a run of the CI spends its time: seconds by job and step, the caches restored, the slowest tests; or two runs.

Why: read by hand 75 times in a week, in 33 sessions, each with its own filter of `gh run view` and of the jobs' logs
(02/01/2027).

Usage: uv run tools/github/ci_times.py [RUN]                 the last finished run of main by default
       uv run tools/github/ci_times.py RUN --against OLDER   seconds of each job and step in both, the largest change first
  RUN: a run's number, or a commit (its ci.yml run). --least S: steps under S seconds are left out (5); --tests N: slowest
  tests of each job (5), from the lines of pytest's --durations.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ghapi  # noqa: E402

ACTIONS = "repos/{owner}/{repo}/actions"  # gh fills both in from the current repository
COLOR = re.compile(r"\x1b\[[0-9;]*m")
TEST = re.compile(r"^(\d+\.\d+)s (call|setup|teardown)\s+(\S.*)$")
NOTE = re.compile(r"Cache (?:restored from key|hit for(?: restore-key)?): |^=* ?\d+ (?:passed|failed)\b.* in [\d.]+s|^what the tests compile: ")


def seconds(row: dict) -> int:
    """From start to end of a job or step; 0 for one that did not run."""
    if not row.get("started_at") or not row.get("completed_at"):
        return 0
    start, end = (datetime.fromisoformat(row[k]) for k in ("started_at", "completed_at"))
    return max(0, int((end - start).total_seconds()))


def read_log(log: str) -> tuple[list[str], list[tuple[float, str]]]:
    """The lines that say what was cached, tested and compiled, and the tests' times, slowest first."""
    notes, tests, keys = [], {}, set()
    for raw in log.splitlines():
        line = COLOR.sub("", raw.partition("Z ")[2] if re.match(r"\d{4}-\d\d-\d\dT", raw) else raw).strip()
        if m := TEST.match(line):
            tests[f"{m[3]} ({m[2]})"] = float(m[1])
        elif NOTE.search(line):
            key = line.rsplit(" ", 1)[-1] if line.startswith("Cache ") else line   # a cache is said twice: hit, restored
            if key not in keys:
                notes.append(line.strip("= "))
            keys.add(key)
    return notes, sorted(((s, name) for name, s in tests.items()), reverse=True)


def run_id(what: str | None) -> int:
    if what and what.isdigit() and len(what) > 8:
        return int(what)
    if what:
        sha = subprocess.run(["git", "rev-parse", "-q", "--verify", f"{what}^{{commit}}"], capture_output=True, text=True, check=False)
        if sha.returncode:
            sys.exit(f"ci_times: no run or commit {what} here")
        query = f"head_sha={sha.stdout.strip()}"
    else:
        query = "branch=main&status=success"
    runs = ghapi.api(f"{ACTIONS}/workflows/ci.yml/runs?{query}&per_page=1")["workflow_runs"]
    if not runs:
        sys.exit(f"ci_times: no ci.yml run for {what or 'main'}")
    return runs[0]["id"]


def jobs_of(run: int) -> list[dict]:
    jobs = ghapi.api(f"{ACTIONS}/runs/{run}/jobs?per_page=100")["jobs"]
    return sorted((j for j in jobs if seconds(j)), key=seconds, reverse=True)


def show(run: int, least: int, ntests: int) -> None:
    jobs = jobs_of(run)
    with ThreadPoolExecutor(8) as pool:
        logs = list(pool.map(lambda j: read_log(ghapi.text(f"{ACTIONS}/jobs/{j['id']}/logs")) if j["status"] == "completed" else ([], []), jobs))
    print(f"run {run}: {len(jobs)} jobs, the longest {seconds(jobs[0]) if jobs else 0} s")
    for job, (notes, tests) in zip(jobs, logs, strict=True):
        print(f"\n{seconds(job)} s  {job['name']}{'' if job['conclusion'] == 'success' else ' (' + str(job['conclusion'] or job['status']) + ')'}")
        for step in sorted(job["steps"], key=seconds, reverse=True):
            if seconds(step) >= least:
                print(f"  {seconds(step):4} s  {step['name']}")
        for note in notes:
            print(f"    {note[:200]}")
        for s, name in tests[:ntests]:
            print(f"    {s:6.1f} s  {name}")


def changes(old: list[dict], new: list[dict], least: int) -> list[tuple[int, int, str]]:
    """(before, after, name) of every job and step that is at least `least` seconds in one of them, the largest change first."""
    def flat(jobs: list[dict]) -> dict[str, int]:
        return {k: s for j in jobs for k, s in [(j["name"], seconds(j)), *((f"{j['name']} / {t['name']}", seconds(t)) for t in j["steps"])]}

    a, b = flat(old), flat(new)
    rows = [(a.get(k, 0), b.get(k, 0), k) for k in a | b if max(a.get(k, 0), b.get(k, 0)) >= least]
    return sorted(rows, key=lambda r: -abs(r[1] - r[0]))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run", nargs="?")
    ap.add_argument("--against", metavar="OLDER")
    ap.add_argument("--least", type=int, default=5)
    ap.add_argument("--tests", type=int, default=5)
    a = ap.parse_args()
    run = run_id(a.run)
    if not a.against:
        return show(run, a.least, a.tests)
    older = run_id(a.against)
    print(f"seconds in run {older} and in {run}")
    for before, after, name in changes(jobs_of(older), jobs_of(run), a.least):
        print(f"{before:5} {after:5} {after - before:+5}  {name}")
    return None


if __name__ == "__main__":
    main()
