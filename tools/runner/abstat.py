"""A/B verdict with its uncertainty, from the per-frame rows of runs with MKW_AB (MKW_FRAMES, runtime/core/diag/frames.c).

Why: ab.py compared 60-frame windows and printed B - A without its error; a 20 s race gave 4-6 windows per side and
of 85 A/B runs to 25/11/2026 only 18 differed by more than two standard errors, so most conclusions were noise read
as a result. Here each MKW_AB block of world clock is one sample (frames inside a block are not independent: a slow
stretch lasts many frames), its first --settle frames left out (the switch's own transient), and adjacent blocks make
pairs: the order A B | B A | A B ... puts a linear trend of the scene once on each sign, so it cancels in the mean of
the pairs' B - A and only widens their spread. The interval is Student's t at 95 % over the pairs. Several files (a
plain run and its MKW_AB_INVERT twin, or more) pool their pairs.

With ab2 or ab3 each pair compares the four A and four B block means of one complete eight-block cycle. Each switch
then sees the others equally on both sides. Adjacent pairs would compare the same side for ab2. The text output
shows each schedule, --switch picks one for the verdict. Pooled files must use the same schedules.

The frame interval is paced to whole vblanks (33.3, 50, 66.7 ms at 60 Hz), so its block means jump in steps and a
change smaller than a step shows only as how often the pace drops; --metric picks another column, and the text
output prints every column's verdict (aa1, 25/11/2026: the same 22 pairs gave ±3.2 ms on the interval, ±1.2 on replay).

Usage: uv run tools/runner/abstat.py build/run/NAME.frames.tsv [...] [--settle N] [--target MS] [--metric COL] [--switch ab|ab2|ab3] [--json]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

# Student's t, two-sided 95 %, by degrees of freedom; past 30 the normal 1.96 is within 2 %.
T95 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131,
       2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]
MIN_PAIRS = 3   # below this the spread itself is a guess
# frames.tsv columns in microseconds: the frame interval, the replay thread's recording CPU, and the render thread's waits
METRICS = ("interval", "replay", "pipe", "tex", "fence", "pace")
WAITS = ("pipe", "tex", "fence", "pace")   # the columns that are waits: tails()
TAIL_MS = 1.0
SWITCHES = ("ab", "ab2", "ab3")
AB_COLUMNS = (*SWITCHES, "ab_block", "ab_requested")
Rows = list[dict[str, float]]
# A block's value is its 20 % trimmed mean: a stutter of a few 200 ms frames in a 1 s block moved its mean by more than
# the effects measured (gpaa1, A/A in a Grand Prix, 25/11/2026, 1 s blocks: replay ±3.4 ms with the mean, ±0.74 trimmed)
TRIM = 0.2


def trimmed(xs: list[float], cut: float = TRIM) -> float:
    s = sorted(xs)
    k = int(len(s) * cut)
    return statistics.fmean(s[k : len(s) - k] or s)


def t95(df: int) -> float:
    return T95[df - 1] if 1 <= df <= len(T95) else 1.96


@dataclass
class Block:
    index: int        # world clock / period
    side: int         # 0: A, 1: B
    frames: int       # counted, after the settle
    mean_ms: float    # trimmed mean of the metric (TRIM)
    width: int = 2    # physical blocks per pair of means, eight with alternate switches


@dataclass
class Verdict:
    pairs: int
    a_ms: float               # mean frame interval of the A blocks
    b_ms: float
    diff_ms: float            # mean of the pairs' B - A
    half_ms: float | None     # half-width of the 95 % interval; None below MIN_PAIRS
    pct: float                # diff against A, in %
    significant: bool
    pairs_for_target: int | None   # pairs the --target half-width needs at this spread
    text: str


def read_rows(path: Path) -> list[dict[str, float]]:
    """The rows, less a last one cut mid-line (a killed run stops wherever its 60-frame flush was)."""
    rows = []
    with path.open(newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            try:
                rows.append({k: float(v) for k, v in row.items()})
            except (TypeError, ValueError):
                break
    return rows


def period_ms(rows: list[dict[str, float]]) -> float | None:
    """MKW_AB's block length: the world clock at the first change of side (A B B A starts with a whole block)."""
    clocked = [r for r in rows if r["world_ms"] >= 0]
    for prev, cur in zip(clocked, clocked[1:]):
        if cur["ab"] != prev["ab"]:
            return round(cur["world_ms"] / 100) * 100   # the change lands on the first present past the boundary
    return None


