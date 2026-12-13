"""MKW_FPS=auto's controller (runtime/core/boot/fps_auto.c), built whole with its struct from host.h and fed model
frame series (measured time, real period, game time per frame):

- steady frames settle on the interval they fit and stay there: 36 ms frames at 20 fps without cycling 2, 3, 4.
- a stall of frames slower than any interval (300 ms) after frames that fitted keeps the interval (#461).
- frames measured 14 % late that the pacer catches up lose no game time and move nothing up (#922); on the
  median alone (median_up, the rule before) they did.
- #655: a CPU that clocks down at 15 fps measures slower frames there than at 20; after a heavy stretch the timed
  trial of the faster interval brings it back from 15 to 20 fps.
- #1247: an up from lost_held alone (hitches where the 8-frame median still fits) skips the 5 s hold so the 2 s
  median brings it back down once frames fit again; 4 x 60 ms stays at 20 fps (not 15), and steady 45 / 38 ms
  frames still move up at the same frame counts.
- the cap (out of a race: 30 fps) and the 120 Hz step counts.

Usage: uv run pytest tests/runtime/core/boot/test_fps_auto.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/fps_auto.c"
HOST_H = ROOT / "runtime/core/base/host.h"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fps_auto_h.inc"
#include "fps_auto.inc"

static FpsAuto a;
static double tick_ms(void) { return 1000.0 / (a.hz > 0 ? a.hz : 60); }

// n frames measured ms each (real: the longer of it and the interval, game: the interval), the interval after
static int run(int n, double ms) {
    for (int i = 0; i < n; i++) {
        double game = a.iv * tick_ms(), real = ms > game ? ms : game;
        fps_auto_step(&a, ms, real, game);
    }
    return a.iv;
}

// #655's model: what the frame measures depends on the interval it runs at (the CPU's clock follows its load)
static int run_clocked(int n, const double by_iv[5]) {
    for (int i = 0; i < n; i++) {
        double ms = by_iv[a.iv], game = a.iv * tick_ms(), real = ms > game ? ms : game;
        fps_auto_step(&a, ms, real, game);
    }
    return a.iv;
}

int main(int argc, char **argv) {
    fps_auto_reset(&a);
    const char *s = argv[1];
    if (!strcmp(s, "steady")) {   // 36 ms frames for 30 s: 3, and how often it changed after settling
        run(60, 36);
        int changes = 0, last = a.iv;
        for (int i = 0; i < 600; i++) {
            run(1, 36);
            changes += a.iv != last, last = a.iv;
        }
        int settled = a.iv, fast = run(600, 12);   // each run in its own statement: argument order is unspecified
        printf("%d %d %d\n", settled, changes, fast);
    }
    if (!strcmp(s, "stall")) {    // 20 fps for 10 s, 2 s of 300 ms frames, then 20 fps again
        int before = run(200, 40);
        int during = run(7, 300);
        printf("%d %d %d\n", before, during, run(100, 40));
    }
    if (!strcmp(s, "late")) {     // 19 ms measured at 60 fps, the pacer catching up: real 16.7, no game time lost
        a.median_up = argc > 2;
        for (int i = 0; i < 600; i++) fps_auto_step(&a, 19, 1000.0 / 60, 1000.0 / 60);
        printf("%d\n", a.iv);
    }
    if (!strcmp(s, "clocked")) {  // #655: 20 fps held, a heavy stretch to 15, then the CPU's clock follows the interval
        int held = run(400, 45);
        int heavy = run(120, 80);
        const double by_iv[5] = {0, 30, 40, 45, 60};   // at 15 fps it measures 60 ms: never fits 20 by itself
        printf("%d %d %d\n", held, heavy, run_clocked(60 * 40, by_iv));
    }
    if (!strcmp(s, "hitch")) {    // #1247: loss-only up skips the 5 s hold (returns in 40 frames = 2 s, not 100 = 5 s)
        const double s1[] = {57.08, 70.64, 58.43, 33.05};
        const double s2[] = {57.08, 70.64, 58.43, 36.0};
        const double s3[] = {70.6, 71.0};
        const double s4[] = {60.0, 60.0, 60.0, 60.0};
        const struct { const double *p; int n; } cases[] = {{s1, 4}, {s2, 4}, {s3, 2}, {s4, 4}};
        for (int c = 0; c < 4; c++) {
            fps_auto_reset(&a);
            run(120, 22);
            int peak = a.iv, at3 = 0;
            for (int i = 0; i < cases[c].n; i++) {
                int iv = run(1, cases[c].p[i]);
                if (iv > peak) peak = iv;
                if (iv >= 3) at3++;
            }
            for (int i = 0; i < 120; i++) {
                int iv = run(1, 22);
                if (iv > peak) peak = iv;
                if (iv >= 3) at3++;
            }
            printf("%d %d\n", peak, at3);
        }
        const double steady_ms[] = {45.0, 38.0};
        for (int c = 0; c < 2; c++) {
            fps_auto_reset(&a);
            run(120, 22);
            int moved = -1;
            for (int i = 1; i <= 30; i++) {
                if (run(1, steady_ms[c]) > 2) { moved = i; break; }
            }
            printf("%d\n", moved);
        }
    }
    if (!strcmp(s, "pair")) {
        a.hz = atoi(argv[2]);
        double ms = a.hz == 60 ? 22 : 20;
        run(120, ms);
        int start = a.iv;
        printf("%d", start);
        for (int i = 0; i < 3; i++) {
            run(1, 70.6);
            run(1, 71);
            // A burst immediately after recovery is acted on at the first eight-frame decision.
            for (int j = 0; j < 6 && a.iv == start; j++) run(1, ms);
            int slow = a.iv, frames = 0;
            while (a.iv == slow && frames < 1500) {
                run(1, ms);
                frames++;
            }
            printf(" %d %d %d", slow, frames, a.iv);
            run(atoi(argv[3]), ms);
        }
        puts("");
    }
    if (!strcmp(s, "scattered")) {
        run(120, 22);
        run(2, 71);
        run(70, 22);
        run(1, 71);
        run(8, 22);
        run(1, 71);
        printf("%d %u\n", a.iv, a.hold);
    }
    if (!strcmp(s, "overload")) {
        run(120, 22);
        run(2, 71);
        run(70, 22);   // recovered from a hitch and held 30 fps for 1 s
        run(4, 45);    // median now too slow: keep the doubled hold
        printf("%d %u\n", a.iv, a.hold);
    }
    if (!strcmp(s, "cap")) {      // out of a race the slowest is 30 fps
        fps_auto_cap(&a, 2);
        printf("%d\n", run(300, 60));
    }
    if (!strcmp(s, "hz120")) {    // 120 Hz ticks: 36 ms frames are 5 ticks (24 fps), 15 fps at most is 8
        a.hz = 120;
        int at36 = run(300, 36), at100 = run(300, 100);   // gcc evaluates printf's arguments right to left
        printf("%d %d\n", at36, at100);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    head = srccut.between(HOST_H, "#define FPS_AUTO_MAX 4", "int probe_discord(void);")
    body = SOURCE.read_text(encoding="utf-8").split('#include "host.h"', 1)[1]
    cuts = {"fps_auto_h.inc": head, "fps_auto.inc": body}
    return srccut.build(tmp_path_factory.mktemp("fps_auto"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[int]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


def test_steady_frames_settle_without_cycling(exe: Path) -> None:
    iv, changes, fast = out(exe, "steady")
    assert iv == 3 and changes == 0
    assert fast == 1  # 12 ms frames back to 60 fps


def test_a_stall_keeps_the_interval(exe: Path) -> None:
    assert out(exe, "stall") == [3, 3, 3]  # #461


def test_late_frames_the_pacer_catches_up_move_nothing(exe: Path) -> None:
    assert out(exe, "late") == [1]  # no game time lost (#922)
    assert out(exe, "late", "median") == [2]  # the median alone moved it up


def test_trial_brings_a_clocked_down_cpu_back(exe: Path) -> None:
    held, heavy, after = out(exe, "clocked")
    assert held == 3 and heavy == 4
    assert after == 3  # #655: the trial at 20 fps fits, where waiting for a 60 ms frame to fit never would


def test_loss_only_up_returns_after_down_window(exe: Path) -> None:
    # Four hitch cases (peak iv, frames at >= 3): all stay at 20 fps (not 15) and return in 40 frames (2 s), not 100 (5 s);
    # steady 45 ms and 38 ms frames still move up at frames 4 and 10.
    assert out(exe, "hitch") == [3, 40, 3, 40, 3, 40, 3, 40, 4, 10]  # #1247


@pytest.mark.parametrize(("hz", "start", "window"), [(60, 2, 40), (120, 3, 60)])
@pytest.mark.parametrize("gap_ms", [0, 100, 500, 1000, 2000, 3000, 8000])
def test_pair_of_hitches_recovers_twice(exe: Path, hz: int, start: int, window: int, gap_ms: int) -> None:
    # Time at the faster interval between bursts. A third reversal still backs off to prevent endless cycling.
    gap = gap_ms * hz // (1000 * start)
    result = out(exe, "pair", str(hz), str(gap))
    assert result[:7] == [start, start + 1, window, start, start + 1, window, start]
    assert result[7:] == [start + 1, 5 * window, start]


def test_scattered_losses_after_hitch_still_back_off(exe: Path) -> None:
    assert out(exe, "scattered") == [3, 200]


def test_median_overload_after_hitch_still_backs_off(exe: Path) -> None:
    assert out(exe, "overload") == [3, 200]


def test_cap_and_120_hz(exe: Path) -> None:
    assert out(exe, "cap") == [2]
    assert out(exe, "hz120") == [5, 8]
