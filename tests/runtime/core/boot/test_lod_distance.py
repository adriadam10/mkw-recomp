"""MKW_DETAIL_DISTANCE multiplies the game's own distances (runtime/core/boot/lod_distance.c, whole, with a game made of a
few words of memory):

- half the setting is the factor, live, on what the game had there: never on what was already multiplied
- a value the game writes itself becomes the new base; a setting out of range is the console's distance
- the game's method runs after it, with its arguments
- "dynamic" gives each place that reads the distance its own factor (1.8.0, 1.9.0), and three or four players' race at
  the console's 30 fps is on time
- the slot is left alone when it holds another function and on a version without the addresses

Usage: uv run pytest tests/runtime/core/boot/test_lod_distance.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/core/boot/lod_distance.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef struct { int number; const char *display; uint64_t lod_prepare_slot, lod_prepare_fn; } RtVersion;
enum { METHOD = 0x40, PAGE = 0x7000 };
static uint8_t page[0x1000];   // the patch page's words, for the readers' addresses
static uint64_t mem[64];
static RtVersion version = {0, "test", 8, METHOD};   // no readers to patch, but in "dynamic"
static void (*host)(Cpu *);
static double setting;
static const char *fps = "auto";
static int dynamic, racing, late, views = 1, frame;
static uint64_t now;
static float object[64], seen;
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return off ? (uint64_t)(uintptr_t)mem + off : 0; }
static double cfg_double(const char *n) { return strcmp(n, "MKW_DETAIL_DISTANCE") ? -1 : setting; }
static const char *cfg_value(const char *n) { return !strcmp(n, "MKW_FPS") ? fps : dynamic ? "dynamic" : "2"; }
static int cfg_int(const char *n) { (void)n; return 1; }
#define RT_KNOB_ON(mode) (mode)
static int rt_knob(const char *n, const char *d) { (void)n; return atoi(d); }
static int race_scene_on(void) { return racing; }
static uint64_t plat_now_ns(void) { return now += views > 2 ? 33333333 : late ? 25000000 : 16666667; }
static int vk_exec_frame_views(void) { return ++frame % 3 ? views : 0; }   // 0: the replay has not begun the frame
static void rt_log(const char *f, ...) { (void)f; }
static void rt_register_host(uint64_t a, void (*fn)(Cpu *)) { host = a - PAGE < 0x1000 ? fn : NULL; }
static void rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list a;
    va_start(a, n);
    int ok = fn == rt_main_addr(METHOD) && n == 8;
    for (int i = 0; i < n; i++) ok &= va_arg(a, uint64_t) == c->x[i];
    va_end(a);
    seen = ok ? object[0x80 / 4] : -1;   // what the game's method copies to the global
}

#include "lod_distance.inc"

// "SETTING" is a frame with it, "=V" the game writing its field
int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "dynamic")) {   // each reader's factor, frames late and then on time
        version.number = atoi(argv[2]), dynamic = racing = late = 1, setting = 2;
        if (argc > 3) views = atoi(argv[3]);
        if (argc > 4) fps = argv[4];
        mem[1] = rt_main_addr(METHOD);
        lod_distance_host(PAGE), lod_distance_init((uint64_t)(uintptr_t)page);
        object[0x80 / 4] = 1;
        Cpu c = {{(uint64_t)(uintptr_t)object, 1, 2, 3, 4, 5, 6, 7}};
        for (int part = 0; part < 2; part++, late = 0) {
            for (int i = 0; i < 1000; i++) host(&c);
            const uint64_t *at = (const uint64_t *)(uintptr_t)(page + READER_PTR);
            printf("%g %g %g ", (double)*(float *)(uintptr_t)at[0], (double)*(float *)(uintptr_t)at[10],
                   (double)*(float *)(uintptr_t)at[11]);
        }
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "other")) version.lod_prepare_fn = METHOD + 8;
    if (argc > 1 && !strcmp(argv[1], "unknown")) version.lod_prepare_slot = 0;
    mem[1] = rt_main_addr(METHOD);
    lod_distance_host(PAGE), lod_distance_init(PAGE);
    if (mem[1] == rt_main_addr(METHOD)) { puts("alone"); return 0; }
    if (mem[1] - PAGE >= 0x1000 || !host) return 4;
    object[0x80 / 4] = 1;
    for (int i = 1; i < argc; i++) {
        if (*argv[i] == '=') { object[0x80 / 4] = (float)atof(argv[i] + 1); continue; }
        setting = atof(argv[i]);
        Cpu c = {{(uint64_t)(uintptr_t)object, 1, 2, 3, 4, 5, 6, 7}};
        host(&c);
        printf("%g ", (double)seen);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    text = "\n".join(line for line in lines if not line.startswith("#include"))
    return srccut.build(tmp_path_factory.mktemp("lod_distance"), HARNESS, {"lod_distance.inc": text})


@pytest.mark.parametrize(
    ("frames", "factors"),
    [
        (["2", "2"], ["1", "1"]),
        (["8", "8", "8"], ["4", "4", "4"]),
        (["1", "1.5", "3", "4", "6", "2"], ["0.5", "0.75", "1.5", "2", "3", "1"]),
        (["4", "=3", "4", "4", "2"], ["2", "6", "6", "3"]),
        (["0", "-3", "nan", "1000"], ["1", "1", "1", "1"]),
    ],
)
def test_the_factor(exe: Path, frames: list[str], factors: list[str]) -> None:
    r = srccut.run(exe, *frames)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == factors


@pytest.mark.parametrize("version", ["180", "190"])
def test_dynamic_shortens_two_kinds_of_reader_while_frames_are_late(exe: Path, version: str) -> None:
    # the others, how far a model is drawn (0.5 at least), where it changes to simpler ones; then back at the console's
    assert srccut.run(exe, "dynamic", version).stdout.split() == ["1", "0.5", "0.125", "1", "1", "0.125"]


def test_dynamic_takes_30_fps_as_on_time_with_four_players(exe: Path) -> None:
    assert srccut.run(exe, "dynamic", "190", "4").stdout.split() == ["1", "1", "0.125"] * 2


@pytest.mark.parametrize("fps", ["240", "unlimited", "monitor"])
def test_dynamic_holds_60_at_a_free_frame_rate(exe: Path, fps: str) -> None:
    # its frames on time are 60 a second's: 240 would never be reached, and the distance would stay at its shortest
    assert srccut.run(exe, "dynamic", "190", "1", fps).stdout.split() == ["1", "0.5", "0.125", "1", "1", "0.125"]


@pytest.mark.parametrize("why", ["other", "unknown"])
def test_the_slot_is_left_alone(exe: Path, why: str) -> None:
    assert srccut.run(exe, why).stdout.split() == ["alone"]
