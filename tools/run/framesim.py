"""Frame simulator: replays one run's pipeline events (MKW_SIMTRACE) under other costs or dependencies, in seconds.

Why: from 25 to 28/11/2026 the split-screen work took 157 game runs; 7 were ceilings (one stage made free) and a dozen
asked «what if the game ran ahead». Coz's virtual speedups (Curtsinger and Berger, SOSP 2015) and trace-driven
simulation answer those from one recording: keep each stage's own work as measured, change one cost or one
dependency, and recompute when everything happens.

Model (runtime/core/diag/simtrace.c's events of one run with MKW_GPU_SIM):
  game threads  each a chain in time order of its own work, submits, presents and waits; the work between two events
                keeps its measured length, a wait ends when what it waits for is done: kind 0 the GPU reaching a fence,
                2 the replay issuing it, 3 the replay handling the previous present (the frame bound), 4 the replay
                emptying its queue; a wait on a guest object ends when the wake that ended it comes (that wake is an
                event of the waker's chain), unless the waker was polling (its own last wait timed out): then, like
                one that timed out, it lasts as measured. A wait for a virtual core ends when the thread that had it
                gives it up, an event of that thread's chain.
Each variant prints both deltas: the mean is the frame rate; the median alone can move while one long frame takes
it all back.
  replay        one thread taking submits and presents in queue order: each starts at max(queued, previous end) plus
                its measured lag and lasts its measured time (a submit's scaled by --replay-scale, 0 past --free-over
                draws).
  GPU           one job at a time in fence order, as vk_gpu_sim.c: starts at max(first part sent, previous end), costs
                draws x ms per 1000 (--gpu-ms, else the run's) and never ends before the replay issued it. The first
                part goes out at the replay's start plus its measured lag; --overlap sends it at the replay's start.
The pass with nothing changed must give the run's own present intervals back: its error is printed, and a variant whose
change is smaller than that error says nothing.

Limits: waits for host locks count as work, and so do those for a virtual core in a trace from before 27/12/2026 (no
cwb/cwe/cgk events); who gets a core, and after whom, is as measured, so a change that makes two threads want one core
at another time is not modelled. The CPU the replay and the game share is modelled only with --share-game and
--share-replay (simulate_shared: work and replay stretched by their overlap beyond the run's); without them a variant
that overlaps them is a ceiling (-8.8 ms where a run gave -4.18, sim2-ahead35dry). A change that makes the game take
another path (another wait, another submit) is not modelled: the chains are the measured ones.

Usage: uv run tools/run/framesim.py TRACE [--batch FILE] [--replay-scale K] [--free-over N] [--gpu-ms MS] [--overlap] [--lag-cut MS]
                                         [--fence-frac F [--fence-recorded]] [--submit-ms MS]
                                         [--share-game K] [--share-replay K] [--no-wait 0,2,3,4] [--skip N]
"""

from __future__ import annotations

import argparse
import bisect
import statistics
from collections import defaultdict
from dataclasses import dataclass, field


@dataclass
class Sub:
    fence: int
    t_sub: int = 0
    rb: int = 0
    re: int = 0
    gs: int = 0
    ge: int = 0
    draws: int = 0


@dataclass
class Trace:
    subs: dict[int, Sub] = field(default_factory=dict)
    chains: dict[int, list[tuple[int, str, int, int]]] = field(default_factory=lambda: defaultdict(list))
    rp: dict[int, int] = field(default_factory=dict)   # present number -> when the replay handled it
    ms_per_k: float = 0.0


def read(path: str) -> Trace:
    tr = Trace()
    costs = []
    with open(path) as f:
        next(f)
        for line in f:
            p = line.split("\t")
            if len(p) < 6:
                continue   # a run cut mid-line
            ns, ev, tid, a, b, c = int(p[0]), p[1], int(p[2]), int(p[3]), int(p[4]), int(p[5])
            if ev in ("sub", "rb", "re", "gpu", "gpd"):
                s = tr.subs.setdefault(a, Sub(a))
                if ev == "sub":
                    s.t_sub = ns
                    tr.chains[tid].append((ns, ev, a, b))
                elif ev == "rb":
                    s.rb = ns
                elif ev == "re":
                    s.re = ns
                elif ev == "gpu":
                    s.gs, s.ge = b, c
                else:
                    s.draws = b
                    if b:
                        costs.append(c / b)
            elif ev == "rp":
                tr.rp[a] = ns
            elif ev in ("wb", "we", "pr", "gwb", "gwk", "cwb", "cwe", "cgk"):
                tr.chains[tid].append((ns, ev, a, b))
            elif ev == "gwe":
                tr.chains[tid].append((ns, ev, a, 0 if c else b))   # b: the waker, 0 when it timed out
    tr.ms_per_k = statistics.median(costs) / 1e3 if costs else 0.0
    for tid, ch in tr.chains.items():   # a trace cut out of a longer one starts in the middle of waits: their ends go
        first = next((i for i, e in enumerate(ch) if e[1] not in ("we", "gwe", "cwe")), len(ch))
        tr.chains[tid] = ch[first:]
    return tr