def has_ab(path: Path) -> bool:
    """The runtime may have read MKW_AB from mkw.ini. Check the header before reading an ordinary trace."""
    if not path.exists():
        return False
    with path.open(newline="") as f:
        return "ab_block" in next(csv.reader(f, delimiter="\t"), [])


def switches(rows: Rows) -> tuple[str, ...]:
    """Alternate schedules are -1 until first used. A legacy file carries only ab."""
    return ("ab", *(s for s in SWITCHES[1:] if rows and rows[-1].get(s, -1) >= 0))


def requested(env: Mapping[str, str], switch: str | None = None, rows: Rows | None = None) -> tuple[str, ...]:
    """The first requested schedule decides the verdict and stop. Wait until all the requested ones are present."""
    mask = rows[0].get("ab_requested", 0) if rows else 0
    if mask == -1 or env.get("MKW_REPORT_AT_SUBMIT") in (*SWITCHES, "ba"):
        raise ValueError("MKW_REPORT_AT_SUBMIT needs a fixed 0, 1 or 2 for both the submit and its fence")
    values = {v for k, v in env.items() if k.startswith("MKW_") and k != "MKW_AB_SWITCH"}
    if mask not in range(8):
        raise ValueError("invalid A/B request mask")
    values.update(s for i, s in enumerate(SWITCHES) if int(mask) & (1 << i))
    if "ba" in values:
        values.add("ab")
    first = switch or env.get("MKW_AB_SWITCH")
    if first and first not in SWITCHES:
        raise ValueError(f"unknown MKW_AB_SWITCH={first}, choose ab, ab2 or ab3")
    chosen = [first] if first else []
    chosen += [s for s in SWITCHES if s in values and s != first]
    return tuple(chosen) or ("ab",)


def extra_metrics(paths: list[Path]) -> list[str]:
    """Only measurements present in every file. gpu_us and the per-thread counters are optional."""
    std = {"frame", "world_ms", "host_ms", *AB_COLUMNS, *(f"{m}_us" for m in METRICS)}
    common = None
    for path in paths:
        with path.open(newline="") as f:
            head = next(csv.reader(f, delimiter="\t"), [])
        common = head if common is None else [c for c in common if c in head]
    return [c.removesuffix("_us") for c in common or [] if c not in std]


