"""MKW_FRAMEGEN=auto's fit (runtime/gfx/vk/device/fg_fit.c), built whole and run with MKW_FPS=auto's own controller
(fps_auto.c) against a model of the game, its GPU and the made frames:

- where the GPU has no time for the generation, the game runs at the speed it has with it off (98 % or more), at a
  fixed rate and with MKW_FPS=auto. Without the fit it does not (the bug: the made frames slow the game, its interval
  grows, more refreshes fit and more frames are made).
- where the GPU has time to spare the factor never moves, with uneven frames and hitches too.
- a CPU too slow for the rate keeps its made frames but for short tests, further and further apart.
- a GPU whose clock follows its load ends generating, though its frames look too dear while it is idle.
- 2x stays where it fits and more does not; a lighter scene gets its frames back; nothing swings every few seconds.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_fg_fit.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
DEVICE = ROOT / "runtime/gfx/vk/device"
FPS_AUTO = ROOT / "runtime/core/boot/fps_auto.c"
HOST_H = ROOT / "runtime/core/base/host.h"

HARNESS = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fps_auto_h.inc"
#include "fps_auto.inc"
#include "fg_fit.h"
#include "fg_fit.inc"

// The factor a 60 Hz screen has at the interval (vk_framegen.c fits): 1, 2, 3, 4 at 60, 30, 20 and 15 fps
static int factor(int iv, int level, int hz) {
    int full = hz * iv / 60 > 4 ? 4 : hz * iv / 60;
    return level == FG_FIT_OFF ? 1 : level == FG_FIT_TWO && full > 2 ? 2 : full;
}

// mode fps hz cpu gpu fixed per_frame jitter hitch_every clocked seconds gpu_after
int main(int argc, char **argv) {
    if (argc != 13) return 2;
    const char *mode = argv[1];   // off, old (no fit), fit
    int fps = atoi(argv[2]), hz = atoi(argv[3]);   // fps 0: auto
    double cpu = atof(argv[4]), gpu = atof(argv[5]), fixed = atof(argv[6]), per = atof(argv[7]), jit = atof(argv[8]);
    int hitch = atoi(argv[9]), clocked = atoi(argv[10]);
    double secs = atof(argv[11]), after = atof(argv[12]);
    FpsAuto a;
    fps_auto_reset(&a);
    FgFit f;
    fg_fit_reset(&f);
    int iv = fps ? 60 / fps : 1, changes = 0, late_changes = 0, frames = 0;
    double t = 0, game = 0, made = 0, gen_time = 0, clock = 1, busy = 1, ivs = 0, t0 = 0;
    int counting = 0;
    unsigned rnd = 1;
    while (t < secs * 1000) {
        double asked = iv * 1000.0 / 60;
        int m = !strcmp(mode, "off") ? 1 : factor(iv, !strcmp(mode, "old") ? FG_FIT_FULL : f.level, hz);
        rnd = rnd * 1103515245u + 12345u;
        double j = jit * ((rnd >> 16 & 1023) / 511.5 - 1);
        // the first 10 s are the menus: light frames, as before every race (fps_auto.c's trials ask that 30 held once)
        double g = (t < 10000 ? 8 : t > secs * 500 && after > 0 ? after : gpu) + j;
        double gen = m > 1 ? fixed + per * (m - 1) : 0;
        // clocked: down to 60 % where the GPU idles, up as it fills, within a few frames
        if (clocked) clock += ((busy > 0.9 ? 1 : 0.6) - clock) / 3;
        double work = (g + gen) / clock;
        busy = work / asked;
        double real = fmax(asked, fmax(cpu + j, work));
        if (t >= 10000 && !counting) counting = 1, t0 = t, game = made = gen_time = ivs = 0, frames = 0, changes = 0;
        if (hitch && frames % hitch == hitch - 1) real += 60;
        t += real, game += asked, made += m - 1, frames++, ivs += iv;
        if (m > 1) gen_time += real;
        if (!fps) iv = fps_auto_step(&a, fmax(cpu + j, work) + real - fmax(asked, fmax(cpu + j, work)), real, asked);
        if (!strcmp(mode, "fit")) {
            int was = f.level, full = hz * iv / 60;
            if (full < 2) fg_fit_gap(&f);
            else fg_fit_step(&f, real, asked, gen / clock, full > 2);
            if (f.level != was) changes++, late_changes += t > secs * 750;
        }
    }
    printf("{\"speed\": %.4f, \"fps\": %.2f, \"made\": %.3f, \"generating\": %.3f, \"changes\": %d, \"late\": %d, \"iv\": %.2f}\n",
           game / (t - t0), frames * 1000 / (t - t0), made / frames, gen_time / (t - t0), changes, late_changes, ivs / frames);
    return 0;
}
"""