@dataclass(frozen=True)
class Opts:
    replay_scale: float = 1.0
    free_over: int | None = None
    gpu_ms: float | None = None
    overlap: bool = False
    no_wait: frozenset[int] = frozenset()
    lag_cut_ms: float = 0.0
    fence_frac: float = 1.0   # a wait on a big submit's GPU end is done this far into it (its writer's part)
    fence_recorded: bool = False   # ... and not before the replay recorded all of it (safe: the game rewrites in place)
    submit_ms: float = 0.0      # extra work of the game's thread in each submit (a copy of the memory it changed)
    share_game: float = 0.0     # CPU sharing: game work slows this much per unit of replay over it beyond the measured
    share_replay: float = 0.0   # ... and the replay per game thread busy over it beyond the measured


@dataclass
class Item:
    kind: str        # "s" submit, "p" present
    key: int         # fence or present number
    queued: int      # measured
    start: int       # measured
    end: int         # measured


def replay_items(tr: Trace) -> list[Item]:
    pr = {a: ns for ch in tr.chains.values() for ns, ev, a, _ in ch if ev == "pr"}
    items = [Item("s", s.fence, s.t_sub, s.rb, s.re) for s in tr.subs.values() if s.t_sub and s.rb and s.re]
    items += [Item("p", k, pr[k], 0, t) for k, t in tr.rp.items() if k in pr]
    items.sort(key=lambda it: (it.queued, it.kind == "p"))   # queue order (submits and presents share one queue)
    prev = 0
    for it in items:   # a present's start is not traced: it starts when it is queued and the replay is free
        if it.kind == "p":
            it.start = min(max(it.queued, prev), it.end)
        prev = it.end
    return items


@dataclass
class Share:
    """CPU sharing between the game's threads and the replay (simulate_shared): stretch factors in, intervals out."""
    game: dict[tuple[int, int], float] = field(default_factory=dict)   # work ending at chain event -> its stretch
    replay: dict[int, float] = field(default_factory=dict)             # replay item index -> its stretch
    work: list[tuple[tuple[int, int], int, int, int]] = field(default_factory=list)   # (event, measured len, start, end)
    items: list[tuple[int, int]] = field(default_factory=list)          # replay items' (start, end), in order


