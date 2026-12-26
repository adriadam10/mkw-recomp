"""HDR10 or SDR (runtime/gfx/nvn/host/gfx_hdr.c gfx_hdr_expected and gfx_hdr_pick), cut from the source with the window
system's answer stood in:

- the start screen has no swapchain, so it asks its window's display, as the game will at Play (72246f53, #947: the
  menu's HDR rows stayed greyed out); MKW_HDR=off says no without asking.
- the swapchain takes an HDR10 format of the surface unless the display is not in HDR or MKW_HDR is off, A2B10G10R10
  before A2R10G10B10. Not in HDR, the log says what SDL read and whether the surface had an HDR10 format, which tells a
  compositor that calls the window SDR (labwc, #1240) from an SDR display; the numbers do not become the game's white.
- SDR while the picture goes to a VR headset too, which takes the window's picture as it is.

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
static int wsys_hdr_of(void *w, float *white, float *headroom) {
    (void)w, asked++;
    *white = 203, *headroom = 4;
    return display_hdr;
}

#include "hdr.inc"

int main(int argc, char **argv) {   // MKW_HDR DISPLAY_HDR
    hdr_cfg = argv[1], display_hdr = atoi(argv[2]);
    int e = gfx_hdr_expected((void *)1);
    printf("%d %d\n", e, asked);
    (void)argc;
    return 0;
}
"""


PICK = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { VK_COLOR_SPACE_SRGB_NONLINEAR_KHR = 0, VK_COLOR_SPACE_HDR10_ST2084_EXT = 9 };
enum { VK_FORMAT_B8G8R8A8_UNORM = 44, VK_FORMAT_A2R10G10B10_UNORM_PACK32 = 58, VK_FORMAT_A2B10G10R10_UNORM_PACK32 = 64 };
enum { NITS_SCRGB_ONE = 80, WHITE_DEFAULT = 203, PEAK_DEFAULT = 1000 };
typedef struct { int format, colorSpace; } VkSurfaceFormatKHR;
typedef struct { int has_colorspace; } VkCtx;
static VkCtx ctx = {1};
static VkCtx *vk_ctx(void) { return &ctx; }
static volatile int32_t g_on;
static volatile uint32_t g_peak, g_white;
static char g_cfg[8];
static const char *hdr_cfg;
static const char *cfg_value(const char *k) { (void)k; return hdr_cfg; }
static void remember_system(void) {}
static int vr_on(void) { return getenv("TEST_VR") != NULL; }
static int sys;
static int wsys_hdr(float *white, float *headroom) {
    *white = sys < 0 ? 0 : sys ? 2.5f : 1, *headroom = sys < 0 ? 0 : sys ? 4 : 1;
    return sys;
}
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f);
    vprintf(f, a);
    va_end(a);
    puts("");
}
#include "pick.inc"
int main(int argc, char **argv) {   // MKW_HDR DISPLAY_HDR FORMAT...  (each HDR10; an SDR one goes first)
    VkSurfaceFormatKHR f[8] = {{VK_FORMAT_B8G8R8A8_UNORM, VK_COLOR_SPACE_SRGB_NONLINEAR_KHR}}, out = f[0];
    uint32_t n = 1;
    hdr_cfg = argv[1], sys = atoi(argv[2]);
    for (int i = 3; i < argc; i++) f[n++] = (VkSurfaceFormatKHR){atoi(argv[i]), VK_COLOR_SPACE_HDR10_ST2084_EXT};
    int found = gfx_hdr_pick(f, n, &out);
    printf("%d format %d white %u peak %u\n", found, out.format, g_white, g_peak);
    return 0;
}
"""


@pytest.fixture(scope="module")
def pick(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static const VkSurfaceFormatKHR *hdr10_format(") + srccut.function(
        SOURCE, "int gfx_hdr_pick("
    )
    return srccut.build(tmp_path_factory.mktemp("pick"), PICK, {"pick.inc": cut})


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("auto", "1", "58", "64"), "1 format 64 white 200 peak 800"),
        (("auto", "-1", "58"), "1 format 58 white 203 peak 1000"),
        (("auto", "0", "64"), "0 format 44 white 203 peak 1000"),
        (("off", "1", "64"), "0 format 44 white 200 peak 800"),
        (("auto", "1"), "0 format 44 white 200 peak 800"),
    ],
)
def test_the_swapchains_format(pick: Path, args: tuple[str, ...], says: str) -> None:
    r = srccut.run(pick, *args)
    assert r.stdout.splitlines()[-1] == says, r.stderr


def test_sdr_says_what_sdl_read_and_what_the_surface_has(pick: Path) -> None:
    r = srccut.run(pick, "auto", "0", "64")
    assert "not in HDR (SDL: white 1.00, headroom 1.00; an HDR10 format among 2)" in r.stdout  # #1240
    assert "no HDR10 format among 1" in srccut.run(pick, "auto", "0").stdout


def test_sdr_with_a_vr_headset(pick: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_VR", "1")
    r = srccut.run(pick, "auto", "1", "64")
    assert r.stdout.splitlines()[-1].startswith("0 format 44") and "VR headset" in r.stdout


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "int gfx_hdr_expected(")
    return srccut.build(tmp_path_factory.mktemp("hdr"), HARNESS, {"hdr.inc": cut})


@pytest.mark.parametrize(
    ("cfg", "display", "says"), [("auto", 1, "1 1"), ("auto", 0, "0 1"), ("on", 1, "1 1"), ("off", 1, "0 0")]
)
def test_the_start_screen_asks_its_display(exe: Path, cfg: str, display: int, says: str) -> None:
    r = srccut.run(exe, cfg, str(display))
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr  # 72246f53, #947