@pytest.fixture(scope="module")
def model(tmp_path_factory: pytest.TempPathFactory) -> Path:
    host = HOST_H.read_text(encoding="utf-8")
    head = host[host.index("#define FPS_AUTO_MAX") : host.index("int probe_discord(void)")]
    cuts = {
        "fps_auto_h.inc": head,
        "fps_auto.inc": FPS_AUTO.read_text(encoding="utf-8").split('#include "host.h"', 1)[1],
        "fg_fit.h": (DEVICE / "fg_fit.h").read_text(encoding="utf-8"),
        # both files are one unit here: their private names must not meet
        "fg_fit.inc": "#define losing fit_losing\n#define twice fit_twice\n#undef TRIAL_S\n"
        + (DEVICE / "fg_fit.c").read_text(encoding="utf-8"),
    }
    return srccut.build(tmp_path_factory.mktemp("fgfit"), HARNESS, cuts)


def play(
    exe: Path,
    mode: str,
    *,
    fps: int = 30,
    hz: int = 60,
    cpu: float = 10,
    gpu: float,
    fixed: float = 5,
    per: float = 1.3,
    jitter: float = 1,
    hitch: int = 0,
    clocked: int = 0,
    seconds: float = 120,
    after: float = 0,
) -> dict[str, float]:
    args = (fps, hz, cpu, gpu, fixed, per, jitter, hitch, clocked, seconds, after)
    return json.loads(srccut.output(exe, mode, *(str(x) for x in args)))


TIGHT = [
    {"fps": 15, "gpu": 64, "fixed": 6},  # wfg15d's GTX 1050 Ti: 15 fps just held without made frames
    {"fps": 30, "gpu": 31},
    {"fps": 30, "gpu": 38},  # late without them too
    {"fps": 60, "hz": 120, "gpu": 14},
    {"fps": 0, "gpu": 31},
    {"fps": 0, "gpu": 47},
    {"fps": 0, "hz": 120, "gpu": 15},
    {"fps": 0, "hz": 120, "gpu": 31},
]


@pytest.mark.parametrize("case", TIGHT, ids=str)
def test_a_gpu_with_no_time_keeps_the_game_at_its_speed(model: Path, case: dict[str, float]) -> None:
    off, old, fit = (play(model, m, **case) for m in ("off", "old", "fit"))
    assert old["fps"] < 0.97 * off["fps"], "the model shows no slowdown: it tests nothing"
    assert fit["fps"] >= 0.98 * off["fps"]
    assert fit["speed"] >= 0.98 * off["speed"]
    assert fit["late"] <= 4  # the last quarter, 30 s: two failed trials at most


@pytest.mark.parametrize("fps", [0, 15, 30])
@pytest.mark.parametrize("hitch", [0, 40])
@pytest.mark.parametrize("hz", [60, 120])
def test_a_gpu_with_time_to_spare_keeps_the_factor(model: Path, fps: int, hitch: int, hz: int) -> None:
    case = {"fps": fps, "hz": hz, "gpu": 9 if fps == 0 else 20, "fixed": 2, "per": 0.5, "jitter": 3, "hitch": hitch}
    old, fit = play(model, "old", **case), play(model, "fit", **case)
    assert fit["changes"] == 0
    assert fit["made"] == old["made"]


def test_a_slow_cpu_keeps_its_made_frames(model: Path) -> None:
    fit = play(model, "fit", cpu=42, gpu=15)
    assert fit["generating"] > 0.9
    assert fit["late"] <= 2


def test_a_cheap_generation_is_never_tested(model: Path) -> None:
    assert play(model, "fit", cpu=42, gpu=10, fixed=0.3, per=0.1)["changes"] == 0


def test_a_clock_that_follows_the_load(model: Path) -> None:
    # at the idle clock the frame and its generation look like 25 / 0.6 + 6.3 / 0.6 = 52 ms; at the full one, 31
    fit = play(model, "fit", gpu=25, clocked=1, jitter=0.5)
    assert fit["generating"] > 0.9
    assert fit["speed"] >= 0.98 * play(model, "off", gpu=25, clocked=1, jitter=0.5)["speed"]


def test_two_stays_where_more_does_not_fit(model: Path) -> None:
    case = {"hz": 120, "gpu": 25, "fixed": 4, "per": 2.5, "jitter": 0.5}  # 2x: 31.5 of 33.3 ms, 4x: 36.5
    fit = play(model, "fit", **case)
    assert 0.8 < fit["made"] < 1.4
    assert fit["speed"] >= 0.98 * play(model, "off", **case)["speed"]


def test_a_lighter_scene_gets_its_frames_back(model: Path) -> None:
    fit = play(model, "fit", gpu=31, after=15, seconds=240)
    assert 0.3 < fit["generating"] < 0.65  # the second half, less the wait before the trial
