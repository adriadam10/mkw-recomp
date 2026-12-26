"""The mouse as the game's own pointer (runtime/input/input.c input_pointer_motion, mouse_camera; input_script.c MOUSE),
cut from the real source: while the game asks for the motion every frame it gets all of it and the camera none; once it
stops asking the camera has the mouse back; a script's MOUSE line gives its motion once. Meanwhile the left button is A
and the right one does what the left one is bound to, in the buttons and in the table the icons are drawn from; a left
button already bound to A changes nothing else.

Why: the photo mode's stickers are placed with the pointer; a mouse that moved the camera's stick too would move the
pointer twice, and one that never let go would leave the race without its mouse camera. The left button is Y by default
and no other key is: with it as A alone, nothing opened the stickers' menu (1.9.0, 26/12/2026).

Usage: uv run pytest tests/runtime/input/test_input_pointer.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

INPUT = srccut.ROOT / "runtime/input/input.c"
SCRIPT = srccut.ROOT / "runtime/input/input_script.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { uint64_t at; int logged; int32_t x, y; char text[48]; } ScriptEv;
static int script_lock;
static void plat_mutex_lock(int *l) { ++*l; }
static void plat_mutex_unlock(int *l) { --*l; }
static void rt_log(const char *f, ...) { (void)f; }
static uint64_t now_ns = 1000000000;
static uint64_t plat_now_ns(void) { return now_ns; }
static struct { uint64_t frames; } gfx_counters;
static int captured = 1;
static int32_t mx, my;
static int ikb_captured(void) { return captured; }
static void ikb_mouse_take(int32_t *dx, int32_t *dy) { *dx = mx, *dy = my, mx = my = 0; }
static float mouse_sens_get(void) { return 2; }
static void input_mouse_stick(int32_t dx, int32_t dy, double dt, float s, int32_t out[2]) {
    (void)dt, (void)s;
    out[0] = dx, out[1] = dy;
}
enum { B_A, B_B, B_X, B_Y, B_ZL };
enum { KEY_Z = 1, KEY_MOUSE_L, KEY_MOUSE_R, KEY_COUNT, INPUT_BINDING_MAX = 4 };
typedef struct { uint8_t key, action; } Binding;
typedef struct InputMap { Binding keys[INPUT_BINDING_MAX]; int nkeys; } InputMap;
static InputMap input_map;
#include "script.inc"
#include "pointer.inc"

static void buttons(void) {
    const InputMap defaults = {{{KEY_MOUSE_L, B_Y}, {KEY_MOUSE_R, B_ZL}, {KEY_Z, B_ZL}}, 3};
    InputMap m = input_map = defaults;
    uint8_t down[KEY_COUNT] = {[KEY_MOUSE_L] = 1};
    pointer_ns = 0;   // no pointer: the bindings as they are
    input_pointer_map(&m);
    assert(!pointer_buttons(down) && down[KEY_MOUSE_L] && !memcmp(&m, &defaults, sizeof m));
    pointer_ns = now_ns;
    input_pointer_map(&m);
    assert(m.keys[0].action == B_A && m.keys[1].action == B_Y && m.keys[2].action == B_ZL);
    assert(!memcmp(&input_map, &defaults, sizeof m));   // the table in effect stays
    assert(pointer_buttons(down) == 1 << B_A && !down[KEY_MOUSE_L] && !down[KEY_MOUSE_R]);
    down[KEY_MOUSE_R] = 1;   // the right one: held as the left one, whose binding the map gives
    assert(!pointer_buttons(down) && down[KEY_MOUSE_L] && !down[KEY_MOUSE_R]);
    m = input_map = (InputMap){{{KEY_MOUSE_L, B_Y}}, 1};   // the right one not bound: it gets a row
    input_pointer_map(&m);
    assert(m.nkeys == 2 && m.keys[1].key == KEY_MOUSE_R && m.keys[1].action == B_Y);
    m = input_map = (InputMap){{{KEY_MOUSE_L, B_A}, {KEY_MOUSE_R, B_ZL}}, 2};   // already A: the right one keeps its own
    input_pointer_map(&m);
    memset(down, 1, sizeof down);
    assert(m.keys[1].action == B_ZL && pointer_buttons(down) == 1 << B_A && down[KEY_MOUSE_R]);
    pointer_ns = 0;
}

int main(void) {
    int32_t cam[2];
    float x, y;
    buttons();
    mx = 5, my = 6;
    mouse_camera(cam);
    assert(cam[0] == 5 && cam[1] == 6 && !pointer_active());   // no pointer: the camera
    gfx_counters.frames++, now_ns += 16000000;
    assert(!input_pointer_motion(&x, &y) && pointer_active());
    mx = 10, my = -4;
    mouse_camera(cam);
    assert(!cam[0] && !cam[1]);
    assert(input_pointer_motion(&x, &y) && x == 20 && y == -8);
    assert(!input_pointer_motion(&x, &y) && x == 0 && y == 0);
    captured = 0, mx = 7;   // the cursor is free (menu, another window): the motion is not the game's
    assert(!input_pointer_motion(&x, &y) && mx == 7);
    captured = 1, mx = 3, my = 0;
    gfx_counters.frames++, now_ns += 200000000;   // the game stopped asking
    mouse_camera(cam);
    assert(!pointer_active() && cam[0] == 3);
    ScriptEv e = {.at = 100, .x = 40, .y = 30};
    script_mouse(&e, 99, 1), script_mouse(&e, 100, 2), script_mouse(&e, 101, 3);
    assert(input_pointer_motion(&x, &y) && x == 40 && y == 30);
    assert(!input_pointer_motion(&x, &y));
    puts("ok");
}
"""


def test_the_mouse_is_the_pointer_while_the_game_asks(tmp_path: Path) -> None:
    script = srccut.between(SCRIPT, "static float mouse_x, mouse_y;", "static void script_apply_locked(")
    pointer = srccut.between(INPUT, "#define POINTER_KEEP_NS", "static float dead_zone = -1;")
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"script.inc": script, "pointer.inc": pointer}))
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stdout + out.stderr
