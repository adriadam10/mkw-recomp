#!/usr/bin/env python3
"""The same run with and without a change, in pairs (A B, B A, A B...), and the numbers of each side; it stops at once when A
does not show what the change is for, or B does not turn the change on.

Why: 39 of the 169 scripts written by hand on 01/01/2027 were this loop, each with its own mistakes (two jobs on one log, no
wait for the machine), and four of its comparisons said nothing: the stutter, the loads or the long prewarm they were about did
not happen without the fix either, and it was found at the end of the series. So the first run is A's, it has to show --sign,
and B's first one has to show --acts.

Usage: uv run tools/run/pairs.py NAME --b MKW_X=1 [--a MKW_X=0] --sign 'REGEX[>=N]' [--acts REGEX]
                                [--read LABEL:AGG:REGEX]... [--pairs 3] [--kind gp|race|tt|plain] [--seconds S]
                                [--bin-a build/mkw] [--bin-b scratchpad/wt-X/build/mkw] [--players 1 2 4] [--along N] [--summary]
  --sign   lines of A's log that show the problem, at least N of them (1). `--sign none:WHY` for a cost everybody sees, such
           as a time, with the reason
  --acts   a line of B's log that only the change writes. Without it, B is taken at its word, and the end says so
  --read   a number of the log per run: group 1 of REGEX (the line count for AGG count), AGG one of last, max, min, sum,
           median, count. The race's median and p99 frame times are always there, and what a frame spends on average (the
           game's interval, the recording, the waits, the GPU, its draws) over the race frames that every run has: a slower
           run gets less far, and a whole-run mean then compares two stretches of the course (02/01/2027)
  --players  2 to 4: split screen on virtual pads. Several numbers, one series each (NAME-1p, NAME-2p...)
  --along  the interval of each run every N race frames too: a difference that grows along the race
  --summary  reads the runs already made, and plays nothing
MKW_RUN_WHY and MKW_RUN_NEED as in any run; every other MKW_* and RACE_* passes to both sides. Each run waits for memory
(WAIT_MEM=30) and a quiet machine (WAIT_LOAD=20) by itself. Minutes: `job queue NAME uv run tools/run/pairs.py ...`.
Runs are NAME-a1, NAME-b1...; exit 3 when it stopped for lack of a sign, 1 when a run did not end well.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/runner"))
import abstat  # noqa: E402
import logread  # noqa: E402
from paths import Run  # noqa: E402

AGGS: dict[str, Callable[[list[float]], float]] = {
    "last": lambda v: v[-1], "max": max, "min": min, "sum": sum, "median": statistics.median, "count": len}  # fmt: skip
WELL = ("exit", "window_closed", "stopped")
SETTLE = 300  # race frames left out at its start: the countdown, and the first pipelines and textures
SPLIT = "tools/run/press-split{}.txt"
RACE_AT = re.compile(r"seq: enter IsSequenceFlag frame (\d+)")  # the race itself: a Grand Prix's ReadyRace is ~24 s before
SUBMITS, DRAWS = re.compile(r"perf: frame (\d+) submissions"), re.compile(r"\+[\d.]+/(\d+)")


def order(pairs: int) -> list[str]:
    """A B, B A, A B...: a machine that warms up does not fall on one side."""
    return [f"{side}{i}" for i in range(1, pairs + 1) for side in ("ab" if i % 2 else "ba")]


def sign(text: str) -> tuple[re.Pattern[str] | None, int]:
    if text.startswith("none:"):
        if len(text.split()) < 4:
            raise argparse.ArgumentTypeError("none:WHY, and the why in four words or more")
        return None, 0
    m = re.fullmatch(r"(.+?)(?:>=(\d+))?", text)
    return re.compile(m[1]), int(m[2] or 1)


def reading(text: str) -> tuple[str, str, re.Pattern[str]]:
    label, agg, regex = text.split(":", 2)
    if agg not in AGGS:
        raise argparse.ArgumentTypeError(f"{agg}: one of {' '.join(AGGS)}")
    return label, agg, re.compile(regex)


def log_lines(run: Run) -> list[str]:
    return run.log.read_text(encoding="utf-8", errors="replace").splitlines() if run.log.exists() else []


def summary_of(run: Run) -> dict | None:
    """NAME.json of a run that ended well, None of any other."""
    try:
        doc = json.loads(run.json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if doc.get("outcome") in WELL and not doc.get("useless") else None


class Here:
    """A run on this machine. Another one (a PC driven from here) has its own play, result and split-screen script."""

    def play(self, run: Run, env: dict[str, str], kind: str, seconds: int | None) -> int:
        cmd = [sys.executable, str(ROOT / "tools/runner/run.py"), "race", run.name, *([str(seconds)] if seconds else []), "--kind", kind]
        return subprocess.run(cmd, cwd=ROOT, env=env, check=False).returncode

    def result(self, run: Run) -> dict | None:
        return summary_of(run)

    def split(self, players: int) -> dict[str, str]:
        return {"MKW_VIRTUAL_PADS": str(players), "MKW_INPUT_SCRIPT": str(ROOT / SPLIT.format(players))}


def race_rows(run: Run) -> dict[int, dict[str, float]]:
    """The run's frames by their number since the race began, its draws among them where the log has them."""
    if not run.frames.is_file() or not run.log.is_file():
        return {}
    lines = log_lines(run)
    start = next((int(m[1]) for ln in reversed(lines) if (m := RACE_AT.search(ln))), None)
    if start is None and (begun := logread.read(run.log).race_start):
        start = begun["frame"]
    if start is None:
        return {}
    rows = {int(r["frame"]) - start: r for r in abstat.read_rows(run.frames)}
    for ln in lines:
        if (m := SUBMITS.search(ln)) and (row := rows.get(int(m[1]) - start)) and (found := DRAWS.findall(ln)):
            row["draws"] = float(max(map(int, found)))
    return {n: r for n, r in rows.items() if n >= 0}


