#!/usr/bin/env python3
"""The jobs of the game's engine, from the file of MKW_GAME_JOBS (runtime/core/diag/gamejobs.c: every job and every followed
function of a run, with its thread, its length and its processor time): ms per frame of each, each thread's time, the
chain of jobs each frame waited for, what the late frames had more of, and one frame in order.

Why: a profile by function is flat (the first function of the game 4.8 %), and says nothing of what ran beside what. For a
PC with few processors the sum of processor time counts; for a frame's length, only the jobs on its chain do.

A time is a thing's own, without what ran inside it: "wall" from its start to its end, "cpu" the processor time of it. Wall
well over cpu: it waited, or its thread had no processor. A job's name is the one the list gives the function it runs
("name main+0xOFF NAME"); in it {1} is the second word of the job's owner (a string, a function's or a class's name) and
{4"} the name that the object at the fifth holds, for the functions that only pass on to what their owner holds.

The chain, from the end of a frame back to its start: the job that ended last; before a job, the one its thread had just
finished, or, when the thread had been idle, the one that ended last before it, on whichever thread. It is a guess (the
graph's edges are not in the file), good where jobs start as soon as they can. What only waits for others is not on it: the
list says so, "waits NAME", with the whole name. {thread} in a name is the name of the thread it ran on.

A frame is what the span named "frame" says, or with --frames each row of the run's NAME.frames.tsv; those of a block
without recording (MKW_JOB_TIMES=ab), and those not whole between --from and --to, are left out.

Usage: uv run tools/run/gamejobs.py FILE.out [--list FILE] [--frames build/run/NAME.frames.tsv] [--from MS] [--to MS]
                                   [--top 40] [--over MS] [--chain] [--frame N]
       MS: the host's clock, as host_ms in frames.tsv
"""

from __future__ import annotations

import argparse
from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass, field
from heapq import merge
from pathlib import Path
import re
import statistics
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/runner"))

import abstat  # noqa: E402  frames.tsv rows, less one cut mid-line
from report import pct  # noqa: E402

MS = 10000  # the file's unit, 100 ns, in one
IDLE = 50  # 5 us: a thread that starts a job this soon after another was not idle
BEFORE = 1000 * MS  # read from this long before --from: what ran inside a record that was open then
LOOSE = 65536  # records with nothing around them yet; those of a thread whose outer function is not followed never have
WAITS = " (waits)"
Names = dict[str, str]


@dataclass
class Lane:  # a thread's records, in the order they ended
    name: str = ""
    start: array[int] = field(default_factory=lambda: array("q"))
    end: array[int] = field(default_factory=lambda: array("q"))
    kind: array[int] = field(default_factory=lambda: array("q"))
    wall: array[int] = field(default_factory=lambda: array("q"))  # its own, without what ran inside it
    cpu: array[int] = field(default_factory=lambda: array("q"))
    leaf: array[int] = field(default_factory=lambda: array("b"))  # nothing ran inside it


@dataclass
class File:
    lanes: dict[int, Lane]
    kinds: dict[int, str]
    lost: dict[str, int] = field(default_factory=dict)  # by thread: records its full ring had no room for


def read_list(path: Path) -> Names:
    """main+0xOFF -> the name the list gives it, "span main+0xOFF" that of a followed function, "waits NAME" a mark."""
    names = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("waits "):
            names[line.strip()] = WAITS
        if m := re.match(r"(name|jobs|thread|span) (main\+0x[0-9a-f]+)\s+(.+?)( by x\d+(\+0x[0-9a-f]+)?)?\s*$", line):
            names[m[2] if m[1] == "name" else "span " + m[2]] = m[3]
    return names


def word_name(word: str, names: Names, held: bool = False) -> str:
    if word.startswith('"'):
        return word[1:-1]
    word, _, holds = word.partition('="')
    if held:
        return holds[:-1] or "?"
    at, _, first = word.partition(">")
    if name := names.get(at) or names.get(first):
        return name
    if at.startswith("main+") or not first:
        return at if at.startswith("main+") else str(int(at, 16))
    return first


def on(name: str, lane: Lane) -> str:
    """A kind's name on a thread."""
    return name.replace("{thread}", lane.name)


def kind_name(cells: list[str], names: Names) -> str:
    """The cells of a K line after the number: span, function, name, value; or job, colour, owner, run, words."""
    if cells[0] == "span":
        name = names.get("span " + cells[1], cells[2])  # the list may have changed since the run
        name += "" if cells[3] == "-" else " " + word_name(cells[3], names)
    else:
        run, words = cells[3], cells[4:]
        held = re.compile(r'\{(\d)("?)\}')
        name = held.sub(lambda m: word_name(words[int(m[1])], names, bool(m[2])), names.get(run, run))
    return name + names.get("waits " + name, "")