def simulate(tr: Trace, o: Opts, times: dict[tuple[int, int], int] | None = None,
             sh: Share | None = None) -> dict[int, int]:
    """Present times (frame -> ns) under o; times, when given, gets each chain event's new time by (thread, index);
    sh, when given, stretches work and replay by its factors and gets their new intervals."""
    items = replay_items(tr)
    ns_per_draw = (o.gpu_ms if o.gpu_ms is not None else tr.ms_per_k) * 1e3
    subs = tr.subs
    # measured lags: replay start after max(queued, previous end); GPU first part after the replay's start
    lag, part = [], {}
    prev_end = prev_ge = 0
    for it in items:
        lag.append(max(0, it.start - max(it.queued, prev_end)))
        prev_end = it.end
    for f in sorted(subs):
        s = subs[f]
        if s.rb and s.re:
            part[f] = (s.gs - s.rb) if s.gs and s.gs > prev_ge + 1000 else (s.re - s.rb)
            prev_ge = s.ge or prev_ge
    queued_new: dict[tuple[str, int], int] = {}
    done_new: dict[tuple[str, int], int] = {}   # ("s", f) -> replay end, ("p", k) -> handled
    issued_new: dict[int, int] = {}
    gpu_new: dict[int, int] = {}
    gpu_start: dict[int, int] = {}
    state = {"next": 0, "r_prev": 0}
    gpu_pending: list[int] = []

    def gpu_run() -> None:   # the GPU in fence order, as far as fences are issued in order
        g_prev = state.get("g_prev", 0)
        for f in sorted(gpu_pending):
            s = subs[f]
            p = max(0, part.get(f, 0) - int(o.lag_cut_ms * 1e6))
            first = state["rb_" + str(f)] if o.overlap else min(state["rb_" + str(f)] + p, issued_new[f])
            gs = max(first, g_prev)
            g_prev = gpu_new[f] = int(max(gs + s.draws * ns_per_draw, issued_new[f]))
            gpu_start[f] = int(gs)
        gpu_pending.clear()
        state["g_prev"] = g_prev

    def replay_until(pred) -> None:
        while state["next"] < len(items) and not pred():
            i = state["next"]
            it = items[i]
            q = queued_new.get((it.kind, it.key))
            if q is None:
                break   # not queued yet in the new schedule
            start = max(q, state["r_prev"]) + lag[i]
            length = (it.end - it.start) * (sh.replay.get(i, 1.0) if sh else 1.0)
            if it.kind == "s":
                s = subs[it.key]
                length = 0 if o.free_over is not None and s.draws > o.free_over else length * o.replay_scale
                state["rb_" + str(it.key)] = int(start)
                issued_new[it.key] = int(start + length)
                gpu_pending.append(it.key)
                gpu_run()
            end = int(start + length)
            if sh is not None:
                sh.items.append((int(start), end))
            done_new[(it.kind, it.key)] = end
            state["r_prev"] = end
            state["next"] = i + 1

    queued_sorted = [it.queued for it in items]   # items are in queue order
    events = sorted((ev[0], tid, i) for tid, ch in tr.chains.items() for i, ev in enumerate(ch))
    last_meas: dict[int, int] = {}
    last_new: dict[int, int] = {}
    pres: dict[int, int] = {}
    wait_meas: dict[int, int] = {}
    wakes: dict[int, list[tuple[int, int, bool]]] = defaultdict(list)   # guest thread -> (measured, new, polled)
    # a thread whose last wait timed out is polling (a 5 ms timer loop in st3): what it wakes it found at its next
    # tick, so its wake is no fixed point in time. Anchored there, the game 846 ms ahead under --lag-cut 1 stopped
    # 837 ms in one frame and the mean never moved (st3, 28/11/2026)
    timed_out: dict[int, bool] = {}
    grants: dict[int, tuple[int, int]] = {}   # guest thread -> its last core's handing over (measured, new)
    for t, tid, i in events:
        _, ev, a, b = tr.chains[tid][i]
        if ev == "gwe":
            timed_out[tid] = not b
            start_new = last_new[tid]
            w = wakes.get(a)
            if b and w:
                k = bisect.bisect_right(w, (t, float("inf"))) - 1
                if k >= 0 and not w[k][2]:
                    # the wake latency as measured (the waker's signal to the waiter running again)
                    new = max(start_new, w[k][1] + max(0, t - w[k][0]))
                else:
                    new = start_new + (t - wait_meas.get(tid, t))
            else:
                new = start_new + (t - wait_meas.get(tid, t))
        elif ev == "cwe":
            start_new = last_new[tid]
            g = grants.pop(a, None)
            # never longer than measured: a core given up by a thread on the measured clock (a timer's) is no reason to
            # wait for it when the game is ahead. Without this bound no variant moved the mean (st6: 0.00 ms for a GPU of
            # 1.35 ms instead of 3.5, where the model without core waits said -1.87; 01/01/2027)
            new = start_new + (t - wait_meas.get(tid, t))
            if g:
                new = max(start_new, min(new, g[1] + max(0, t - g[0])))
        elif ev == "we":
            start_new = last_new[tid]
            if b in o.no_wait:
                new = start_new
            elif b == 0 and a in subs and subs[a].rb:
                replay_until(lambda a=a: a in gpu_new)
                late = max(0, t - subs[a].ge) if subs[a].ge else 0   # the fence seen done after the GPU's end
                done = gpu_new.get(a, start_new)
                # the game waits on an empty submit right after the frame's big one (2 137 of 2 309 waits in st3)
                big = next((f for f in range(a, a - 4, -1) if f in subs and subs[f].draws >= 1000), None)
                if o.fence_frac < 1.0 and big in gpu_start:
                    # only the part that writes what the game reads: GPU and replay that far into the big submit
                    rb = state["rb_" + str(big)]
                    rec = 1.0 if o.fence_recorded else o.fence_frac
                    done = int(max(gpu_start[big] + o.fence_frac * (gpu_new[big] - gpu_start[big]),
                                   rb + rec * (issued_new[big] - rb), issued_new[a] if o.fence_recorded else 0))
                new = max(start_new, done + late)
            elif b == 2 and a in subs:
                replay_until(lambda a=a: a in issued_new)
                new = max(start_new, issued_new.get(a, start_new) + max(0, t - subs[a].re))
            elif b == 3:
                replay_until(lambda a=a: ("p", a) in done_new)
                new = max(start_new, done_new.get(("p", a), start_new) + max(0, t - tr.rp.get(a, t)))
            elif b == 4:
                n_before = bisect.bisect_left(queued_sorted, wait_meas.get(tid, t))
                replay_until(lambda n=n_before: state["next"] >= n)
                new = max(start_new, state["r_prev"])
            else:   # a fence this trace does not place (a present's): as long as it was measured
                new = start_new + (t - wait_meas.get(tid, t))
        else:
            prev_m = last_meas.get(tid)
            if prev_m is None:
                new = t
            elif sh is None:
                new = last_new[tid] + (t - prev_m)
            else:   # work: the stretch of its CPU shared with the replay
                new = last_new[tid] + int((t - prev_m) * sh.game.get((tid, i), 1.0))
                sh.work.append(((tid, i), t - prev_m, last_new[tid], new))
            if ev == "sub":
                new += int(o.submit_ms * 1e6)
                queued_new[("s", a)] = new
            elif ev == "pr":
                pres[a] = new
                queued_new[("p", a)] = new
            elif ev in ("wb", "gwb", "cwb"):
                wait_meas[tid] = t
            elif ev == "cgk":
                grants[a] = (t, new)
            elif ev == "gwk":
                wakes[a].append((t, new, timed_out.get(tid, False)))
        last_meas[tid], last_new[tid] = t, new
        if times is not None:
            times[(tid, i)] = new
    if sh is not None:   # the replay is simulated as far as something waited on it: the rest, for its overlaps
        replay_until(lambda: False)
    return pres


