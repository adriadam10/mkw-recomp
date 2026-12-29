#!/usr/bin/env python3
"""The same race, driven by the game itself, at several frame rates and seeds: does it last the same? One line a seed
with each rate's median finish time and its difference from the first rate's, and the median over the seeds.

Why: checking the game logic above 60 Hz (MKW_LOGIC_HZ) took 32 hand-written scripts on 28/12/2026, each a build, a list
of runs and its own reader. Between seeds the same rate varies by 3 %, so one seed says nothing.

What each run is: the first Grand Prix race at one lap (RACE_GP=1, MKW_LAPS=1, MKW_LOGIC_HZ = the highest rate), over
when FINISHERS racers are in or after LIMIT seconds of race. Any of those variables set outside wins (MKW_RUN_NEED and
MKW_RUN_WHY are asked for by the runner as always). The time is the median of the first --top racers: when the race
closes, the rest get the same time, and `closed N` says how many of the --top have it (over half, the median is the
closing time, not the racers').

Usage:
  race_rates.py PREFIX [--rates 60,120] [--seeds 1-3] [--worktree DIR [--build]] [--top 11] [--dry-run]
  race_rates.py PREFIX --read       only the summary of runs already made (PREFIX60-s1, PREFIX120-s1...)
  --worktree plays that worktree's build/mkw, each run from a copy of this checkout's build/profile (a finished race
  changes the start of the next one); without it, build/mkw with its own profile. --build generates and builds there
  first (as heavy as any build). --beside 'CMD {name} {rate}' runs a reader next to each run.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runner"))
import logread
from paths import ROOT, Run

FINISHER = re.compile(r"race: finisher (\d+), ([\d.]+) s")
START = "IsSequenceFlag"


def numbers(text: str) -> list[int]:
    """"1-3,7" -> [1, 2, 3, 7]"""
    out: list[int] = []
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        try:
            out += range(int(lo), int(hi or lo) + 1)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{part!r}: a number or a range such as 1-3") from None
    return out


def name(prefix: str, rate: int, seed: int) -> str:
    return f"{prefix}{rate}-s{seed}"


def finishers(log: Path) -> list[float]:
    return [float(m[2]) for text, _ in logread.tail(log) if (m := FINISHER.search(text))]


def closed(times: list[float]) -> int:
    """How many share the last time: the race's end gave it to them."""
    n = Counter(times)[times[-1]] if times else 0
    return n if n > 1 else 0


def summary(prefix: str, rates: list[int], seeds: list[int], top: int) -> list[str]:
    out, diffs = [], {r: [] for r in rates[1:]}
    for seed in seeds:
        cells, base = [], None
        for rate in rates:
            times = finishers(Run(name(prefix, rate, seed)).log)[:top]
            if len(times) < top:
                cells.append(f"{rate}: {len(times)} of {top} in")
                continue
            median = statistics.median(times)
            cell = f"{rate}: {median:.2f} s, closed {closed(times)}"
            if rate == rates[0]:
                base = median
            elif base:
                diffs[rate].append((median / base - 1) * 100)
                cell += f", {diffs[rate][-1]:+.1f} %"
            cells.append(cell)
        out.append(f"seed {seed}  " + "  |  ".join(cells))
    for rate, d in diffs.items():
        if d:
            out.append(f"{rate} against {rates[0]}: median {statistics.median(d):+.1f} % over {len(d)} seeds "
                       f"({min(d):+.1f} to {max(d):+.1f})")
    return out


def race_env(rate: int, seed: int, rates: list[int], binary: Path | None) -> dict[str, str]:
    env = {"RACE_GP": "1", "RACE_SECS": "800", "MKW_LAPS": "1", "MKW_LOGIC_HZ": str(max(rates)), "MKW_RESOLUTION": "360",
           "MKW_SEQ_WATCH": "1", "MAX_BUSY": "0", "WAIT_LOAD": "20", "JOB_PARALLEL": "1"} | os.environ
    env |= {"MKW_FPS": str(rate), "MKW_SEED": str(seed)}
    if binary:
        env["MKW_RUN_BIN"] = str(binary)
    return env


def over(log: Path, last_frame: int, rate: int, wanted: int, limit: float) -> bool:
    starts = [p["frame"] for p in logread.read(log).phases if p["node"] == START]
    return len(finishers(log)) >= wanted or bool(starts) and last_frame - starts[-1] > limit * rate


def last_frame(frames: Path) -> int:
    try:
        with frames.open("rb") as f:
            f.seek(max(0, frames.stat().st_size - 400))
            return int(f.read().splitlines()[-2].split(b"\t")[0])
    except (OSError, ValueError, IndexError):
        return 0


def play(run: Run, env: dict[str, str], rate: int, a: argparse.Namespace) -> None:
    run.log.unlink(missing_ok=True)
    tools = ROOT / "tools/run"
    beside = None
    with run.log.with_suffix(".out").open("w") as out:
        game = subprocess.Popen([str(tools / "race.sh"), run.name, "1100"], cwd=ROOT, env=env, stdout=out, stderr=out)
        if a.beside:
            beside = subprocess.Popen(shlex.split(a.beside.format(name=run.name, rate=rate)), cwd=ROOT)
        while game.poll() is None:
            time.sleep(1)
            if over(run.log, last_frame(run.frames), rate, a.finishers, a.limit):
                subprocess.run([str(tools / "ctl.sh"), run.name, "exit"], stdout=subprocess.DEVNULL, check=False)
                game.wait()
    if beside:
        try:
            beside.wait(30)
        except subprocess.TimeoutExpired:
            beside.terminate()
    if not run.log.exists() or game.returncode and not finishers(run.log):
        sys.exit(f"{run.name}: did not run\n" + run.log.with_suffix(".out").read_text()[-1500:])


def fresh_profile(tree: Path) -> None:
    """The worktree's profile from this checkout's: it was made by an earlier copy, never the player's own."""
    mine = tree / "build/profile"
    if mine.resolve() == (ROOT / "build/profile").resolve():
        return
    shutil.rmtree(mine, ignore_errors=True)
    shutil.copytree(ROOT / "build/profile", mine, symlinks=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("prefix")
    ap.add_argument("--rates", type=numbers, default=[60, 120], help="the first is the reference")
    ap.add_argument("--seeds", type=numbers, default=[1, 2, 3])
    ap.add_argument("--top", type=int, default=11)
    ap.add_argument("--finishers", type=int, default=20)
    ap.add_argument("--limit", type=float, default=170, help="seconds of race")
    ap.add_argument("--worktree", type=Path)
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--beside")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.build and not a.worktree:
        ap.error("--build is for a --worktree")
    tree = a.worktree.resolve() if a.worktree else None
    if tree == ROOT:
        ap.error("--worktree is another checkout: without it this one's build/mkw is played")
    plan = [(rate, seed) for seed in a.seeds for rate in a.rates]
    if a.dry_run:
        print("\n".join(name(a.prefix, *p) for p in plan))
        return
    if not a.read:
        if a.build:
            for cmd in (["recomp/gen.py", "--exefs", "game/exefs"], ["tools/build/build.py"]):
                subprocess.run(["uv", "run", *cmd], cwd=tree, check=True)
        for rate, seed in plan:
            if tree:
                fresh_profile(tree)
            run = Run(name(a.prefix, rate, seed))
            play(run, race_env(rate, seed, a.rates, tree / "build/mkw" if tree else None), rate, a)
            print(f"{run.name}: {len(finishers(run.log))} in", flush=True)
    print("\n".join(summary(a.prefix, a.rates, a.seeds, a.top)))


if __name__ == "__main__":
    main()
