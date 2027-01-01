"""runtime/core/boot/patches.c's logichz hosts (the game logic at N Hz), cut from the source and run without the game:

- an image is one step of its own length (interval / N) up to 1/60 s, and above it the console's steps of 1/60, as many
  as 60 Hz frames it brings: a counter gets each 60 Hz frame once, whatever the images' intervals (with two steps of
  1/120 an image, time trial's clock ran at twice the game's time: lhz120-190d);
- the interval the ModuleSystem gets is never 0: main+0x1ca400 (1.9.0 main+0x7e7b0) finishes its substeps when
  interval - 1 == the substep, so a 0 hung every race at 120 Hz (fps-libres, lhz120tt2-gc8);
- LogicData.frames60 hands out the 60 Hz frames of each image (120 Hz: 0, 1, 0, 1; 144 Hz: 60 in 144 images),
  the remainder restarting when N changes (time trial back to 60), and hold is set on the images without one;
- the console's values are there from the boot on, before the first image (they were 0 until it);
- the step's values at N (1/N, N, 2/N, N/2, 1/(2N)) for the constant sites, the console's at 60;
- the step record gets {1/N s, 60/N frames};
- a clock kept in 60 Hz frames as a float (time trial's, main+0x23e1d20) advances on every image by the image's length,
  exactly, for hours at any N (it added 1.0 a step: twice the game's time at 120 fps, lhz120-190o);
- phive's world step and its grid's divisor are the same 1/N: one grid step a frame, one simulated second a second
  at any N (with the world at 1/60 and the divisor at 1/N it ran 2 steps of 1/60 per frame: 4x at 120 Hz), and the
  grid's rate 59.999996 and -1/60 follow N.
- with a free frame rate the console's steps until GO are a race's alone: not the menus' after a time trial, nor after a
  race left before its grid.

Usage: uv run pytest tests/runtime/core/boot/test_patches_logic.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/boot/patches.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
typedef struct { uint64_t x[32]; } Cpu;
enum { RT_SLOT_SCALE, RT_SLOT_LERP, RT_SLOT_DECAY, RT_SLOT_SCALE2 };
typedef struct { uint32_t off, rule, bits; } RtPatchSlot;
typedef struct { const char *name; } RtPatchSet;
typedef struct {
    uint64_t patch_page;
    const RtPatchSlot *patch_slots;
    const RtPatchSet *patch_sets;
    uint8_t *patch_on;
    int npatch_slots, npatch_sets;
} RtGame;
#define rt_log(...) ((void)0)
static void frame_logic_hz_60(void) {}
#define LOGIC_DATA 0x000
static int hz = 60;
static int frame_logic_hz(void) { return hz; }
// MKW_FPS=120's free step (game.c): off but in the "free" run, which gives each image its time and 1/60 s steps
typedef struct { int number; } RtVersion;
static const RtVersion version = {180};
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t a) { return a; }
enum { FREE_STEPS_MAX = 4 };   // host.h
static int is_free, free_console;
static double free_dt;
static int frame_free(void) { return is_free; }
static int free_most = FREE_STEPS_MAX;
static int frame_free_steps_max(void) { return free_most; }
static double frame_free_image(int *console) { *console = free_console; return free_dt; }
static void frame_logic_hz_reread(void) {}
static int races, racing;
static int race_scene_races(void) { return races; }
static int race_scene_on(void) { return racing; }
static int race_scene_roam(void) { return 0; }
static uint64_t plat_now_ns(void) { return 0; }
#include "logic.inc"

static uint8_t page[0x1000], sys_[0x600];
static LogicData *data(void) { return (LogicData *)(page + LOGIC_DATA); }

static void image(uint32_t interval) {   // what main+0x45e790 does once per image: str w8, [x19, #0x50c]
    Cpu c = {0};
    c.x[8] = interval;
    c.x[19] = (uint64_t)(uintptr_t)sys_;
    host_logic_copy(&c);
}

// What the modules do with an image: a counter +1 per step, one that adds the interval once per image, the time of the
// steps, and a float of the interval.
static void play(int argc, char **argv) {
    unsigned ticks = 0, added = 0, longest = 0;
    double time = 0, floats = 0;
    for (int i = 3; i < argc; i++) {
        image((uint32_t)atoi(argv[i]));
        uint32_t steps = *(uint32_t *)(sys_ + 0x50c);
        for (uint32_t s = 0; s < steps; s++) ticks += data()->frames60, time += data()->step;
        added += data()->frames60v, floats += data()->frames60f;
        if (steps > longest) longest = steps;
        if (!steps || steps != data()->steps || data()->step > 1.0f / 60) abort();
    }
    printf("ticks %u added %u time %.3f floats %.2f steps %u\n", ticks, added, time, floats, longest);
}

// Time trial's clock: floor(clock) + clock60 at each step, from 0; its largest error against the time of the images
// (in 60 Hz frames, whole vsyncs over N) and its smallest move.
static void clock_(int argc, char **argv) {
    float clock = 0;
    double worst = 0, least = 1e9;
    uint64_t vsyncs = 0;
    for (int n = atoi(argv[3]), i = 0; i < n; i++) {
        uint32_t interval = (uint32_t)atoi(argv[4 + i % (argc - 4)]);
        image(interval);
        float was = clock;
        for (uint32_t s = 0; s < data()->steps; s++) clock = floorf(clock) + data()->clock60;
        vsyncs += interval;
        double err = fabs(clock - (double)vsyncs * 60 / hz);
        if (err > worst) worst = err;
        if (clock - was < least) least = clock - was;
    }
    printf("%.3f %.3f\n", worst, least);
}

int main(int argc, char **argv) {
    logic_page = (uint64_t)(uintptr_t)page;
    hz = atoi(argv[1]);
    if (!strcmp(argv[2], "slots")) {   // one second of each per-step rule at N against the console's at 60
        static const RtPatchSlot slots[] = {{0x40, RT_SLOT_LERP, 0x3e99999au},     // x += (1 - x) * 0.3
                                            {0x44, RT_SLOT_DECAY, 0x3f7ae148u},    // v *= 0.98
                                            {0x48, RT_SLOT_SCALE, 0x3f800000u},    // v -= 1.0
                                            {0x4c, RT_SLOT_SCALE2, 0x3b449ba6u}};  // u += 0.003; p += u
        logic_slots = slots, logic_nslots = 4;
        image(1);
        float k = *(float *)(page + 0x40), f = *(float *)(page + 0x44), g = *(float *)(page + 0x48);
        float a = *(float *)(page + 0x4c);
        double x = 0, v = 1, w = 0, u = 0, p = 0;
        for (int i = 0; i < hz; i++) x += (1 - x) * k, v *= f, w -= g, u += a, p += u;
        printf("%.4f %.4f %.4f %.6f\n", x, v, w, p);
        return 0;
    }
    if (!strcmp(argv[2], "boot")) {   // what the game's boot reads, before any image
        static const RtPatchSlot slots[] = {{0x40, RT_SLOT_SCALE, 0x3f800000u}};
        static const RtPatchSet sets[] = {{"logichz"}};
        uint8_t on = 9;
        RtGame g = {(uint64_t)(uintptr_t)page, slots, sets, &on, 1, 1};
        logic_hz_set(&g);
        printf("%u %.9g %.9g %.9g %u %u\n", on, data()->step, data()->rate, *(float *)(page + 0x40), data()->frames60, data()->hold);
        image(1), image(1);
        printf("%u\n", data()->frames60);
        return 0;
    }
    if (!strcmp(argv[2], "hold")) {
        for (int i = 0; i < 8; i++) image(1), printf("%u %u\n", data()->frames60, data()->hold);
        return 0;
    }
    if (!strcmp(argv[2], "clock")) return clock_(argc, argv), 0;
    if (!strcmp(argv[2], "play")) return play(argc, argv), 0;
    if (!strcmp(argv[2], "item")) {   // straight motion at one metre per 60 Hz tick
        is_free = 1;
        double body = 0, target = 0, speed = 1, worst = 0;
        unsigned pairs = 0;
        for (int i = 0; i < 600; i++) {
            free_dt = 1.0 / (i < 120 ? 120 : i < 360 ? 58 : 59.5);  // two steps at 58, clock clipped near 1 at 59.5
            image(1);
            const LogicData *d = data();
            double start = body, h = 60.0 * d->step;
            if (d->clock60 - d->frames60 > PART_MAX) abort();
            pairs += d->steps == 2;
            for (uint32_t k = 0; k < d->steps; k++) {
                if (d->frames60) {
                    double lead = 1 + (d->clock60 - d->frames60) - h + d->item_bias;
                    speed = ++target + lead - body;
                }
                body += speed * h;
            }
            double error = fabs((body - start) / free_dt - 60);
            if (error > worst) worst = error;
        }
        printf("%u %.6f\n", pairs, worst);
        return 0;
    }
    if (!strcmp(argv[2], "free")) {   // images of 11, 8, 17 and 40 ms in turn, the last in the console's steps
        static const double ms[] = {11, 8, 17, 40};
        double real = 0, time = 0;
        float clock = 0;
        unsigned count = 0, adds = 0, bad = 0;
        is_free = 1;
        for (int i = 0; i < 4000; i++) {
            free_dt = ms[i & 3] / 1000, free_console = 0;
            if ((i & 3) == 3) free_console = 2 + i % 8 / 4, free_dt = free_console / 60.0;
            real += free_dt;
            image(1);
            const LogicData *d = data();
            for (uint32_t k = 0; k < d->steps; k++) {   // what each module does, with one LogicData for all its steps
                time += (double)d->step, count += d->frames60;
                float next = floorf(clock) + d->clock60;
                if (next < clock) bad++;
                clock = next;
            }
            adds += d->frames60v;
            if (d->steps != *(uint32_t *)(sys_ + 0x50c) || !d->hold != !!d->frames60 || d->step > 0.0201f) bad++;
        }
        printf("%d %d %d %d %u\n", fabs(time - real) < 0.01, abs((int)count - (int)(real * 60)) <= 1,
               abs((int)adds - (int)(real * 60)) <= 1, fabs((double)clock - real * 60) < 1.5, bad);
        return 0;
    }
    if (!strcmp(argv[2], "grid")) {   // the wait for GO after each of these
        is_free = 1, free_dt = 1.0 / 120;
        races = 1, image(1), printf("%d", race_countdown());               // the menus after a time trial, a race of 60 Hz
        racing = 1, races = 2, image(1), printf(" %d", race_countdown());   // a race begins
        *(uint32_t *)(page + LOGIC_GRID) = 1, image(1), printf(" %d", race_countdown());
        image(1), printf(" %d", race_countdown());                          // GO
        races = 3, image(1), printf(" %d", race_countdown());
        racing = 0, image(1), printf(" %d\n", race_countdown());            // left before its grid
        return 0;
    }
    int images = atoi(argv[2]);
    uint32_t interval = (uint32_t)atoi(argv[3]);
    unsigned sum = 0;
    for (int i = 0; i < images; i++) {
        image(interval);
        printf("%u %u %.9g\n", *(uint32_t *)(sys_ + 0x50c), data()->frames60, data()->frames60f);
        sum += data()->frames60;
    }
    LogicData *d = data();
    printf("sum %u values %.9g %.9g %.9g %.9g %.9g\n", sum, d->step, d->rate, d->step2, d->rate2, d->half_step);
    // phive's grid (main+0x2853200): steps = (uint)(dt / step), dt the world's step (main+0xe32ee4) and step its
    // divisor (main+0x2853260), both the same 1/N now; each step advances its GPU record's step, 1/N too
    unsigned grid_steps = (unsigned)(d->step / d->step);
    printf("phive %u %.6f %.9g %.9g\n", grid_steps, grid_steps * d->step * (float)hz, d->rate_below, d->neg_step);
    float rec[3] = {0};
    Cpu c = {0};
    c.x[8] = (uint64_t)(uintptr_t)rec;
    host_logic_step(&c);
    printf("record %.9g %.9g\n", rec[0], rec[1]);
    if (argc > 4) {   // then N changes (time trial at 60): the remainder starts over
        hz = atoi(argv[4]);
        image(1);
        printf("after %u\n", data()->frames60);
    }
    return 0;
}
"""