def busy(intervals: list[tuple[int, int]]) -> tuple[list[int], list[float], list[int]]:
    """How many intervals are open over time: breakpoints, the integral up to each, the count after each."""
    ev = sorted([(s, 1) for s, e in intervals if e > s] + [(e, -1) for s, e in intervals if e > s])
    xs, acc, cnt = [], [], []
    c, total, last = 0, 0.0, None
    for x, d in ev:
        if last is not None:
            total += c * (x - last)
        c += d
        xs.append(x), acc.append(total), cnt.append(c)
        last = x
    return xs, acc, cnt


def integral(b: tuple[list[int], list[float], list[int]], t: int) -> float:
    xs, acc, cnt = b
    k = bisect.bisect_right(xs, t) - 1
    return 0.0 if k < 0 else acc[k] + cnt[k] * (t - xs[k])


def simulate_shared(tr: Trace, o: Opts, iters: int = 4) -> dict[int, int]:
    """simulate with the CPU the game's threads and the replay share: work that overlaps the replay more than it did in
    the run takes longer (share_game per unit of extra overlap), and so does a replay item with more game threads busy
    over it (share_replay per extra thread), to a fixed point. The run itself has the measured overlaps, so it is
    unchanged. Why: with the game released early the model doubled the gain (-8.8 ms against -4.18 measured,
    sim2-ahead35dry; the game's code took +5.5 ms a frame with the replay recording, sim2-ahead-crit2)."""
    if not (o.share_game or o.share_replay):
        return simulate(tr, o)
    items = replay_items(tr)
    sh = Share()
    pres = simulate(tr, o, None, sh)
    r_m = busy([(it.start, it.end) for it in items])
    meas_work = [(tr.chains[ev[0]][ev[1]][0] - n, tr.chains[ev[0]][ev[1]][0]) for ev, n, _, _ in sh.work]
    g_m = busy(meas_work)
    f_m = {ev: (integral(r_m, e) - integral(r_m, s)) / max(1, e - s) for (ev, _, _, _), (s, e) in zip(sh.work, meas_work)}
    t_m = [(integral(g_m, it.end) - integral(g_m, it.start)) / max(1, it.end - it.start) for it in items]
    gf: dict[tuple[int, int], float] = {}
    rf: dict[int, float] = {}
    for _ in range(iters):
        r_n = busy(sh.items)
        g_n = busy([(s, e) for _, _, s, e in sh.work])
        for ev, _, s, e in sh.work:
            f = (integral(r_n, e) - integral(r_n, s)) / max(1, e - s)
            gf[ev] = 0.5 * (gf.get(ev, 1.0) + max(0.5, 1 + o.share_game * (f - f_m[ev])))
        for i, (s, e) in enumerate(sh.items):
            g = (integral(g_n, e) - integral(g_n, s)) / max(1, e - s)
            rf[i] = 0.5 * (rf.get(i, 1.0) + max(0.5, 1 + o.share_replay * (g - t_m[i])))
        sh = Share(game=gf, replay=rf)
        pres = simulate(tr, o, None, sh)
    return pres


