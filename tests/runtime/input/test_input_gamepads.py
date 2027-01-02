"""input_gamepads_init of runtime/input/input.c, the one place the program starts SDL's gamepads: RenHDrum's hints come
before the subsystem (SDL reads SDL_JOYSTICK_RAWINPUT in its first joystick scan; set later, an Xbox pad keeps 2 motors
and its triggers stay silent), at every start, since SDL_Quit forgets them between the start screen and the game.

Usage: uv run pytest tests/runtime/input/test_input_gamepads.py
"""

from __future__ import annotations

import re
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input.c"

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define SDL_INIT_GAMEPAD 0x2000u
static int hints, late, refuse;
static void renhdrum_sdl_hints(void) { hints++; }
static bool SDL_InitSubSystem(uint32_t f) { assert(f == SDL_INIT_GAMEPAD); late += !hints; hints = 0; return !refuse; }
#include "init.inc"

int main(void) {
    assert(input_gamepads_init() == 1);
    assert(input_gamepads_init() == 1);   // after an SDL_Quit: the hints again
    refuse = 1;
    assert(input_gamepads_init() == 0);
    assert(!late);
    puts("ok");
    return 0;
}
"""


def test_hints_before_every_start(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"init.inc": srccut.function(SOURCE, "int input_gamepads_init(")})
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_no_other_place_starts_the_gamepads() -> None:
    start = re.compile(r"SDL_Init(?:SubSystem)?\s*\([^)]*SDL_INIT_(?:GAMEPAD|JOYSTICK)")
    found = [
        f"{p.relative_to(ROOT).as_posix()}"
        for p in sorted((ROOT / "runtime").rglob("*"))
        if p.suffix in (".c", ".cpp", ".h")
        for _ in start.findall(p.read_text(encoding="utf-8", errors="replace"))
    ]
    assert found == ["runtime/input/input.c"]
