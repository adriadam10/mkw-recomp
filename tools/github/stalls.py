#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# ///
"""Frames of over a second in many players' logs: how many no counter explains, by version, and what their logs say of them.

Why: a player's "it freezes sometimes" is a `worst frame` of 1 to 3 s with no pipeline, texture, replay or GPU wait in it: 28
of the 236 logs of 0.1.27 to 0.1.30 with frame times had some in mid-session (02/01/2027). From the version after those the
log names what held such a frame (`stop:` lines, runtime/core/kernel/kernel_stop.c): this adds them up by the last thread of
the chain, and by what the system said.

A frame counts as unexplained when its counters leave over 800 ms of it without a cause; the first 3,000 frames (the boot and
the first load) are left out.

Usage: uv run tools/github/stalls.py [LOG or FOLDER]... [--list 20]
       (default: scratchpad/issues scratchpad/rl)
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r"\(MKW Recomp ([\w.-]+)\)")
WORST = re.compile(r"worst frame (\d+): ([\d.]+) ms; pipeline build ([\d.]+), texture upload ([\d.]+) \(astc [\d.]+\), "
                   r"replay ([\d.]+), fence/present wait ([\d.]+), pacing ([\d.]+)")  # fmt: skip
CHAIN = re.compile(
    r"stop: frame \d+ has taken \d+ ms; the thread that presents: (.*?)\. The game's threads that wait for nothing: "
)
SYSTEM = re.compile(r"stop: frame \d+: by the system: (.*)")
WATCH = re.compile(r"stop: frame \d+: \d+ ms (in which this watch did not run|waiting for the kernel's lock)")
BOOT = 3000


def end(chain: str) -> str:
    """The last thread of a chain of waits, without its handle: what it does and where."""
    return re.sub(r"0x[0-9a-f]+ ", "", chain.split("; ")[-1].split(", last woken by")[0], count=1)


def read(text: str) -> tuple[str, dict[int, float], Counter[str]]:
    """The version, the unexplained frames with their ms, and the causes its `stop:` lines name."""
    frames: dict[int, float] = {}
    for m in WORST.finditer(text):
        ms, *known = map(float, m.groups()[1:])
        if int(m[1]) > BOOT and ms > 1000 and ms - sum(known) > 800:
            frames[int(m[1])] = ms
    causes: Counter[str] = Counter(end(c) for c in CHAIN.findall(text))
    causes.update(WATCH.findall(text))
    for said in SYSTEM.findall(text):
        causes.update({f"system: {thread}" for thread in said.split("; ")})
    version = VERSION.search(text)
    return version[1] if version else "?", frames, causes


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("paths", nargs="*", type=Path)
    p.add_argument("--list", type=int, default=20, help="logs with the most of them")
    a = p.parse_args()
    paths = a.paths or [ROOT / "scratchpad" / d for d in ("issues", "rl")]
    files = [f for x in paths for f in (sorted(x.rglob("*.log")) if x.is_dir() else [x])]
    rows: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    causes: Counter[str] = Counter()
    worst: list[tuple[int, str, Path]] = []
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        if "worst frame" not in text:
            continue
        version, frames, named = read(text)
        row = rows[version]
        row[0], row[1], row[2] = row[0] + 1, row[1] + bool(frames), row[2] + len(frames)
        causes.update(named.keys())
        if frames:
            worst.append((len(frames), version, f))
    print(f"{'version':12} {'logs':>5} {'with':>5} {'frames':>7}")
    for version, row in sorted(rows.items(), key=lambda r: [int(n) for n in re.findall(r"\d+", r[0])]):
        print(f"{version:12} {row[0]:5} {row[1]:5} {row[2]:7}")
    for cause, n in causes.most_common(a.list):
        print(f"{n:4} logs  {cause}")
    for n, version, f in sorted(worst, key=lambda w: -w[0])[: a.list]:
        print(f"{n:4} frames  {version:10} {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