def measured_presents(tr: Trace) -> dict[int, int]:
    return {a: ns for ch in tr.chains.values() for ns, ev, a, _ in ch if ev == "pr"}


def intervals(pres: dict[int, int], skip: int) -> list[float]:
    fr = sorted(pres)[skip:]
    return [(pres[b] - pres[a]) / 1e6 for a, b in zip(fr, fr[1:]) if b == a + 1]


def summary(xs: list[float]) -> str:
    if not xs:
        return "no frames"
    return f"median {statistics.median(xs):.2f} ms, mean {statistics.fmean(xs):.2f} ({len(xs)} frames)"


def variant_args(ap: argparse.ArgumentParser) -> None:
    ap.add_argument("--replay-scale", type=float, default=1.0)
    ap.add_argument("--free-over", type=int, help="the replay of submits with more draws than this costs nothing")
    ap.add_argument("--gpu-ms", type=float, help="simulated GPU ms per 1000 draws (default: the run's)")
    ap.add_argument("--overlap", action="store_true", help="the GPU may start when the replay starts a submit")
    ap.add_argument("--no-wait", default="", help="wait kinds that no longer wait (0, 2, 3, 4)")
    ap.add_argument("--lag-cut", type=float, default=0.0,
                    help="ms less from a submit's replay start to its first part reaching the GPU (not below 0)")
    ap.add_argument("--fence-frac", type=float, default=1.0,
                    help="a GPU wait on a submit of 1000+ draws ends this fraction into its GPU time and replay")
    ap.add_argument("--fence-recorded", action="store_true",
                    help="with --fence-frac, the wait also lasts until the replay recorded the waited submit")
    ap.add_argument("--submit-ms", type=float, default=0.0,
                    help="extra work of the game's thread in each submit (copying the memory it changed)")
    ap.add_argument("--share-game", type=float, default=0.0,
                    help="CPU sharing: game work stretch per unit of replay over it beyond the run's (simulate_shared)")
    ap.add_argument("--share-replay", type=float, default=0.0,
                    help="CPU sharing: replay stretch per game thread busy over it beyond the run's")


def opts(a: argparse.Namespace) -> Opts:
    nw = frozenset(int(x) for x in a.no_wait.split(",") if x)
    return Opts(a.replay_scale, a.free_over, a.gpu_ms, a.overlap, nw, a.lag_cut, a.fence_frac, a.fence_recorded,
                a.submit_ms, a.share_game, a.share_replay)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("trace")
    variant_args(ap)
    ap.add_argument("--skip", type=int, default=30, help="presents left out at the start")
    ap.add_argument("--batch", help="a file with one variant's options per line, all on one read of the trace")
    a = ap.parse_args(argv)
    tr = read(a.trace)
    meas = intervals(measured_presents(tr), a.skip)
    base = intervals(simulate(tr, Opts()), a.skip)
    o = opts(a)
    print(f"measured  {summary(meas)}")
    if not (base and meas):
        print("model: no frames")
        return 1
    print(f"model     {summary(base)}  (its error on its own run: "
          f"{statistics.median(base) - statistics.median(meas):+.2f} ms median)")
    todo = [("", o)] if o != Opts() else []
    if a.batch:
        vp = argparse.ArgumentParser()
        variant_args(vp)
        for line in open(a.batch).read().splitlines():
            if line.strip() and not line.startswith("#"):
                todo.append((line.strip(), opts(vp.parse_args(line.split()))))
    for label, v in todo:
        var = intervals(simulate_shared(tr, v), a.skip)
        if var:
            # the mean is the frame rate (frames in a row: last minus first over their count); the median alone moved
            # by -0.91 ms with --lag-cut 1 on st3 while the mean stayed put, and a game A/B saw no change (usp-ab1b)
            print(f"variant   {summary(var)}  (variant - model: median "
                  f"{statistics.median(var) - statistics.median(base):+.2f}, mean "
                  f"{statistics.fmean(var) - statistics.fmean(base):+.2f} ms)" + (f"  [{label}]" if label else ""))
    print(f"GPU {tr.ms_per_k:.2f} ms per 1000 draws in the run; {len(tr.subs)} submits, {len(tr.rp)} presents")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
