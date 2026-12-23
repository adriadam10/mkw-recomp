"""MKW_DETAIL_DISTANCE multiplies the game's own distances (runtime/core/boot/lod_distance.c, whole, with a game made of a
few words of memory):

- half the setting is the factor, live, on what the game had there: never on what was already multiplied
- a value the game writes itself becomes the new base; a setting out of range is the console's distance
- the game's method runs after it, with its arguments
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
typedef struct { const char *display; uint64_t lod_prepare_slot, lod_prepare_fn; } RtVersion;
enum { METHOD = 0x40, PAGE = 0x7000 };
static uint64_t mem[64];
static RtVersion version = {"1.9.0", 8, METHOD};
static void (*host)(Cpu *);
static double setting;
static float object[64], seen;
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return off ? (uint64_t)(uintptr_t)mem + off : 0; }
static double cfg_double(const char *n) { return strcmp(n, "MKW_DETAIL_DISTANCE") ? -1 : setting; }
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


@pytest.mark.parametrize("why", ["other", "unknown"])
def test_the_slot_is_left_alone(exe: Path, why: str) -> None:
    assert srccut.run(exe, why).stdout.split() == ["alone"]