def f(x: float) -> str:
    """x as C prints a float with %.9g."""
    return f"{struct.unpack('<f', struct.pack('<f', x))[0]:.9g}"


def run(tmp_path: Path, *args: str) -> list[str]:
    cut = srccut.between(SOURCE, "// The game at N Hz", "static void seed_set(")
    exe = srccut.build(tmp_path, HARNESS, {"logic.inc": cut})
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_a_second_of_any_images_counts_60_frames_and_lasts_a_second(tmp_path: Path) -> None:
    for i, (hz, intervals, steps) in enumerate(
        (
            ("120", ["1"] * 120, 1),
            ("120", ["2"] * 60, 1),  # 60 fps: the ticks were 120
            ("120", ["1", "2", "1"] * 30, 1),
            ("120", ["4"] * 30, 2),  # 30 fps: the console's two steps
            ("120", ["1", "2", "3", "6"] * 10, 3),
            ("120", ["1", "3"] * 30, 2),
            ("144", ["2"] * 72, 1),
            ("144", ["3"] * 48, 2),
            ("60", ["1"] * 60, 1),
            ("60", ["2"] * 30, 2),
        )
    ):
        (tmp_path / str(i)).mkdir()
        got = run(tmp_path / str(i), hz, "play", *intervals)[0].split()
        assert got[1] == got[3] == "60", (hz, intervals[:4], got)
        assert abs(float(got[5]) - 1) < 1 / 60 and abs(float(got[7]) - 60) < 1, (hz, intervals[:4], got)
        assert got[9] == str(steps), (hz, intervals[:4], got)


