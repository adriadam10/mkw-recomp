"""Where the two pictures of stereoscopic 3D go in the window (runtime/gfx/nvn/host/gfx_eyes.c, the whole file):

- side by side and over-under halve the window; "full" keeps each eye's own shape, the others let the display stretch it
- a lenticular display's two pictures each have the window's size, side by side in an image twice as wide
- swapped eyes trade places; neighbouring rectangles keep touching; the mouse is at the same place in either half

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_eyes.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

HOST = Path(__file__).resolve().parents[5] / "runtime/gfx/nvn/host"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "eyes.inc"

int main(int argc, char **argv) {
    (void)argc;
    int mode = atoi(argv[2]);
    if (!strcmp(argv[1], "layout")) {   // layout MODE W H SWAP
        GfxEyes e;
        gfx_eyes_layout(mode, atoi(argv[3]), atoi(argv[4]), atoi(argv[5]), &e);
        printf("%d %dx%d %dx%d", e.n, e.vw, e.vh, e.tw, e.th);
        for (int i = 0; i < 2; i++) printf(" %d,%d,%d,%d", e.area[i][0], e.area[i][1], e.area[i][2], e.area[i][3]);
        printf("\n");
    }
    if (!strcmp(argv[1], "touch")) {   // touch MODE W H: the window cut in two at every column, in each eye
        GfxEyes e;
        int w = atoi(argv[3]), h = atoi(argv[4]), gaps = 0;
        gfx_eyes_layout(mode, w, h, 0, &e);
        for (int eye = 0; eye < e.n; eye++)
            for (int x = 2; x < e.vw - 2; x++) {
                int l[4] = {0, 0, x, e.vh}, r[4] = {x, 0, e.vw - x, e.vh}, a[4], b[4];
                gfx_eyes_rect(&e, eye, l, a), gfx_eyes_rect(&e, eye, r, b);
                gaps += a[0] + a[2] != b[0] || a[0] != e.area[eye][0] || b[0] + b[2] != e.area[eye][0] + e.area[eye][2] ||
                        a[1] != e.area[eye][1] || a[3] != e.area[eye][3];
            }
        printf("%d\n", gaps);
    }
    if (!strcmp(argv[1], "point")) {   // point MODE X Y
        float x = (float)atof(argv[3]), y = (float)atof(argv[4]);
        gfx_eyes_point(mode, &x, &y);
        printf("%.3f %.3f\n", x, y);
    }
    return 0;
}
"""

ONE, SBS, SBS_FULL, OU, OU_FULL, WEAVE = range(6)


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    head = (HOST / "gfx_eyes.h").read_text(encoding="utf-8").replace("#pragma once", "")
    body = (HOST / "gfx_eyes.c").read_text(encoding="utf-8").replace('#include "gfx_eyes.h"', "")
    return srccut.build(tmp_path_factory.mktemp("eyes"), HARNESS, {"eyes.inc": head + body})


def out(exe: Path, *args: object) -> str:
    r = srccut.run(exe, *[str(a) for a in args])
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.parametrize(
    ("mode", "size", "swap", "says"),
    [
        (ONE, (1920, 1080), 0, "1 1920x1080 1920x1080 0,0,1920,1080 0,0,1920,1080"),
        (SBS, (3840, 2160), 0, "2 3840x2160 3840x2160 0,0,1920,2160 1920,0,1920,2160"),
        (SBS_FULL, (7680, 2160), 0, "2 3840x2160 7680x2160 0,0,3840,2160 3840,0,3840,2160"),
        (OU, (3840, 2160), 0, "2 3840x2160 3840x2160 0,0,3840,1080 0,1080,3840,1080"),
        (OU_FULL, (1920, 2160), 0, "2 1920x1080 1920x2160 0,0,1920,1080 0,1080,1920,1080"),
        (WEAVE, (3840, 2160), 0, "2 3840x2160 7680x2160 0,0,3840,2160 3840,0,3840,2160"),
        (SBS, (3840, 2160), 1, "2 3840x2160 3840x2160 1920,0,1920,2160 0,0,1920,2160"),
        (SBS, (1281, 720), 0, "2 1281x720 1281x720 0,0,640,720 641,0,640,720"),  # an odd width: a column left over
        (SBS, (1, 1), 0, "1 1x1 1x1 0,0,1,1 0,0,1,1"),
    ],
)
def test_layout(exe: Path, mode: int, size: tuple[int, int], swap: int, says: str) -> None:
    assert out(exe, "layout", mode, *size, swap) == says


@pytest.mark.parametrize("mode", [SBS, SBS_FULL, OU, OU_FULL, WEAVE])
def test_neighbours_touch_and_fill_the_eyes_part(exe: Path, mode: int) -> None:
    assert out(exe, "touch", mode, 1366, 768) == "0"


@pytest.mark.parametrize(
    ("mode", "at", "says"),
    [
        (ONE, (0.75, 0.75), "0.750 0.750"),
        (WEAVE, (0.75, 0.75), "0.750 0.750"),
        (SBS, (0.25, 0.75), "0.500 0.750"),
        (SBS, (0.75, 0.75), "0.500 0.750"),
        (OU_FULL, (0.75, 0.625), "0.750 0.250"),
        (SBS, (-0.1, 0.5), "-0.100 0.500"),  # outside the window
    ],
)
def test_mouse(exe: Path, mode: int, at: tuple[float, float], says: str) -> None:
    assert out(exe, "point", mode, *at) == says
