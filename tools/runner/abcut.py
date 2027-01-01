"""The A/B's automatic stop: reads NAME.frames.tsv every few seconds and asks the game to exit once the A/B is decided.

Why: a Windows A/B ran its whole MKW_SEQ_EXIT (wms1, 05/12/2026: 300 s for a result that read -23.5 ±10 at 58 pairs and
was settled long before the end), because only run.py on Linux had the stop (launch.ab_stop). This module holds the
decision for both and a loop that runs beside a game on any host: on Windows it writes `exit` to the game's MKW_CTL
pipe (\\\\.\\pipe\\NAME), elsewhere to its FIFO.

The decision, as run.py's: with `expect=LO..HI` in MKW_RUN_WHY, once the always-valid 95 % interval of B - A lies
inside or wholly outside the range (expect.decided); with MKW_AB_TARGET, once the t interval's half-width is at most
that. Never before MKW_AB_MIN_PAIRS pairs (10). MKW_AB_METRIC picks the column (interval) and MKW_AB_SWITCH
the schedule. With alternate schedules one pair needs a complete cycle of eight blocks.

Usage: uv run tools/runner/abcut.py FRAMES --ctl mkw-ctl [--why "... expect=-10..-3"] [--target 1] [--metric replay]
       uv run tools/runner/abcut.py FRAMES --once ...   one look: prints the reason and exits 0 if decided, else 1
Each option falls back to its MKW_* variable of the environment (MKW_CTL, MKW_RUN_WHY, MKW_AB_TARGET, MKW_AB_METRIC,
MKW_AB_MIN_PAIRS). The loop ends by itself when the frames file stops growing for --idle seconds (the game ended).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import abstat  # noqa: E402
import expect  # noqa: E402

# The stop's least pairs: the 95 % interval stands on the pairs' spread, and from three pairs that spread is a guess
# (gpab1, 25/11/2026: stopped at 3 pairs ±0.53 ms, 6 s into a race whose first 17 s were its intro)
MIN_PAIRS = 10


def stop_reason(
    frames: Path, settle: int, target: float | None, metric: str, least: int, e: expect.Expect | None,
    requested: tuple[str, ...] = (), *, env: Mapping[str, str] | None = None,
) -> str | None:
    """Why the A/B can stop now, or None while it is undecided (or there is nothing to judge)."""
    if not frames.exists() or (not e and not target):
        return None
    rows = abstat.read_rows(frames)
    try:
        requested = requested or abstat.requested(env or {}, rows=rows)
        if not set(requested).issubset(abstat.switches(rows)):
            return None
        blocks = abstat.blocks(rows, settle, metric, requested[0])
    except ValueError:  # an unavailable column or confounded schedules cannot decide the run
        return None
    diffs = abstat.pair_diffs(blocks)
    if requested[0] != "ab":
        metric = f"{requested[0]} {metric}"
    if e and len(diffs) >= least and (d := expect.decided(e, diffs)):
        return (
            f"expect={e.text()} decided on {metric}: {d[0]} at {len(diffs)} pairs"
            f" (B - A {d[1]:+.2f} ±{d[2]:.2f}, always-valid 95 %)"
        )
    if target:
        v = abstat.verdict(diffs, blocks, target)
        if v.half_ms is not None and v.half_ms <= target and v.pairs >= least:
            return f"MKW_AB_TARGET {target} ms on {metric} reached at {v.pairs} pairs (±{v.half_ms:.2f})"
    return None


def send_exit(ctl: str) -> None:
    """`exit` to the game's control channel: a named pipe on Windows (the runtime takes the name after the last
    slash, ctl.c), a FIFO elsewhere."""
    if os.name == "nt":
        path = r"\\.\pipe" + "\\" + ctl.replace("/", "\\").rsplit("\\", 1)[-1]
        with open(path, "w") as f:
            f.write("exit\n")
    else:
        fd = os.open(ctl, os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fd, b"exit\n")
        finally:
            os.close(fd)


def main() -> int:
    env = os.environ.get
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("frames", type=Path, help="the run's NAME.frames.tsv (MKW_FRAMES)")
    ap.add_argument("--ctl", default=env("MKW_CTL"), help="the game's MKW_CTL (pipe name or FIFO path)")
    ap.add_argument("--why", default=env("MKW_RUN_WHY"), help="the run's reason, with expect=LO..HI")
    ap.add_argument(
        "--target", type=float, default=float(env("MKW_AB_TARGET") or 0) or None, help="half-width that stops it, ms"
    )
    ap.add_argument("--metric", default=env("MKW_AB_METRIC") or "interval")
    ap.add_argument("--switch", choices=abstat.SWITCHES, help="schedule to judge (MKW_AB_SWITCH)")
    ap.add_argument("--min-pairs", type=int, default=int(env("MKW_AB_MIN_PAIRS") or MIN_PAIRS))
    ap.add_argument("--settle", type=int, default=5, help="frames left out at the start of each block (5)")
    ap.add_argument("--every", type=float, default=5.0, help="seconds between looks (5)")
    ap.add_argument("--idle", type=float, default=90.0, help="give up after the file stops growing this long (90 s)")
    ap.add_argument("--once", action="store_true", help="one look; exit 0 if decided")
    a = ap.parse_args()
    settings = dict(os.environ)
    if a.switch:
        settings["MKW_AB_SWITCH"] = a.switch
    try:
        abstat.requested(settings)
    except ValueError as err:
        ap.error(str(err))
    e = expect.parse(a.why)
    if not e and not a.target:
        print("abcut: nothing to decide on: no expect=LO..HI in the reason and no MKW_AB_TARGET", file=sys.stderr)
        return 2
    if a.once:
        r = stop_reason(a.frames, a.settle, a.target, a.metric, a.min_pairs, e, env=settings)
        print(r or "abcut: undecided")
        return 0 if r else 1
    if not a.ctl:
        print("abcut: no --ctl (MKW_CTL): the game cannot be told to exit", file=sys.stderr)
        return 2
    size, last = -1, time.monotonic()
    while True:
        time.sleep(a.every)
        now_size = a.frames.stat().st_size if a.frames.exists() else -1
        if now_size != size:
            size, last = now_size, time.monotonic()
        elif time.monotonic() - last > a.idle:
            print(f"abcut: {a.frames.name} has not grown for {a.idle:.0f} s: the game ended undecided")
            return 1
        r = stop_reason(a.frames, a.settle, a.target, a.metric, a.min_pairs, e, env=settings)
        if r:
            print(f"abcut: {r}; exit sent")
            try:
                send_exit(a.ctl)
            except OSError as err:
                print(f"abcut: exit not sent ({err}): the game is gone?", file=sys.stderr)
            return 0


if __name__ == "__main__":
    sys.exit(main())