def test_only_a_race_waits_for_go(tmp_path: Path) -> None:
    # the menus after a time trial took it for a race that began, and stayed at 60 fps for 15 s
    assert run(tmp_path, "120", "grid") == ["0 1 2 0 1 0"]


def test_an_item_keeps_its_speed_when_a_free_image_needs_two_steps(tmp_path: Path) -> None:
    pairs, worst = run(tmp_path, "120", "item")[0].split()
    assert int(pairs) > 0
    assert float(worst) < 0.001


def test_a_float_clock_keeps_the_images_time_at_any_rate(tmp_path: Path) -> None:
    for i, (hz, images, error) in enumerate(
        (
            ("120", ["1"], 0.01),  # it gained a frame every two images
            ("120", ["2"], 0.01),
            ("144", ["1"], 0.01),
            ("240", ["1"], 0.01),
            ("60", ["1"], 0),
            ("120", ["1", "2", "3"], 1),  # the long images' own remainder is a frame at most
        )
    ):
        (tmp_path / str(i)).mkdir()
        worst, least = run(tmp_path / str(i), hz, "clock", "100000", *images)[0].split()
        assert float(worst) <= error, (hz, images, worst)
        assert float(least) > 0, (hz, images, least)


def test_120_hz_keeps_the_interval_and_hands_out_60_hz_frames(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "8", "1")
    assert (
        out[:8] == ["1 0 0.5", "1 1 0.5"] * 4
    )  # the interval as NVN gave it, never 0; a 60 Hz frame every other image
    assert out[8] == f"sum 4 values {f(1 / 120)} 120 {f(2 / 120)} 60 {f(1 / 240)}"
    assert out[9] == f"phive 1 1.000000 {f(120 * 59.999996 / 60)} {f(-1 / 120)}"
    assert out[10] == f"record {f(1 / 120)} 0.5"


