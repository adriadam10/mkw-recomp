"""The plugin API's pad filter, frame capture and registrations of runtime/plugin/plugin.c, cut from the real source
with the plugin API header (mkw_plugin.h) and the platform's atomics stubbed:

- plugins_input_filter: the filters run in order on the 16 buttons, the sticks and the Guide button; the bits above
  the 16 (the stick directions input.c makes after them) stay as they were.
- frame capture: a request (16..4096 a side) is answered by the next present, box-filtered down to fit it with its
  aspect kept and never scaled up; a second request replaces a waiting one, and the answer ends the request.
- a callback or filter is only taken from mkw_plugin_init, up to its limit.

Usage: uv run pytest tests/runtime/plugin/test_plugin.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/plugin/plugin.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mkw_plugin.h"

#define MAX_PLUGINS 4
#define MAX_LOADED_CB 2
static int in_init, nloaded_cb, nexit_cb;
static struct { void (*cb)(void *); void *user; } loaded_cb[MAX_LOADED_CB], exit_cb[MAX_LOADED_CB];
static void rt_log(const char *f, ...) { (void)f; }
static int32_t plat_cas32(volatile int32_t *p, int32_t v, int32_t expect) {
    int32_t old = *p;
    if (old == expect) *p = v;
    return old;
}
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }

#include "plugin.inc"

static void swap_ab(MkwPad *p, void *user) {
    (void)user;
    uint64_t a = p->buttons & 1, b = p->buttons >> 1 & 1;
    p->buttons = (p->buttons & ~3ull) | b | a << 1 | 0xff0000;   // bits above 16 are not the filter's
    p->lx = -p->lx;
}
static void guide_off(MkwPad *p, void *user) { p->guide = 0, p->ry += *(int *)user; }

static void got(const uint8_t *rgba, int w, int h, int row, void *user) {
    printf("%s %dx%d row %d first %d,%d,%d,%d\n", (const char *)user, w, h, row, rgba[0], rgba[1], rgba[2], rgba[3]);
}
static void noop(void *u) { (void)u; }

int main(void) {
    printf("outside %d\n", api_input_filter(swap_ab, NULL));
    in_init = 1;
    static int add = 5;
    printf("filters %d %d\n", api_input_filter(swap_ab, NULL), api_input_filter(guide_off, &add));
    api_on_game_loaded(noop, NULL), api_on_game_loaded(noop, NULL), api_on_game_loaded(noop, NULL);
    printf("loaded %d\n", nloaded_cb);
    int e1 = api_on_exit(noop, NULL), e2 = api_on_exit(noop, NULL), e3 = api_on_exit(noop, NULL);
    printf("exit %d %d %d\n", e1, e2, e3);
    uint64_t buttons = 0x30001;   // A, and two direction bits above the 16
    int32_t sticks[4] = {100, 200, 300, 400};
    int guide = 1;
    plugins_input_filter(0, &buttons, sticks, &guide);
    printf("pad %#llx %d %d %d %d guide %d\n", (unsigned long long)buttons, sticks[0], sticks[1], sticks[2], sticks[3],
           guide);

    static uint8_t img[8 * 4 * 4];   // 8x4: the left half white, the right half black
    for (int y = 0; y < 4; y++)
        for (int x = 0; x < 8; x++) memset(img + 4 * (y * 8 + x), x < 4 ? 255 : 0, 4);
    printf("small %d wanted %d\n", api_frame_capture(8, 8, got, "x"), plugins_frame_wanted());
    int r1 = api_frame_capture(16, 16, got, "first");
    int r2 = api_frame_capture(16, 16, got, "same");   // replaces the waiting one
    printf("asks %d %d wanted %d\n", r1, r2, plugins_frame_wanted());
    plugins_frame_captured(img, 8, 4);   // smaller than asked: as it is
    printf("after %d\n", plugins_frame_wanted());
    plugins_frame_captured(img, 8, 4);   // nothing asked: nothing
    static uint8_t big[64 * 32 * 4];
    for (int y = 0; y < 32; y++)
        for (int x = 0; x < 64; x++) memset(big + 4 * (y * 64 + x), x < 2 ? 200 : 100, 4);
    api_frame_capture(16, 16, got, "down");
    plugins_frame_captured(big, 64, 32);   // the width binds: 16x8, the first box 4x4 of 200,200,100,100 columns
    api_frame_capture(16, 100, got, "tall");
    plugins_frame_captured(big, 32, 64);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    cut = srccut.between(SOURCE, "static void api_on_game_loaded(", "static char profile_name[")
    cut += srccut.between(SOURCE, "static struct { MkwPadFn fn; void *user; } filters[", "static void api_menu_open(")
    cut += srccut.between(SOURCE, "static struct { MkwFrameFn cb; void *user;", "// ---- version 4, continued")
    flags = ("-std=gnu11", f"-I{ROOT / 'runtime/plugin'}")
    exe = srccut.build(tmp_path_factory.mktemp("plugin"), HARNESS, {"plugin.inc": cut}, flags=flags)
    out = srccut.output(exe)
    return dict(line.split(" ", 1) for line in out.splitlines())


def test_registrations_only_in_init_and_up_to_their_limit(out: dict[str, str]) -> None:
    assert out["outside"] == "0"
    assert out["filters"] == "1 1"
    assert out["loaded"] == "2" and out["exit"] == "1 1 0"


def test_filters_run_in_order_on_the_16_buttons(out: dict[str, str]) -> None:
    assert out["pad"] == "0x30002 -100 200 300 405 guide 0"


def test_frame_capture(out: dict[str, str]) -> None:
    assert out["small"] == "0 wanted 0"
    assert out["asks"] == "1 1 wanted 1"
    assert out["same"] == "8x4 row 32 first 255,255,255,255"
    assert "first" not in out
    assert out["after"] == "0"
    assert out["down"] == "16x8 row 64 first 150,150,150,255"
    assert out["tall"].startswith("16x32 row 64 ")  # 16 of 100 asked: the width binds, the height follows it
