"""Whether the start screen offers HDR (runtime/gfx/nvn/host/gfx_hdr.c gfx_hdr_expected), cut from the source with the
window system's answer stood in:

- the start screen has no swapchain, so it asks its window's display, as the game will at Play (72246f53, #947: the
  menu's HDR rows stayed greyed out); MKW_HDR=off says no without asking.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_hdr.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_hdr.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *hdr_cfg = "auto";
static const char *cfg_value(const char *k) { (void)k; return hdr_cfg; }
static int display_hdr, asked;
enum { VK_ST_OFF, VK_ST_SBS, VK_ST_LEIA };
static int stereo;
static int vk_st_mode(void) { return stereo; }
static int wsys_hdr_of(void *w, float *white, float *headroom) {
    (void)w, asked++;
    *white = 203, *headroom = 4;
    return display_hdr;
}

#include "hdr.inc"

int main(int argc, char **argv) {   // MKW_HDR DISPLAY_HDR STEREO
    hdr_cfg = argv[1], display_hdr = atoi(argv[2]), stereo = atoi(argv[3]);
    int e = gfx_hdr_expected((void *)1);
    printf("%d %d\n", e, asked);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static const char *setting(") + srccut.function(SOURCE, "int gfx_hdr_expected(")
    return srccut.build(tmp_path_factory.mktemp("hdr"), HARNESS, {"hdr.inc": cut})


@pytest.mark.parametrize(
    ("cfg", "display", "says"), [("auto", 1, "1 1"), ("auto", 0, "0 1"), ("on", 1, "1 1"), ("off", 1, "0 0")]
)
def test_the_start_screen_asks_its_display(exe: Path, cfg: str, display: int, says: str) -> None:
    r = srccut.run(exe, cfg, str(display), "0")
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr  # 72246f53, #947


@pytest.mark.parametrize(("stereo", "says"), [(1, "1 1"), (2, "0 0")])
def test_a_3d_display_gets_sdr(exe: Path, stereo: int, says: str) -> None:
    r = srccut.run(exe, "auto", "1", str(stereo))  # side by side keeps HDR, the LeiaSR weaver takes 8-bit pictures
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr
