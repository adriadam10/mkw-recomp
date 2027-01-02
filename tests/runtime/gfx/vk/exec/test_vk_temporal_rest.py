"""When the temporal upscaler rests (runtime/gfx/vk/exec/vk_temporal.c rest_next), cut from the real source: after 60 frames in a row with several views and no upscale (a 2-player race) the draws are recorded as with it off, and any other frame ends it; MKW_TEMPORAL_REST=0 keeps it running.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_temporal_rest.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_temporal.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>

enum { VK_TMP_OFF, VK_TMP_FSR4 = 3 };
static struct { int engine, rest; } T = {VK_TMP_FSR4, 0};
static int knob;
static int rt_ab(void) { return 0; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return knob; }

#include "rest.inc"

static void frames(const char *what, int n, int views, int upscaled) {
    for (int i = 0; i < n; i++) T.rest = rest_next(views, upscaled);
    printf("%s %d\n", what, engine_now() != VK_TMP_OFF);
}

int main(int argc, char **argv) {
    knob = argc > 1 ? atoi(argv[1]) : 1;
    frames("one player", 100, 1, 1);
    frames("two views, 59 frames", 59, 2, 0);
    frames("two views, 60 frames", 1, 2, 0);
    frames("a menu", 1, 0, 0);
    frames("two views again", 59, 2, 0);
    frames("still", 1000, 2, 0);
    frames("an upscale", 1, 2, 1);
    frames("four views, one upscale each", 100, 4, 1);
    frames("one view, no upscale", 100, 1, 0);
    T.engine = VK_TMP_OFF;
    frames("upscaler off", 1, 1, 0);
    return 0;
}
"""


@pytest.mark.parametrize("knob", ["1", "0"])
def test_rests_only_in_a_two_player_race(tmp_path: Path, knob: str) -> None:
    cut = srccut.between(SOURCE, "#define REST_AFTER", "// Where the upscaler begins in a submission")
    exe = srccut.build(tmp_path, HARNESS, {"rest.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    out = srccut.output(exe, knob)
    rests = "0" if knob == "1" else "1"
    assert out.splitlines() == [
        "one player 1",
        "two views, 59 frames 1",
        f"two views, 60 frames {rests}",
        "a menu 1",
        "two views again 1",
        f"still {rests}",
        "an upscale 1",
        "four views, one upscale each 1",
        "one view, no upscale 1",
        "upscaler off 0",
    ]
