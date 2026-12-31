#!/usr/bin/env python3
"""The GPU's time phase by phase, from the file of MKW_GPU_PHASES (runtime/gfx/vk/diag/vk_passtime.c: every mark of every
frame of a run or of a capture's replay): ms per frame of each phase with its median and 99th percentile, the GPU idle
and the time between marks; the same for the frames past a length against the others; or one frame's marks in order.

Why: the log's line averages 600 frames and groups passes by size, so it cannot say which phase a late frame spent more
on, nor whether the GPU was late or waiting. The file has what each frame did, on the host's clock.

A phase is named by what it is (size, formats, program). --names FILE gives them other names: lines "REGEX<TAB>NAME",
the first that matches the whole description's start; phases of one name are added up. Names that come from the game's
files stay out of git: keep that file in build/. A replay's frames are its own presents, 1, 2, 3...: the first one loads
everything.

--frames compares the game's late frames with the others by what the GPU did during each of them, on the clock both
files have, not by the frame's number: the work of frame N ends after the game presented it, and the game waits for it
in frame N + 1. By number, a slow phase was looked for in the frame after its own (30/12/2026).

Usage: uv run tools/run/gpuphases.py FILE [--from N] [--to N] [--names FILE] [--top 40]
       uv run tools/run/gpuphases.py FILE --frames build/run/NAME.frames.tsv --over 20   (late frames, by their interval)
       uv run tools/run/gpuphases.py FILE --over 14     (without --frames: by the GPU's own time)
       uv run tools/run/gpuphases.py FILE --frame 5560  (that frame's marks: when, how long, what)
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/runner"))

import abstat  # noqa: E402  frames.tsv rows, less one cut mid-line
from report import pct  # noqa: E402

KEY = re.compile(r"\b([0-9a-f]{8})[0-9a-f]{56}\b")
IDLE, GAP = "idle until the next part", "between marks"


@dataclass
class Mark:
    phase: str
    ns: int
    draws: int = 0
    gap: int = 0    # before it: work nobody marked
    idle: int = 0   # before that: the GPU had nothing to do


@dataclass
class Frame:
    number: int
    host_ms: float   # when its first gap began, on plat_now_ns's clock (host_ms of MKW_FRAMES)
    marks: list[Mark]


@dataclass
class Sum:   # a frame, a phase's time each, without the order
    number: int
    ns: dict[str, int] = field(default_factory=dict)
    marks: dict[str, int] = field(default_factory=dict)
    draws: dict[str, int] = field(default_factory=dict)

    @property
    def busy(self) -> float:
        return sum(v for k, v in self.ns.items() if k != IDLE) / 1e6


def namer(path: Path | None) -> Callable[[str], str]:
    rules = []
    if path:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if not line or line.startswith("#"):
                continue
            rx, _, name = line.partition("\t")
            try:
                rules.append((re.compile(rx), name))
            except re.error as e:
                sys.exit(f"{path}:{n}: {rx!r} is no regular expression: {e}")
            if not name.strip():
                sys.exit(f"{path}:{n}: not REGEX<TAB>NAME: {line!r}")
    return lambda text: next((name for rx, name in rules if rx.match(text)), KEY.sub(r"\1", text))


def read(path: Path, name: Callable[[str], str], first: int = 0, last: int = 1 << 62) -> Iterator[Frame]:
    """The frames of the file, without the draws of =draw (their passes contain them) and without a last line cut short."""
    phases: dict[str, str | None] = {}
    with path.open(encoding="utf-8") as f:
        for line in f:
            if not line.endswith("\n"):
                return
            cells = line[:-1].split("\t")
            if cells[0] == "P":
                phases[cells[1]] = None if cells[2].startswith("draw ") else name(cells[2])
            elif cells[0] == "F" and first <= int(cells[1]) <= last:
                marks = []
                for cell in cells[3:]:
                    phase, *numbers = cell.split(",")
                    if (text := phases[phase]) is not None:
                        marks.append(Mark(text, *map(int, numbers)))
                yield Frame(int(cells[1]), float(cells[2]), marks)


def pieces(frame: Frame) -> Iterator[tuple[str, int, int]]:
    """What the GPU did, one after the other: phase, ns, draws."""
    for m in frame.marks:
        if m.idle:
            yield IDLE, m.idle, 0
        if m.gap:
            yield GAP, m.gap, 0
        yield m.phase, m.ns, m.draws


def empty(number: int) -> Sum:
    return Sum(number, defaultdict(int), defaultdict(int), defaultdict(int))


def put(s: Sum, phase: str, ns: int, draws: int, marks: int = 1) -> None:
    s.ns[phase] += ns
    s.marks[phase] += marks
    s.draws[phase] += draws


def add_up(frame: Frame) -> Sum:
    s = empty(frame.number)
    for piece in pieces(frame):
        put(s, *piece)
    return s


def during(frames: Iterable[Frame], rows: list[dict[str, float]]) -> list[Sum]:
    """What the GPU did in the interval of each of the game's frames (frames.tsv): those that lie in the file's time.
    MKW_PASS_TIMING=ab times the B blocks only: of a frame in the other ones nothing is known, and counted as a frame with
    no work it halved every mean of the frames on time (30/12/2026)."""
    ends = sorted((r["host_ms"], r["interval_us"] / 1e3, int(r["frame"])) for r in rows)
    out: list[Sum] = []
    i, first, at, last = 0, None, 0.0, 0
    holes: list[tuple[float, float]] = []
    sums = {number: empty(number) for *_, number in ends}
    for f in frames:
        if first is not None and f.number > last + 1:
            holes.append((at, f.host_ms))
        at, last = f.host_ms, f.number
        first = at if first is None else first
        for phase, ns, draws in pieces(f):
            end, begun = at + ns / 1e6, True
            while i < len(ends) and ends[i][0] <= at:
                i += 1
            k = i
            while k < len(ends) and ends[k][0] - ends[k][1] < end:
                part = min(end, ends[k][0]) - max(at, ends[k][0] - ends[k][1])
                put(sums[ends[k][2]], phase, round(max(part, 0) * 1e6), draws if begun else 0, int(begun))
                k, begun = k + 1, False
            at = end
    for end, lasted, number in ends:
        timed = first is not None and end - lasted >= first and end <= at
        if timed and not any(a < end and end - lasted < b for a, b in holes):
            out.append(sums[number])
    return out


def table(sums: list[Sum], top: int) -> list[str]:
    """Every phase's ms per frame over these frames, costliest first: mean, median, 99th percentile; marks and draws."""
    n = len(sums)
    names = {k for s in sums for k in s.ns}
    ms = {k: [s.ns.get(k, 0) / 1e6 for s in sums] for k in names}
    busy = [s.busy for s in sums]
    out = [f"{n} frames: GPU busy {statistics.fmean(busy):.2f} ms a frame (median {statistics.median(busy):.2f}, p99 "
           f"{pct(busy, 0.99):.2f}), idle {statistics.fmean(ms.get(IDLE, [0.0])):.2f}",
           f"{'mean':>7} {'share':>6} {'median':>7} {'p99':>7} {'marks':>6} {'draws':>7}  phase"]  # fmt: skip
    order = sorted((k for k in names if k != IDLE), key=lambda k: -sum(ms[k]))
    for k in order[:top]:
        v = ms[k]
        out.append(f"{statistics.fmean(v):7.3f} {100 * sum(v) / max(sum(busy), 1e-9):5.1f}% {statistics.median(v):7.3f} "
                   f"{pct(v, 0.99):7.3f} {sum(s.marks.get(k, 0) for s in sums) / n:6.1f} "
                   f"{sum(s.draws.get(k, 0) for s in sums) / n:7.1f}  {k}")  # fmt: skip
    if rest := order[top:]:
        out.append(f"{sum(sum(ms[k]) for k in rest) / n:7.3f}  ({len(rest)} more phases)")
    return out


