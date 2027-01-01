"""The haze map's draw waits for the main view's scene block (runtime/core/boot/scene_order.c, whole, with a game made of a
few words of memory and a clock that each wait moves on):

- the block is ready: the game's method runs at once, with its arguments
- it is late: the method runs only when it is ready, and the virtual core is given up meanwhile
- the last frame had none either (a menu), or it is another pass: no wait
- it never comes: the wait ends, and the next ones are left out until the block is there in time again; a race waits longer
- the bit comes before the block is filled: the method runs only when the fill has returned
- the slot is left alone when it holds another function, on a version without the addresses and with MKW_SCENE_ORDER=0

Usage: uv run pytest tests/runtime/core/boot/test_scene_order.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/core/boot/scene_order.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef struct {
    const char *display;
    uint64_t haze_map_slot, haze_map_fn, scene_blocks;
    uint16_t scene_ready, scene_ready_last;
    uint64_t scene_fill_slot, scene_fill_fn;
} RtVersion;
#define LD32(a) (*(const uint32_t *)(uintptr_t)(a))
#define LD64(a) (*(const uint64_t *)(uintptr_t)(a))
enum { METHOD = 0x40, FILL = 0x80, PAGE = 0x7000 };

static uint64_t mem[64];   // main: the slot at 8, the global at 16
static uint32_t block[16];
static uint64_t holder, now, ready_at = ~0ull;
static int cores = 1, race, back_with = -1;
static RtVersion version = {"1.9.0", 8, METHOD, 16, 12, 8, 24, FILL};
static void (*host)(Cpu *), (*fill)(Cpu *);
static int filled = 1, filling;   // the block's bytes are there; scene_order.c's own flag
static uint64_t fill_end = ~0ull;
static void map(void);

static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return off ? (uint64_t)(uintptr_t)mem + off : 0; }
static int rt_knob(const char *n, const char *def) {
    const char *e = getenv("ORDER");
    return !strcmp(n, "SCENE_ORDER") && atoi(e ? e : def);
}
#define RT_KNOB_ON(mode) (mode)
static void rt_log(const char *f, ...) { (void)f; }
static int race_scene_on(void) { return race; }
static int kern_core_away(void) { cores--; return 1; }
static void kern_core_back(int *away) { cores += *away, *away = 0; }
static void tick(uint64_t ns) {
    if (cores) printf("waits on its core ");
    if ((now += ns) >= ready_at) block[3] |= 1;
    if (now >= fill_end) filled = 1, filling = 0;   // the fill returned, on its own thread
}
static uint64_t plat_now_ns(void) { return now; }
static void plat_yield(void) { tick(1000); }
static void plat_sleep_ns(uint64_t ns) { tick(ns); }
static void rt_register_host(uint64_t a, void (*fn)(Cpu *)) { *(a == PAGE + 0xbf0 ? &fill : &host) = a - PAGE < 0x1000 ? fn : NULL; }
static void rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list a;
    va_start(a, n);
    uint64_t x0 = va_arg(a, uint64_t), x1 = va_arg(a, uint64_t);
    va_end(a);
    (void)c;
    if (fn == rt_main_addr(FILL)) {   // the game's fill: the bit first, the bytes 2 ms later; a map is drawn meanwhile
        block[3] |= 1, filled = 0, fill_end = now + 2000000;
        map();
        filled = 1, fill_end = ~0ull;
        return;
    }
    back_with = fn == rt_main_addr(METHOD) && n == 8 && x0 == 11 && x1 == 22 ? (int)(block[3] & 1) & filled : -2;
}

#include "scene_order.inc"

// a frame: last = the last frame had the block, late = when it comes (us, -1 never); prints what the method saw, when
static void draw(int stage, int last, int late) {
    Cpu c = {{11, 22, (uint64_t)stage}};
    block[2] = (uint32_t)last, block[3] = late == 0;
    now = 1000000, ready_at = late < 0 ? ~0ull : now + (uint64_t)late * 1000, back_with = -1;
    host(&c);
    printf("%d@%.1f ", back_with, (double)(now - 1000000) / 1e6);
}

static void map(void) {
    Cpu c = {{11, 22, 1}};
    host(&c);
    printf("%d@%.1f ", back_with, (double)(now - 1000000) / 1e6);
}
static void fill_view(uint32_t view, int stage) {
    uint32_t v[3] = {0, 0, 0xab00 | view};
    Cpu c = {{11, (uint64_t)stage, 0, (uint64_t)(uintptr_t)v}};
    block[2] = 1, block[3] = 0, now = 1000000, ready_at = ~0ull;
    fill(&c);
}

int main(int argc, char **argv) {
    const char *s = argc > 1 ? argv[1] : "";
    if (!strcmp(s, "other")) version.haze_map_fn = METHOD + 8;
    if (!strcmp(s, "unknown")) version.haze_map_slot = 0;
    holder = (uint64_t)(uintptr_t)block;
    mem[3] = rt_main_addr(!strcmp(s, "otherfill") ? FILL + 8 : FILL);
    mem[1] = rt_main_addr(METHOD), mem[2] = (uint64_t)(uintptr_t)&holder;
    scene_order_host(PAGE), scene_order_init(PAGE);
    if (mem[1] == rt_main_addr(METHOD)) { puts("alone"); return 0; }
    if (mem[1] - PAGE >= 0x1000) return 4;
    if (!strcmp(s, "time")) draw(1, 1, 0), draw(1, 1, 100), draw(1, 1, 3000);
    if (!strcmp(s, "none")) draw(1, 0, 3000), draw(0, 1, 3000), mem[2] = 0, draw(1, 1, 3000);
    if (!strcmp(s, "never")) draw(1, 1, -1), draw(1, 1, -1), draw(1, 1, 0), draw(1, 1, 3000);
    if (!strcmp(s, "fill")) fill_view(0, 4), fill_view(1, 4), fill_view(0, 3);
    if (!strcmp(s, "otherfill")) printf("%s ", mem[3] == rt_main_addr(FILL + 8) ? "alone" : "taken"), draw(1, 1, 100);
    if (!strcmp(s, "race")) race = 1, draw(1, 1, 30000), draw(1, 1, -1);
    puts(cores == 1 ? "" : "core lost");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    text = "\n".join(line for line in lines if not line.startswith("#include"))
    return srccut.build(tmp_path_factory.mktemp("scene_order"), HARNESS, {"scene_order.inc": text})


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_the_draw_sees_the_block(exe: Path) -> None:
    assert out(exe, "time") == ["1@0.0", "1@0.1", "1@3.0"]


def test_no_wait_without_one_to_wait_for(exe: Path) -> None:
    assert out(exe, "none") == ["0@0.0", "0@0.0", "0@0.0"]


def test_a_wait_ends(exe: Path) -> None:
    assert out(exe, "never") == ["0@20.0", "0@0.0", "1@0.0", "1@3.0"]
    assert out(exe, "race") == ["1@30.0", "0@100.0"]


def test_the_bit_comes_before_the_block_is_filled(exe: Path) -> None:
    # the main view's fill; another view's and another stage, which the map does not wait for
    assert out(exe, "fill") == ["1@2.0", "0@0.0", "0@0.0"]


def test_an_unknown_fill_leaves_the_bit_alone(exe: Path) -> None:
    assert out(exe, "otherfill") == ["alone", "1@0.1"]


@pytest.mark.parametrize("why", ["other", "unknown"])
def test_the_slot_is_left_alone(exe: Path, why: str) -> None:
    assert out(exe, why) == ["alone"]


def test_switched_off(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORDER", "0")
    assert out(exe, "time") == ["alone"]