def nest(lane: Lane, start: int, end: int, cpu: int, kind: int, open_: list[tuple[int, int, int]]) -> None:
    """Adds a record: what ended before it and began after it ran inside it."""
    inner_wall = inner_cpu = 0
    leaf = 1
    while open_ and open_[-1][0] >= start:
        _, w, c = open_.pop()
        inner_wall, inner_cpu, leaf = inner_wall + w, inner_cpu + c, 0
    open_.append((start, end - start, cpu))
    lane.start.append(start)
    lane.end.append(end)
    lane.kind.append(kind)
    lane.wall.append(max(0, end - start - inner_wall))
    lane.cpu.append(max(0, cpu - inner_cpu))
    lane.leaf.append(leaf)


def read(path: Path, names: Names, first: float = 0, last: float = float("inf")) -> File:
    f = File(defaultdict(Lane), {0: "others"})
    open_: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    lost: dict[int, int] = defaultdict(int)  # of each thread, so far
    now = 0
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.endswith("\n"):
                break  # cut short: the run was killed
            what, number, *cells = line[:-1].split("\t")
            if what == "R":
                base = round(float(cells[0]) * MS)
                start, wall = map(int, cells[-1].split(",")[1:3])  # the one that ended last
                now = base + start + wall
                if base > last * MS or now < first * MS - BEFORE:
                    continue
                n = int(number)
                lane, inside = f.lanes[n], open_[n]
                for cell in cells[1:]:
                    kind, start, wall, cpu = map(int, cell.split(","))
                    nest(lane, base + start, base + start + wall, cpu, kind, inside)
                del inside[:-LOOSE]
            elif what == "K":
                f.kinds[int(number)] = kind_name(cells, names)
            elif what == "T":
                f.lanes[int(number)].name = cells[1] if cells[1] != "-" else f"thread {cells[0]}"
            elif what == "D":
                n = int(number)
                if first * MS <= now <= last * MS:
                    f.lost[f.lanes[n].name] = f.lost.get(f.lanes[n].name, 0) + int(cells[0]) - lost[n]
                lost[n] = int(cells[0])
    f.lanes = {n: lane for n, lane in f.lanes.items() if lane.start}
    return f


def read_names(path: Path, names: Names) -> tuple[dict[int, str], dict[int, str]]:
    """Without the records: each kind's name, and the engine's name of each host thread that has one."""
    kinds, threads = {}, {}
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line[0] in "KT" and line.endswith("\n"):
                what, number, *cells = line[:-1].split("\t")
                if what == "K":
                    kinds[int(number)] = kind_name(cells, names)
                elif cells[1] != "-":
                    threads[int(cells[0])] = cells[1]
    return kinds, threads


@dataclass
class Frames:  # in the file's unit; frame i is what ended in (start[i], end[i]], and is called number[i]
    start: list[int]
    end: list[int]
    number: list[int]

    def of(self, t: int) -> int:
        """The frame of what ended then, -1 outside them."""
        i = bisect_left(self.start, t) - 1
        return i if i >= 0 and t <= self.end[i] else -1


def with_records(f: File, frames: Frames) -> Frames:
    """Without the frames of the blocks that record nothing (MKW_JOB_TIMES=ab)."""
    busiest = max(f.lanes.values(), key=lambda lane: len(lane.end))
    seen = sorted({frames.of(t) for t in busiest.end} - {-1})
    return Frames(*([v[i] for i in seen] for v in (frames.start, frames.end, frames.number)))


def frames_of(f: File, path: Path | None, first: float = 0, last: float = float("inf")) -> Frames:
    """Those that lie whole between the two moments."""
    if path:
        rows = abstat.read_rows(path)
        rows = [(round(r["host_ms"] * MS), round(r["interval_us"] * MS / 1000), int(r["frame"])) for r in rows]
        lo = max(first * MS, min(lane.start[0] for lane in f.lanes.values()))
        hi = min(last * MS, max(lane.end[-1] for lane in f.lanes.values()))
        rows = [(at, length, n) for at, length, n in rows if lo <= at - length and at <= hi]
        return with_records(f, Frames([a - b for a, b, _ in rows], [a for a, _, _ in rows], [n for *_, n in rows]))
    for lane in f.lanes.values():
        at = [i for i, k in enumerate(lane.kind) if f.kinds[k] == "frame"]
        if at:  # to the start of the next, or to its own end when nothing was recorded after it
            start = [lane.start[i] for i in at]
            end = [b if b - lane.end[i] < 5 * MS else lane.end[i] for i, b in zip(at, [*start[1:], 1 << 62])]
            whole = [(a, b, i) for i, (a, b) in enumerate(zip(start, end)) if first * MS <= a and b <= last * MS]
            return Frames(*([x[i] for x in whole] for i in range(3)))
    sys.exit("no span named frame in the list: give the run's frames with --frames")


