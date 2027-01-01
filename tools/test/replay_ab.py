#!/usr/bin/env python3
"""Two variants of the back end compared on captures: the picture, and the GPU's and the CPU's time with their noise.

Why: replay.sh compares a replay with its chunked self; every other comparison (a setting on and off, two binaries) was a
script of the day, 14 of them on 26/12/2026, each with its own pairs, clocks and waits: one took too few pairs and its
saving went from 0.75 to 0.5 ms when repeated. Here the runs go A B B A, with the GPU's clocks fixed, and B - A comes with
its 95 % interval over the pairs; the pictures of the first pair are compared frame by frame (dircmp.py).

A capture of few frames is noisy: `race` (4) gave +-0.9 ms of GPU over 5 pairs, 8 minutes; race2pl (82) and race4pl (70)
are the ones for a time, any for the picture (--pairs 0).

Usage: uv run tools/test/replay_ab.py CAPTURE[,CAPTURE...] --b MKW_X=1 [--a MKW_X=0] [--bin-b PATH] [--pairs 6] [--par]
       (--a and --b: settings, as many as needed; --bin-b: another build/mkw for B; --pairs 0: the pictures only;
       --par: recorded in chunks, as the game does, for the MKW_REPLAY_PAR_* settings, which a serial replay ignores:
       two comparisons of 28/12/2026, #1410 and #1421, were queued without it and would have said "no difference".
       A replay with no submission in chunks is an error then)
"""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/runner"))
from abstat import t95  # noqa: E402

END = re.compile(r"submits replayed in [\d.]+ ms, \d+ presents")
CPU = re.compile(r"cap: frame \d+: submits ([\d.]+) ms \(CPU ([\d.]+) ms\)")
# vk_passtime.c, the last line: the frames past the first. "Outside" is the GPU waiting and what is between marks, 99 %
# of a short replay
GPU = re.compile(r"vk: GPU ms per frame by pass size .*?\(all ([\d.]+);.*?\); outside ([\d.]+)")
# ...and the line after it, of the timer that puts a clock on every mark. The one before 30/12/2026 had passes and
# dispatches only and counted the first frame, which loads everything: against it any binary is "faster" or "slower"
MARKS = re.compile(r"vk: GPU ms per frame outside passes and programs .*?between marks")
CHUNKED = re.compile(r"perf: replay in chunks: (\d+) submissions")


def order(pairs: int) -> list[str]:
    """A B, B A, A B...: a slow drift of the machine falls once on each side."""
    return [s for i in range(pairs) for s in ("AB" if i % 2 == 0 else "BA")]


def times(log: str) -> dict[str, float]:
    """ms per present of one replay's log past the first frame (it loads everything): the GPU's marked work, the
    recording's CPU and its time on the clock (what chunks shorten: their CPU is spread over threads)."""
    out: dict[str, float] = {}
    if not END.search(log):
        return out
    if submits := CPU.findall(log)[1:]:
        out["cpu"] = statistics.median(float(cpu) for _, cpu in submits)
        out["wall"] = statistics.median(float(wall) for wall, _ in submits)
    if g := GPU.findall(log):
        out["gpu"] = round(float(g[-1][0]) - float(g[-1][1]), 3)
    return out


def chunked(log: str) -> bool:
    return any(int(n) for n in CHUNKED.findall(log))


def verdict(a: list[float], b: list[float]) -> str:
    """B - A over the pairs (the n-th of each side), with the 95 % interval."""
    d = [y - x for x, y in zip(a, b)]
    mean, base = statistics.fmean(d), statistics.fmean(a)
    if len(d) < 3:
        return f"A {base:.2f}, B {base + mean:.2f} ms a present ({len(d)} pairs: too few to judge)"
    half = t95(len(d) - 1) * statistics.stdev(d) / math.sqrt(len(d))
    said = f"B {'slower' if mean > 0 else 'faster'}" if abs(mean) > half else "no difference past the noise"
    return f"A {base:.2f}, B {base + mean:.2f} ms a present; B - A {mean:+.2f} +- {half:.2f} (95 %, {len(d)} pairs): {said}"


