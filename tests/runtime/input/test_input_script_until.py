"""A press script's "until <node>" (runtime/input/input_script.c, MKW_INPUT_SCRIPT), cut from the real source: the hold ends
when that phase starts, one that has not begun never does, and other lines keep theirs.

Usage: uv run pytest tests/runtime/input/test_input_script_until.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = srccut.ROOT / "runtime/input/input_script.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define INPUT_MAX_PLAYERS 8
#define TOUCH_PANEL_W 1920
#define TOUCH_PANEL_H 1080
enum { B_A, B_B, B_X, B_Y, B_STICK_L, B_STICK_R, B_L, B_R, B_ZL, B_ZR, B_PLUS, B_MINUS, B_LEFT, B_UP, B_RIGHT, B_DOWN };
#define rt_log(...) (printf(__VA_ARGS__), putchar('\n'))
#define rt_fatal(...) abort()
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint64_t tick;
static uint64_t frame_step_ticks(void) { return tick; }
#include "script.inc"
static void script_load(void) {}
#include "add.inc"

int main(int argc, char **argv) {
    script_state = 1;
    for (int i = 1; i < argc; i++) {
        char line[128];
        ScriptEv e;
        snprintf(line, sizeof line, "%s", argv[i]);
        if (script_parse(line, i, &e) > 0) script_add(&e);
    }
    tick = 99, input_script_phase("IntoRace2");
    tick = 1099, input_script_phase("GrandprixEndMovie");
    for (int i = 0; i < script_n; i++) printf("%d+%d ", (int)script_ev[i].at, (int)script_ev[i].hold);
}
"""


def test_a_hold_ends_at_its_phase(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cuts = {
        "script.inc": text[text.index("#define PULSE_TICKS"):text.index("static void script_add(")],
        "add.inc": srccut.function(SOURCE, "static void script_add("),
    }
    cuts["script.inc"] = "static void script_load(void);\n" + cuts["script.inc"]
    exe = srccut.build(tmp_path, HARNESS, cuts, flags=("-std=gnu11", "-w"))
    lines = ["IntoRace2+800 A 4320000 90 until GrandprixEndMovie", "IntoRace2+120 A 6", "IntoRace2+800 A 4320000 90",
             "2000 B 6 until GrandprixEndMovie", "GrandprixEndMovie+10 A 6"]  # fmt: skip
    assert srccut.run(exe, *lines).stdout.split() == ["900+200", "220+6", "900+4320000", "2000+0", "1110+6"]
    assert "until needs a phase" in srccut.run(exe, "10 A 6 until ").stdout
