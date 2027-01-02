"""Both start screens stop the input threads before SDL_Quit (runtime/ui/shell/host/shell_host.cpp and
runtime/ui/launcher/launcher.cpp), their ends cut from the source: the wheel's force feedback thread, which closed the
same haptic device as SDL_Quit at Play (#1004, a Moza R5), and the pads' thread, which reads the gamepads it frees.

Usage: uv run pytest tests/runtime/ui/shell/host/test_shell_host_quit.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SCREENS = [ROOT / "runtime/ui/shell/host/shell_host.cpp", ROOT / "runtime/ui/launcher/launcher.cpp"]

HARNESS = r"""
#include <stddef.h>
#include <stdio.h>
static struct { void *win, *ren; } H, L;
static void SDL_DestroyWindow(void *) { puts("window"); }
static void wheel_ffb_shutdown(void) { puts("wheel"); }
static void input_pads_stop(void) { puts("pads"); }
static void SDL_Quit(void) { puts("sdl"); }
int main(void) {
#include "end.inc"
    SDL_Quit();
    (void)H, (void)L;
    return 0;
}
"""


@pytest.mark.parametrize("source", SCREENS, ids=lambda p: p.stem)
def test_no_input_thread_outlives_sdl(tmp_path: Path, source: Path) -> None:
    end = srccut.between(source, "    SDL_DestroyWindow(", "    SDL_Quit();")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"end.inc": end}, flags=("-x", "c++", "-std=c++17")))
    assert r.returncode == 0 and r.stdout.split() == ["window", "wheel", "pads", "sdl"], r.stderr
