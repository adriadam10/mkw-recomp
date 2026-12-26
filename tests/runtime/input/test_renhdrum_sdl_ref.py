"""hos_sdl_init of runtime/input/renhdrum_host_win.c, cut from the real source against SDL's 8-bit reference count: the
bridge asks for SDL's audio every 5 s while a wired DualSense shows no audio device, and at the 256th reference SDL took
the subsystem for closed and started it over, which freed the game's output stream (no sound after ~21 minutes).

Usage: uv run pytest tests/runtime/input/test_renhdrum_sdl_ref.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/renhdrum_host_win.c"

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

static uint8_t refs = 1;   // the game's own output holds one
static int restarts, refuse;
static bool SDL_InitSubSystem(uint32_t flags) {
    (void)flags;
    if (refuse) return false;
    if (!refs) restarts++;
    refs++;
    return true;
}
#include "init.inc"

int main(void) {
    refuse = 1;
    assert(hos_sdl_init(0x10) == -1);   // a refusal holds nothing: asked again
    refuse = 0;
    for (int i = 0; i < 1000; i++) assert(hos_sdl_init(0x10) == 0);
    assert(refs == 2 && !restarts);
    puts("ok");
    return 0;
}
"""


def test_one_reference_for_the_run(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"init.inc": srccut.function(SOURCE, "int hos_sdl_init(")})
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