Rows = dict[str, dict[int, list[int]]]  # name -> frame -> times, wall, cpu


def by_frame(f: File, frames: Frames) -> tuple[Rows, dict[int, list[int]]]:
    rows: Rows = defaultdict(dict)
    threads: dict[int, list[int]] = {}
    for number, lane in f.lanes.items():
        total = [0, 0, 0]
        names = {k: on(f.kinds[k], lane) for k in set(lane.kind)}
        for i, end in enumerate(lane.end):
            n = frames.of(end)
            if n < 0:
                continue
            row = rows[names[lane.kind[i]]].setdefault(n, [0, 0, 0])
            for r in (row, total):
                r[0] += 1
                r[1] += lane.wall[i]
                r[2] += lane.cpu[i]
        threads[number] = total
    return rows, threads


def table(rows: Rows, n: int, top: int) -> list[str]:
    total = sum(r[2] for v in rows.values() for r in v.values()) or 1
    out = [
        f"{'cpu':>7} {'share':>6} {'wall':>7} {'median':>7} {'p99':>7} {'times':>7}  ms a frame; median, p99: of wall"
    ]
    order = sorted(rows, key=lambda k: -sum(r[2] for r in rows[k].values()))
    for k in order[:top]:
        v = rows[k].values()
        wall = [r[1] / MS for r in v] + [0.0] * (n - len(v))
        cpu = sum(r[2] for r in v)
        out.append(f"{cpu / n / MS:7.3f} {100 * cpu / total:5.1f}% {sum(wall) / n:7.3f} {pct(wall, 0.5):7.3f} "
                   f"{pct(wall, 0.99):7.3f} {sum(r[0] for r in v) / n:7.1f}  {k}")  # fmt: skip
    if rest := order[top:]:
        out.append(f"{sum(r[2] for k in rest for r in rows[k].values()) / n / MS:7.3f}  ({len(rest)} more)")
    return out


def late(rows: Rows, frames: Frames, over: float, top: int) -> list[str]:
    n = len(frames.start)
    is_late = [frames.end[i] - frames.start[i] > over * MS for i in range(n)]
    count = [n - sum(is_late), sum(is_late)]
    if not all(count):
        return [f"{count[1]} of {n} frames over {over:g} ms: nothing to compare"]
    mean = {}
    for k, v in rows.items():
        s = [[0, 0], [0, 0]]
        for i, r in v.items():
            s[is_late[i]][0] += r[1]
            s[is_late[i]][1] += r[2]
        mean[k] = [s[side][what] / count[side] / MS for side in (1, 0) for what in (0, 1)]
    out = [f"{count[1]} of {n} frames over {over:g} ms"]
    out.append(f"{'wall':>7} {'others':>7} {'more':>7} {'cpu':>7} {'others':>7}  ms a frame")
    for k in sorted(mean, key=lambda k: -abs(mean[k][0] - mean[k][2]))[:top]:
        w, c, ow, oc = mean[k]
        out.append(f"{w:7.3f} {ow:7.3f} {w - ow:+7.3f} {c:7.3f} {oc:7.3f}  {k}")
    return out


class Chain:
    """What ran back from a moment, job after job, over the records with nothing inside them that did not only wait."""

    def __init__(self, f: File):
        self.f = f
        waits = {k for k, name in f.kinds.items() if name.endswith(WAITS)}
        each = [
            [(lane.end[i], n, i) for i, leaf in enumerate(lane.leaf) if leaf and lane.kind[i] not in waits]
            for n, lane in f.lanes.items()
        ]
        self.end, self.lane, self.record, self.mine = (array("q") for _ in range(4))
        last: dict[int, int] = {}  # of each thread: the place here of its latest record
        for end, n, i in merge(*each):
            self.end.append(end)
            self.lane.append(n)
            self.record.append(i)
            self.mine.append(last.get(n, -1))
            last[n] = len(self.end) - 1

    def back(self, end: int, start: int) -> list[tuple[int, int, int, int]]:
        """(thread, record, waited after it, its length in here), from the last one."""
        out, t = [], end
        at = bisect_right(self.end, t) - 1
        while at >= 0 and self.end[at] > start and t > start:
            n, i = self.lane[at], self.record[at]
            began = self.f.lanes[n].start[i]
            out.append((n, i, t - self.end[at], self.end[at] - max(start, began)))
            t = began
            mine = self.mine[at]
            at = mine if mine >= 0 and t - self.end[mine] < IDLE else bisect_right(self.end, t, 0, at) - 1
        return out