def groups(rows: Rows, settle: int, switch: str) -> dict[int, Rows]:
    """Keep the same settled blocks for every metric. A partial cycle can give an interaction to the wrong switch."""
    active = switches(rows)
    for s in requested({}, rows=rows):
        if s not in active:
            raise ValueError(f"{s} was requested but never recorded")
    if switch not in active:
        raise ValueError(f"{switch} was not recorded in this trace")
    # The first row of block k lands just after k * period. Use the tightest upper bound from the exact indices,
    # including when the chosen period isn't a multiple of 100 ms. Older traces need the original estimate.
    indexed = rows and "ab_block" in rows[0]
    period = (min((r["world_ms"] / r["ab_block"] for r in rows if r["ab_block"] > 0), default=None)
              if indexed else period_ms(rows))
    if not period:
        return {}
    by_index: dict[int, Rows] = {}
    for r in rows:
        if r["world_ms"] >= 0:
            k = int(r["ab_block"]) if indexed else int(r["world_ms"] // period)
            if k >= 0:
                by_index.setdefault(k, []).append(r)
    kept = {k: rs[settle:] for k, rs in by_index.items()
            if len(rs) > settle and rs[-1]["world_ms"] - rs[0]["world_ms"] >= 0.5 * period}
    if len(active) == 1:
        return kept
    # At a live stop the eighth block can be only half written. Wait for its boundary, allowing one frame on
    # either edge because the clock is sampled at presents.
    last = max(by_index, default=-1)
    if last in kept:
        rs = by_index[last]
        step = statistics.median(b["world_ms"] - a["world_ms"] for a, b in zip(rs, rs[1:]))
        if rs[-1]["world_ms"] - rs[0]["world_ms"] + 2 * step < period:
            del kept[last]
    out = {}
    for start in sorted({k // 8 * 8 for k in kept}):
        cycle = range(start, start + 8)
        if any(k not in kept for k in cycle):
            continue
        if any(by_index[start][0][s] < 0 for s in active):  # the first use came partway through this cycle
            continue
        sides = {k: tuple(kept[k][0][s] for s in active) for k in cycle}
        if any(v not in (0, 1) for side in sides.values() for v in side):
            raise ValueError(f"invalid A/B sides in blocks {start}..{start + 7}")
        counts = Counter(sides.values())
        # All combinations in equal numbers. The old ab3 = ab XOR ab2 looked balanced in pairs but failed here.
        if len(counts) != 2 ** len(active) or len(set(counts.values())) != 1:
            raise ValueError(f"confounded A/B schedules in blocks {start}..{start + 7}")
        out.update((k, kept[k]) for k in cycle)
    return out


def means(grouped: dict[int, Rows], metric: str, switch: str) -> list[Block]:
    if not grouped:
        return []
    first = next(iter(grouped.values()))[0]
    col = f"{metric}_us" if f"{metric}_us" in first else metric
    if col not in first or col in AB_COLUMNS:
        raise ValueError(f"metric {metric!r} was not recorded in every trace")
    width = 8 if any(first.get(s, -1) >= 0 for s in SWITCHES[1:]) else 2
    return [Block(k, statistics.mode(int(r[switch]) for r in rs), len(rs), trimmed([r[col] for r in rs]) / 1000, width)
            for k, rs in sorted(grouped.items())]


def blocks(rows: Rows, settle: int, metric: str = "interval", switch: str = "ab") -> list[Block]:
    return means(groups(rows, settle, switch), metric, switch)


def pair_diffs(bs: list[Block]) -> list[float]:
    """B - A for each adjacent pair, or each complete cycle of eight when the switches vary together."""
    pairs: dict[int, tuple[list[float], list[float]]] = {}
    width = bs[0].width if bs else 2
    for b in bs:
        pairs.setdefault(b.index // width, ([], []))[b.side].append(b.mean_ms)
    return [statistics.fmean(b) - statistics.fmean(a) for a, b in pairs.values() if len(a) == len(b) == width // 2]


def verdict(diffs: list[float], bs: list[Block], target: float | None = None) -> Verdict:
    a = [b.mean_ms for b in bs if b.side == 0]
    b = [x.mean_ms for x in bs if x.side == 1]
    a_ms = statistics.fmean(a) if a else math.nan
    b_ms = statistics.fmean(b) if b else math.nan
    n = len(diffs)
    if n == 0:
        return Verdict(0, a_ms, b_ms, math.nan, None, math.nan, False, None,
                       "no A/B pair: MKW_AB off, or the run ended before two blocks")
    d = statistics.fmean(diffs)
    pct = d / a_ms * 100 if a and a_ms else math.nan   # a wait can be 0 on one side
    if n < MIN_PAIRS:
        return Verdict(n, a_ms, b_ms, d, None, pct, False, None,
                       f"B - A {d:+.2f} ms over {n} pair(s): too few to judge (at least {MIN_PAIRS})")
    sd = statistics.stdev(diffs)
    half = t95(n - 1) * sd / math.sqrt(n)
    need = math.ceil((1.96 * sd / target) ** 2) if target and sd > 0 else None
    sig = abs(d) > half
    if sig:
        text = f"B {'slower' if d > 0 else 'faster'}: {d:+.2f} ms per frame ±{half:.2f} (95 %, {n} pairs), {pct:+.1f} %"
    else:
        text = f"no difference past ±{half:.2f} ms per frame (B - A {d:+.2f}, 95 %, {n} pairs)"
    if need and target and half > target:
        text += f"; ±{target:.2f} needs ~{need} pairs"
    return Verdict(n, a_ms, b_ms, d, half, pct, sig, need, text)


def comparisons(paths: list[Path], settle: int, target: float | None, metrics: tuple[str, ...],
                switch: str | None) -> dict[str, tuple[Verdict, list[str]]]:
    """Read each file once for all columns. Pair within a file before pooling, never across two runs."""
    diffs = {m: [] for m in metrics}
    every = {m: [] for m in metrics}
    lines = {m: [] for m in metrics}
    active = wanted = None
    for p in paths:
        rows = read_rows(p)
        # Even --switch selects only the result. Every trace must have exercised the same requested schedules.
        asked = requested({}, rows=rows)
        recorded = switches(rows)
        if active is not None and (active != recorded or wanted != asked):
            raise ValueError("cannot pool traces with different A/B schedules")
        active, wanted = recorded, asked
        selected = switch or asked[0]
        grouped = groups(rows, settle, selected)
        for m in metrics:
            bs = means(grouped, m, selected)
            ds = pair_diffs(bs)
            diffs[m] += ds
            every[m] += bs
            unit = "eight-block cycles" if len(active) > 1 else "pairs"
            lines[m].append(f"{p.name}: {len(bs)} blocks, {len(ds)} {unit}, B - A per pair: "
                            + (" ".join(f"{x:+.1f}" for x in ds) or "none"))
    results = {m: (verdict(diffs[m], every[m], target), lines[m]) for m in metrics}
    if active and len(active) > 1:
        for v, _ in results.values():
            if not v.pairs:
                v.text = "no complete eight-block A/B cycle"
    return results


def analyse(paths: list[Path], settle: int = 5, target: float | None = None,
            metric: str = "interval", switch: str | None = None) -> tuple[Verdict, list[str]]:
    return comparisons(paths, settle, target, (metric,), switch)[metric]


def tails(paths: list[Path], settle: int = 5, switch: str = "ab") -> list[str]:
    """Each wait's share of frames over TAIL_MS and its 99th percentile, by side, over the whole blocks. The verdicts
    trim each block's slowest and fastest frames, which is what a wait of a few frames is made of: pready1 read "+0.3 ms"
    on 13/12/2026 with 6.5 % of B's frames waiting over 1 ms against 1.0 % of A's (seen on 26/12). No verdict: a look."""
    sides: dict[str, tuple[list[float], list[float]]] = {m: ([], []) for m in WAITS}
    for p in paths:
        for rs in groups(read_rows(p), settle, switch).values():
            for r in rs:
                for m in WAITS:
                    if f"{m}_us" in r:
                        sides[m][int(r[switch])].append(r[f"{m}_us"] / 1000)
    out = []
    for m, (a, b) in sides.items():
        if a and b and max(max(a), max(b)) > TAIL_MS:
            over = [100 * sum(x > TAIL_MS for x in s) / len(s) for s in (a, b)]
            p99 = [sorted(s)[int(0.99 * len(s))] for s in (a, b)]
            out.append(f"  {m} over {TAIL_MS:.0f} ms: A {over[0]:.1f} %, B {over[1]:.1f} % of frames; "
                       f"p99 A {p99[0]:.1f}, B {p99[1]:.1f} ms")
    return out


def by_metric(paths: list[Path], settle: int = 5, target: float | None = None,
              switch: str | None = None) -> dict[str, Verdict]:
    """Every column's verdict: a change can move the replay or a wait without moving the paced interval. Only the
    chosen metric decides: with six columns at 95 %, one of them reads "significant" by chance in about a quarter of
    A/A runs (gpaa1: fence "B faster", 25/11/2026)."""
    all_metrics = comparisons(paths, settle, target, (*METRICS, *extra_metrics(paths)), switch)
    return {m: v for m, (v, _) in all_metrics.items()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("frames", nargs="+", type=Path, help="NAME.frames.tsv of runs with MKW_AB")
    ap.add_argument("--settle", type=int, default=5, help="frames left out at the start of each block (5)")
    ap.add_argument("--target", type=float, help="the half-width wanted, ms: prints how many pairs it needs")
    ap.add_argument("--metric", default="interval", help=f"the column judged (interval; {', '.join(METRICS)} or an "
                    "extra column such as MKW_CPU_COUNTERS's rep_kcyc)")
    ap.add_argument("--switch", choices=SWITCHES, help="schedule to compare (default all in text, first requested in JSON)")
    ap.add_argument("--json", action="store_true", help="the verdict as JSON")
    args = ap.parse_args()
    try:
        if args.settle < 0:
            ap.error("--settle cannot be negative")
        if args.json:
            v, _ = analyse(args.frames, args.settle, args.target, args.metric, args.switch)
            json.dump({k: None if isinstance(x, float) and math.isnan(x) else x for k, x in asdict(v).items()},
                      sys.stdout, indent=1)
            print()
            return
        metrics = (*METRICS, *extra_metrics(args.frames))
        if args.metric not in metrics:
            ap.error(f"metric {args.metric!r} was not recorded in every trace")
        active = switches(read_rows(args.frames[0]))
        for switch in (args.switch,) if args.switch else active:
            results = comparisons(args.frames, args.settle, args.target, metrics, switch)
            if len(active) > 1:
                print(f"{switch} (one pair per complete eight-block cycle)")
            v, lines = results[args.metric]
            print("\n".join(lines))
            print(f"{args.metric}: A {v.a_ms:.2f} ms, B {v.b_ms:.2f} ms per frame; {v.text}")
            for m, (o, _) in results.items():
                if m != args.metric:
                    print(f"  {m}: A {o.a_ms:.2f}, B {o.b_ms:.2f}; {o.text}")
            print("\n".join(tails(args.frames, args.settle, switch)))
    except ValueError as err:
        ap.error(str(err))


if __name__ == "__main__":
    main()