def same_frames(runs: dict[str, dict[int, dict[str, float]]], along: int = 0) -> dict[str, dict[str, float]]:
    """Each run's means over the race frames that all of them reached, SETTLE after its start."""
    got = {s: r for s, r in runs.items() if r}
    last = min((max(r) for r in got.values()), default=0)
    out: dict[str, dict[str, float]] = {s: {} for s in runs}
    for side, rows in got.items():
        part = {n: r for n, r in rows.items() if SETTLE <= n <= last}
        for column in dict.fromkeys(k for r in part.values() for k in r):
            if column == "draws" or column.endswith("_us"):
                mean = statistics.mean(r[column] for r in part.values() if column in r)
                out[side][column if column == "draws" else f"{column[:-3]} ms"] = round(mean) if column == "draws" else round(mean / 1000, 2)
        for a in range(SETTLE, last, along or last + 1) if along else ():
            if block := [r["interval_us"] / 1000 for n, r in part.items() if a <= n < a + along]:
                out[side][f"interval ms from +{a}"] = round(statistics.mean(block), 2)
    return out


def numbers(run: Run, reads: list[tuple[str, str, re.Pattern[str]]], host: Here) -> dict[str, float]:
    if (doc := host.result(run)) is None:
        return {}
    race = (doc.get("frames") or {}).get("race") or {}
    out = {k: race[k] for k in ("median_ms", "p99_ms") if k in race}
    lines = log_lines(run)
    for label, agg, rx in reads:
        hits = [m for ln in lines if (m := rx.search(ln))]
        found = [1.0] * len(hits) if agg == "count" else [float(m[1]) for m in hits]
        if found or agg in ("count", "sum"):
            out[label] = AGGS[agg](found)
    return out


def table(name: str, pairs: int, reads: list[tuple[str, str, re.Pattern[str]]], host: Here, along: int = 0) -> list[str]:
    got = {s: numbers(Run(f"{name}-{s}"), reads, host) for s in order(pairs)}
    frames = {s: race_rows(Run(f"{name}-{s}")) if v else {} for s, v in got.items()}
    for side, means in same_frames(frames, along).items():
        got[side] |= means
    labels = list(dict.fromkeys(k for v in got.values() for k in v))
    out = []
    for label in labels:
        sides = {s: [got[f"{s}{i}"].get(label) for i in range(1, pairs + 1)] for s in "ab"}
        text = {s: " ".join("-" if x is None else f"{x:g}" for x in v) for s, v in sides.items()}
        diffs = [b - a for a, b in zip(sides["a"], sides["b"], strict=True) if a is not None and b is not None]
        out.append(f"{label}: A {text['a']} | B {text['b']}" + (
            f" | B - A median {statistics.median(diffs):+g} ({min(diffs):+g} to {max(diffs):+g}, {len(diffs)} pairs)" if diffs else ""))  # fmt: skip
    if bad := [s for s in got if host.result(Run(f"{name}-{s}")) is None]:
        out.append("missing, or did not end well: " + ", ".join(f"{name}-{s}" for s in bad))
    return out