def chain_table(f: File, frames: Frames, top: int) -> list[str]:
    chain, jobs, waits = Chain(f), defaultdict(int), 0
    n = len(frames.start)
    for i in range(n):
        for lane, record, waited, length in chain.back(frames.end[i], frames.start[i]):
            jobs[on(f.kinds[f.lanes[lane].kind[record]], f.lanes[lane])] += length
            waits += waited
    out = [f"the chain: {sum(jobs.values()) / n / MS:.2f} ms a frame of jobs, {waits / n / MS:.2f} between them"]
    out += [f"{jobs[k] / n / MS:7.3f}  {k}" for k in sorted(jobs, key=lambda k: -jobs[k])[:top]]
    return out


def timeline(f: File, start: int, end: int) -> list[str]:
    out = []
    for lane in f.lanes.values():
        lo = bisect_left(lane.end, start)
        rows = [i for i in range(lo, len(lane.end)) if lane.start[i] < end and lane.end[i] > start]
        if not rows:
            continue
        out.append(f"{lane.name}:")
        depth: list[int] = []
        for i in sorted(rows, key=lambda i: (lane.start[i], -lane.end[i])):
            while depth and depth[-1] <= lane.start[i]:
                depth.pop()
            out.append(f"{(lane.start[i] - start) / MS:9.3f} {(lane.end[i] - lane.start[i]) / MS:8.3f} {lane.wall[i] / MS:8.3f} "
                       f"{lane.cpu[i] / MS:8.3f}  {'  ' * len(depth)}{on(f.kinds[lane.kind[i]], lane)}")  # fmt: skip
            depth.append(lane.end[i])
    return [f"{'at':>9} {'ms':>8} {'own':>8} {'own cpu':>8}", *out]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", type=Path)
    ap.add_argument("--list", type=Path, help="the list with the names (default: FILE without .out)")
    ap.add_argument("--frames", type=Path, help="the run's NAME.frames.tsv (MKW_FRAMES)")
    ap.add_argument("--from", type=float, default=0, dest="first")
    ap.add_argument("--to", type=float, default=float("inf"), dest="last")
    ap.add_argument("--over", type=float, help="ms: the frames longer than this against the others")
    ap.add_argument("--chain", action="store_true", help="the jobs each frame waited for")
    ap.add_argument("--frame", type=int, help="this frame's threads, each in order")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args()
    f = read(a.file, read_list(a.list or a.file.with_suffix("")), a.first, a.last)
    if not f.lanes:
        sys.exit(f"{a.file}: no records there")
    if unknown := sum(lane.kind.count(0) for lane in f.lanes.values()):
        print(f"{unknown} records have no kind, the run's table was full (its log says when): they are \"others\"")
    frames = frames_of(f, a.frames, a.first, a.last)
    n = len(frames.start)
    if not n:
        sys.exit("no whole frame there")
    if a.frame is not None:
        if a.frame not in frames.number:
            sys.exit(f"frame {a.frame} is not there: {frames.number[0]} to {frames.number[-1]} are")
        i = frames.number.index(a.frame)
        print("\n".join(timeline(f, frames.start[i], frames.end[i])))
        return 0
    rows, threads = by_frame(f, frames)
    length = [frames.end[i] - frames.start[i] for i in range(n)]
    lost = f", {sum(f.lost.values())} records LOST ({', '.join(f.lost)})" if f.lost else ""
    print(f"{n} frames of {statistics.fmean(length) / MS:.2f} ms{lost}")
    print("\n".join(table(rows, n, a.top)))
    print(f"\n{'cpu':>7} {'wall':>7} {'times':>7}  ms a frame of each thread")
    for number, (times, wall, cpu) in sorted(threads.items(), key=lambda x: -x[1][2]):
        print(f"{cpu / n / MS:7.3f} {wall / n / MS:7.3f} {times / n:7.1f}  {f.lanes[number].name}")
    if a.over is not None:
        print("\n" + "\n".join(late(rows, frames, a.over, a.top)))
    if a.chain:
        print("\n" + "\n".join(chain_table(f, frames, a.top)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