def late(sums: list[Sum], is_late: Callable[[Sum], bool], what: str, top: int) -> list[str]:
    """What the late frames had more of: mean ms of each phase in them and in the others, by the difference."""
    a, b = [s for s in sums if not is_late(s)], [s for s in sums if is_late(s)]
    if not a or not b:
        return [f"{len(b)} of {len(sums)} frames {what}: nothing to compare"]
    names = {k for s in sums for k in s.ns}
    mean = {k: [sum(s.ns.get(k, 0) for s in side) / 1e6 / len(side) for side in (a, b)] for k in names}
    out = [f"{len(b)} of {len(sums)} frames {what}: GPU busy {statistics.fmean(s.busy for s in b):.2f} ms against "
           f"{statistics.fmean(s.busy for s in a):.2f}",
           f"{'late':>7} {'others':>7} {'more':>7}  phase"]  # fmt: skip
    for k in sorted(mean, key=lambda k: -abs(mean[k][1] - mean[k][0]))[:top]:
        out.append(f"{mean[k][1]:7.3f} {mean[k][0]:7.3f} {mean[k][1] - mean[k][0]:+7.3f}  {k}")
    return out


def timeline(frame: Frame) -> list[str]:
    at = 0
    out = [f"frame {frame.number}, from {frame.host_ms:.3f} ms on the host's clock", f"{'at':>8} {'ms':>8} {'draws':>6}  phase"]
    for phase, ns, draws in pieces(frame):
        out.append(f"{at / 1e6:8.3f} {ns / 1e6:8.3f} {draws or '':>6}  {phase}")
        at += ns
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    ap.add_argument("--from", type=int, default=0, dest="first")
    ap.add_argument("--to", type=int, default=1 << 62, dest="last")
    ap.add_argument("--names", type=Path)
    ap.add_argument("--frames", type=Path, help="the run's NAME.frames.tsv (MKW_FRAMES)")
    ap.add_argument("--over", type=float, help="ms: the frames longer than this against the others")
    ap.add_argument("--frame", type=int, help="this frame's marks in order")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args()
    name = namer(a.names)
    if a.frame is not None:
        if found := next(read(a.file, name, a.frame, a.frame), None):
            print("\n".join(timeline(found)))
            return 0
        numbers = [f.number for f in read(a.file, name)] or [0]
        sys.exit(f"frame {a.frame} is not in {a.file}, which has {min(numbers)} to {max(numbers)}")
    sums = [add_up(f) for f in read(a.file, name, a.first, a.last)]
    if not sums:
        sys.exit(f"{a.file}: no frames there")
    print("\n".join(table(sums, a.top)))
    if a.over is not None:
        lasted = {s.number: s.busy for s in sums}
        if a.frames:
            rows = abstat.read_rows(a.frames)
            lasted = {int(r["frame"]): r["interval_us"] / 1e3 for r in rows}
            if not (sums := during(read(a.file, name, a.first, a.last), rows)):
                sys.exit(f"{a.file} and {a.frames} have no moment in common: two runs, or a GPU whose clock cannot be compared "
                         "with the processor's (the run's log says so: no VK_KHR_calibrated_timestamps)")  # fmt: skip
        what = f"over {a.over:g} ms ({'their interval' if a.frames else 'of GPU'})"
        print("\n" + "\n".join(late(sums, lambda s: lasted[s.number] > a.over, what, a.top)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