def replay(cap: Path, name: str, sets: list[str], binary: Path | None, mode: str) -> str:
    env = {"MKW_GPU_CLOCKS": "peak", "MKW_PASS_TIMING": "1", **os.environ, "MODES": mode, "COMPARE": "0",
           **dict(s.split("=", 1) for s in sets)}  # fmt: skip
    if binary:
        env["REPLAY_BIN"] = str(binary)
    r = subprocess.run(
        ["tools/test/replay.sh", str(cap), name], cwd=ROOT, env=env, capture_output=True, text=True, check=False
    )
    log = cap / name / f"{mode}.log"
    text = log.read_text(errors="replace") if log.exists() else ""
    if not END.search(text):  # the exit code alone also says that the picture differs from the game's
        sys.exit(f"replay_ab: {cap.name} {name} did not reach the end:\n{(r.stdout + r.stderr)[-1500:]}")
    if GPU.search(text) and not MARKS.search(text):
        sys.exit(f"replay_ab: {cap.name} {name}: a binary from before 30/12/2026 ({log}): its GPU time is another measure (no "
                 "copies nor uploads, the first frame in it) and it records on one thread. MKW_PASS_TIMING=0 compares the "
                 "rest")  # fmt: skip
    if mode == "par" and not chunked(text):
        sys.exit(f"replay_ab: {cap.name} {name}: --par, but no submission went in chunks ({log}): both sides would be the "
                 "serial replay. A setting that keeps it serial is on (MKW_DUMP, an op timing)")  # fmt: skip
    return text


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("captures", help="names in build/cap or folders, with commas")
    # extend: with "--a X --a Y" only Y counted, and one side ran without the setting under test (01/01/2027)
    ap.add_argument("--a", nargs="*", action="extend", default=[], metavar="MKW_X=Y")
    ap.add_argument("--b", nargs="*", action="extend", default=[], metavar="MKW_X=Y")
    ap.add_argument("--bin-b", type=Path)
    ap.add_argument("--pairs", type=int, default=6)
    ap.add_argument("--par", action="store_true", help="record in chunks (MKW_REPLAY_PAR=1)")
    a = ap.parse_args()
    mode = "par" if a.par else "serial"
    if not a.b and not a.bin_b:
        ap.error("nothing differs: give --b or --bin-b")
    if bad := [s for s in a.a + a.b if "=" not in s]:
        ap.error(f"not NAME=VALUE: {' '.join(bad)}")
    if not a.par and (chunks := [s for s in a.a + a.b if re.match(r"MKW_(REPLAY|TEMPORAL)_PAR", s)]):
        ap.error(f"a serial replay ignores {' '.join(chunks)}: add --par")
    sides = {"A": (a.a, None), "B": (a.b, a.bin_b.resolve() if a.bin_b else None)}
    for word in a.captures.split(","):
        cap = Path(word) if Path(word, "capture.zst").exists() else ROOT / "build/cap" / word
        got: dict[str, list[dict[str, float]]] = {"A": [], "B": []}
        for i, side in enumerate(order(max(1, a.pairs))):
            # the first pair's pictures stay for dircmp; the rest write over one folder
            got[side].append(times(replay(cap, f"ab-{side}" if i < 2 else "ab-more", *sides[side], mode)))
        shown = subprocess.run(["uv", "run", "tools/imagen/dircmp.py", str(cap / "ab-A" / mode), str(cap / "ab-B" / mode),
                                "--worst", "2"], cwd=ROOT, capture_output=True, text=True, check=False).stdout  # fmt: skip
        print(
            f"== {cap.name}: " + " ".join(ln for ln in shown.splitlines() if "frames:" in ln or ln.startswith("worst"))
        )
        for what in ("gpu", "cpu", "wall"):
            x, y = ([t[what] for t in got[s] if what in t] for s in "AB")
            if a.pairs and x and len(x) == len(y):
                print(f"  {what}: {verdict(x, y)}", flush=True)


if __name__ == "__main__":
    main()