def settings(pairs: list[str]) -> dict[str, str]:
    bad = [p for p in pairs if "=" not in p]
    if bad:
        sys.exit(f"pairs: {bad[0]}: a setting is MKW_X=VALUE")
    return dict(p.split("=", 1) for p in pairs)


def series(a: argparse.Namespace, name: str, players: int, host: Here) -> int:
    both = {"a": (settings(a.a), a.bin_a), "b": (settings(a.b), a.bin_b)}
    for side in order(0 if a.summary else a.pairs):
        extra, binary = both[side[0]]
        split = host.split(players) if players > 1 else {}
        env = {"WAIT_MEM": "30", "WAIT_LOAD": "20", "MKW_SEED": "1", **os.environ, **split, **extra}
        if binary:
            env["MKW_RUN_BIN"] = str(binary.absolute())
        run = Run(f"{name}-{side}")
        rc = host.play(run, env, "race" if split else a.kind, a.seconds)
        if host.result(run) is None:
            print(f"pairs: {run.name} did not end well (exit {rc}; {run.log}): the series stops")
            return 1
        pattern, least = a.sign
        if side == "a1" and pattern and (n := sum(bool(pattern.search(ln)) for ln in log_lines(run))) < least:
            print(f"pairs: NO SIGN: {run.name}, without the change, has {n} lines of /{pattern.pattern}/ (at least {least} "
                  "expected): what the change is for does not happen here, and the series would say nothing")  # fmt: skip
            return 3
        if side == "b1" and a.acts and not any(a.acts.search(ln) for ln in log_lines(run)):
            print(f"pairs: NO SIGN: {run.name} has no line of /{a.acts.pattern}/: the change was not on")
            return 3
    print("\n".join(table(name, a.pairs, a.read, host, a.along)))
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name")
    ap.add_argument("--a", nargs="*", action="extend", default=[], metavar="MKW_X=Y")
    ap.add_argument("--b", nargs="*", action="extend", default=[], metavar="MKW_X=Y")
    ap.add_argument("--bin-a", type=Path)
    ap.add_argument("--bin-b", type=Path)
    ap.add_argument("--sign", type=sign, required=True)
    ap.add_argument("--acts", type=re.compile)
    ap.add_argument("--read", type=reading, action="append", default=[])
    ap.add_argument("--pairs", type=int, default=3)
    ap.add_argument("--kind", choices=("gp", "race", "tt", "plain"), default="gp")
    ap.add_argument("--seconds", type=int)
    ap.add_argument("--players", type=int, nargs="+", choices=(1, 2, 3, 4), default=[1], metavar="N")
    ap.add_argument("--along", type=int, default=0, metavar="N")
    ap.add_argument("--summary", action="store_true")
    return ap


def checked(ap: argparse.ArgumentParser, argv: list[str] | None) -> argparse.Namespace:
    a = ap.parse_args(argv)
    if (settings(a.a), a.bin_a) == (settings(a.b), a.bin_b):
        ap.error("A and B are the same run: --b MKW_X=1, or --bin-b")
    return a


def play_all(a: argparse.Namespace, host: Here) -> int:
    for players in a.players:
        name = a.name if len(a.players) == 1 else f"{a.name}-{players}p"
        if len(a.players) > 1:
            print(f"== {players} player{'s' * (players > 1)}", flush=True)
        if rc := series(a, name, players, host):
            return rc
    if not a.acts:
        print("pairs: no --acts: nothing here shows that the change was on in B")
    return 0


def main(argv: list[str] | None = None) -> int:
    return play_all(checked(parser(), argv), Here())


if __name__ == "__main__":
    sys.exit(main())