def test_the_boot_reads_the_rate_before_the_first_image(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "boot")  # they were 0 until an image was presented
    # the console's step until an image; the second one at 120 brings its 60 Hz frame
    assert out == [f"1 {f(1 / 60)} 60 1 1 0", "1"]


def test_the_images_without_a_60_hz_frame_hold_the_counts(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "hold")
    assert out == ["0 1073741824", "1 0"] * 4
    (tmp_path / "60").mkdir()
    assert run(tmp_path / "60", "60", "hold") == ["1 0"] * 8


def test_144_hz_gives_60_frames_a_second(tmp_path: Path) -> None:
    out = run(tmp_path, "144", "144", "1")
    pairs = [line.split() for line in out[:144]]
    assert {p[0] for p in pairs} == {"1"} and {p[1] for p in pairs} == {"0", "1"}
    assert out[144].startswith("sum 60 ")


def test_a_slow_image_is_the_consoles_step(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "4", "2")  # 60 fps at 120 Hz: one step of 1/60, one 60 Hz frame each
    assert out[:4] == ["1 1 1"] * 4
    assert out[4] == f"sum 4 values {f(1 / 60)} 60 {f(1 / 30)} 30 {f(1 / 120)}"
    assert out[6] == f"record {f(1 / 60)} 1"


def test_60_hz_is_the_console(tmp_path: Path) -> None:
    out = run(tmp_path, "60", "3", "1", "60")
    assert out[:3] == ["1 1 1"] * 3
    assert out[3] == f"sum 3 values {f(1 / 60)} 60 {f(1 / 30)} 30 {f(1 / 120)}"
    assert out[4] == f"phive 1 1.000000 {f(59.999996)} {f(-1 / 60)}"
    assert out[5] == f"record {f(1 / 60)} 1"


def test_a_change_of_rate_restarts_the_remainder(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "1", "1", "60")  # one image at 120 owes half a frame; at 60 a whole one, no carry
    assert out[0] == "1 0 0.5"
    assert out[-1] == "after 1"


def test_phive_runs_one_step_a_frame_at_any_rate(tmp_path: Path) -> None:
    for hz in ("90", "144", "165", "240"):
        (tmp_path / hz).mkdir()
        out = run(tmp_path / hz, hz, "1", "1")
        assert out[2].startswith("phive 1 1.000000 "), (hz, out[2])


def test_per_step_rules_give_the_console_second_at_any_rate(tmp_path: Path) -> None:
    (tmp_path / "60").mkdir()
    console = run(tmp_path / "60", "60", "slots")[0].split()
    for hz in ("120", "144", "165", "240"):
        (tmp_path / hz).mkdir()
        got = run(tmp_path / hz, hz, "slots")[0].split()
        assert got[:3] == console[:3], hz
        # v += a; p += v sums a * N(N+1)/2: the (N+1)/N left is the console's own step, 1/60 at most (scale2)
        assert abs(float(got[3]) / float(console[3]) - 1) < 1 / 60, (hz, got[3], console[3])


def test_a_free_frame_rate_keeps_the_clock_s_time(tmp_path: Path) -> None:
    # MKW_FPS=120: the steps' time, the counters of 60 Hz frames, those added once an image and the float clock all agree
    assert run(tmp_path, "120", "free") == ["1 1 1 1 0"]
