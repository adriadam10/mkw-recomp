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
enum { NITS_SCRGB_ONE = 80, WHITE_DEFAULT = 203, PEAK_DEFAULT = 1000, PQ_RANGE = 9990, LATE_LOOKS = 10 };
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
    if (getenv("TEST_LABWC")) *white = 203 / 80.0f, *headroom = 10000 / 203.0f;
    return sys;
}
typedef int VkPhysicalDevice, VkSurfaceKHR;
static int reads, hdr10_from = 1 << 30;   // the surface lists HDR10 from that read on
static void vkGetPhysicalDeviceSurfaceFormatsKHR(int p, int s, uint32_t *n, VkSurfaceFormatKHR *out) {
    (void)p, (void)s;
    if (!out) { reads++, *n = reads >= hdr10_from ? 2 : 1; return; }
    out[0] = (VkSurfaceFormatKHR){VK_FORMAT_B8G8R8A8_UNORM, VK_COLOR_SPACE_SRGB_NONLINEAR_KHR};
    if (*n > 1) out[1] = (VkSurfaceFormatKHR){VK_FORMAT_A2B10G10R10_UNORM_PACK32, VK_COLOR_SPACE_HDR10_ST2084_EXT};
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
    if (getenv("TEST_LATE")) {   // 30 s of presents at 60 a second
        hdr10_from = atoi(getenv("TEST_LATE"));
        int at = -1;
        for (int i = 0; i < 1800 && at < 0; i++)
            if (gfx_hdr_late(1, 1, 5000000000ull + (uint64_t)i * 16666667)) at = i / 60;
        printf("late at %d s, %d reads\n", at, reads);
        return 0;
    }
    printf("%d format %d white %u peak %u\n", found, out.format, g_white, g_peak);
    return 0;
}
"""


@pytest.fixture(scope="module")
def pick(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static const VkSurfaceFormatKHR *hdr10_format(")
    cut += "static int g_late;\n" + srccut.function(SOURCE, "int gfx_hdr_pick(")
    cut += srccut.function(SOURCE, "int gfx_hdr_late(")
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


def test_pqs_whole_range_is_no_displays_peak(pick: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_LABWC", "1")
    r = srccut.run(pick, "auto", "1", "64")
    assert r.stdout.splitlines()[-1] == "1 format 64 white 203 peak 1000", r.stderr  # #1240


def test_sdr_says_what_sdl_read_and_what_the_surface_has(pick: Path) -> None:
    r = srccut.run(pick, "auto", "0", "64")
    assert "not in HDR (SDL: white 1.00, headroom 1.00; an HDR10 format among 2)" in r.stdout  # #1240
    assert "no HDR10 format among 1" in srccut.run(pick, "auto", "0").stdout


@pytest.mark.parametrize(
    ("args", "first", "says"),
    [
        (("auto", "-1"), 3, "late at 3 s, 3 reads"),  # #1240: no HDR10 format until the window is on its output
        (("auto", "1"), 99, "late at -1 s, 10 reads"),  # a display in HDR whose driver has none: given up
        (("auto", "0"), 1, "late at -1 s, 0 reads"),  # an SDR display is not asked again
        (("off", "1"), 1, "late at -1 s, 0 reads"),
        (("auto", "1", "64"), 1, "late at -1 s, 0 reads"),  # HDR10 at once
    ],
)
def test_an_hdr10_format_that_comes_late(
    pick: Path, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...], first: int, says: str
) -> None:
    monkeypatch.setenv("TEST_LATE", str(first))
    assert srccut.run(pick, *args).stdout.splitlines()[-1] == says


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


def test_hdr_settings_follow_the_loaded_shaders(tmp_path: Path) -> None:
    """Launcher reads do not latch the choice. Once loaded, peak, white and mapper agree until restart."""
    cut = srccut.between(SOURCE, "static int renodx;", "// MKW_HDR_SYSTEM:")
    cut += srccut.function(SOURCE, "int gfx_hdr_output(") + srccut.function(SOURCE, "float gfx_hdr_headroom(")
    harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { PEAK_DEFAULT = 1000, WHITE_DEFAULT = 203, PLAT_ONCE_INIT = 0 };
typedef int PlatOnce;
static void plat_once(PlatOnce *once, void (*f)(void *), void *p) { if (!*once) *once = 1, f(p); }
static int g_on;
static uint32_t g_peak = 1200, g_white = 400;
static const char *mode = "vanilla", *peak = "1500", *white = "300", *system_nits = "";
static const char *cfg_value(const char *k) {
    if (!strcmp(k, "MKW_HDR_TONEMAP")) return mode;
    if (!strcmp(k, "MKW_HDR_PEAK")) return peak;
    if (!strcmp(k, "MKW_HDR_WHITE")) return white;
    assert(!strcmp(k, "MKW_HDR_SYSTEM"));
    return system_nits;
}
#define rt_log(...) ((void)0)
#define rt_knob(k, def) 0
#define RT_KNOB_ON(x) (x)
static void remember_system(void) {}
#include "nits.inc"
int main(int argc, char **argv) {
    uint16_t p, w;
    assert(!gfx_hdr_output(&p, &w));  // start screen, still on vanilla
    if (argc == 1) {
        mode = "psychov";
        assert(gfx_hdr_headroom() == 5);  // before swapchain, no saved display
        mode = "vanilla"; white = "500"; peak = "900";
        g_on = 1;
        assert(gfx_hdr_renodx() && gfx_hdr_headroom() == 5);
        assert(gfx_hdr_output(&p, &w) && p == 1500 && w == 300);
    } else if (!strcmp(argv[1], "auto")) {
        mode = "psychov"; white = "auto";
        assert(!gfx_hdr_headroom());
        system_nits = "1200/400";
        assert(gfx_hdr_headroom() == 3.75f);
        g_on = 1; g_white = 250;
        assert(gfx_hdr_output(&p, &w) && p == 1500 && w == 250);
    } else {
        assert(!gfx_hdr_renodx());
        mode = "psychov"; g_on = 1;
        assert(gfx_hdr_output(&p, &w) && p == 1200 && w == 400);
    }
}
"""
    exe = srccut.build(tmp_path, harness, {"nits.inc": cut})
    for args in [(), ("auto",), ("vanilla",)]:
        assert srccut.run(exe, *args).returncode == 0


def test_hdr_metadata_has_no_measurement_of_frame_average(tmp_path: Path) -> None:
    """Keep the peak when paper white changes. Use the active SDL driver to select the fallback."""
    cut = srccut.function(SOURCE.with_name("gfx_window_sdl.c"), "int wsys_hdr_needs_max_fall(")
    cut += srccut.function(SOURCE, "void gfx_hdr_metadata(")
    harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int VkSwapchainKHR;
typedef struct { int device, has_hdr_metadata; } VkCtx;
typedef struct { float x, y; } VkXYColorEXT;
typedef struct {
    int sType;
    VkXYColorEXT displayPrimaryRed, displayPrimaryGreen, displayPrimaryBlue, whitePoint;
    float maxLuminance, minLuminance, maxContentLightLevel, maxFrameAverageLightLevel;
} VkHdrMetadataEXT;
enum { VK_STRUCTURE_TYPE_HDR_METADATA_EXT = 1 };
static VkCtx ctx = {3, 1};
static VkCtx *vk_ctx(void) { return &ctx; }
static int g_on, available, calls, fallback;
static const char *driver, *gamescope;
static const char *SDL_GetCurrentVideoDriver(void) { return driver; }
static const char *SDL_getenv(const char *key) {
    assert(!strcmp(key, "GAMESCOPE_WAYLAND_DISPLAY"));
    return gamescope;
}
static uint32_t peak = 1500, white = 300;
static void effective(uint32_t *p, uint32_t *w) { *p = peak; *w = white; }
static void capture(int dev, uint32_t count, const VkSwapchainKHR *sc, const VkHdrMetadataEXT *m) {
    assert(dev == 3 && count == 1 && *sc == 7);
    assert(m->maxLuminance == peak && m->maxContentLightLevel == peak);
    assert(m->whitePoint.x == .3127f && m->whitePoint.y == .3290f);
    assert(m->maxFrameAverageLightLevel == (fallback ? (float)peak : 0.0f));
    calls++;
}
typedef void (*PFN_vkSetHdrMetadataEXT)(int, uint32_t, const VkSwapchainKHR *, const VkHdrMetadataEXT *);
static PFN_vkSetHdrMetadataEXT vkGetDeviceProcAddr(int dev, const char *name) {
    assert(dev == 3 && !strcmp(name, "vkSetHdrMetadataEXT"));
    return available ? capture : NULL;
}
#include "metadata.inc"
int main(void) {
    available = 1;
    gfx_hdr_metadata(7);  // SDR
    g_on = 1; ctx.has_hdr_metadata = 0;
    gfx_hdr_metadata(7);
    ctx.has_hdr_metadata = 1; available = 0;
    gfx_hdr_metadata(7);
    assert(!calls);
    available = 1;
    driver = "windows";
    gfx_hdr_metadata(7);
    white = 203;
    gfx_hdr_metadata(7);
    driver = "x11";
    gfx_hdr_metadata(7);
    gamescope = "gamescope-0"; fallback = 1;
    gfx_hdr_metadata(7);
    white = 300;
    gfx_hdr_metadata(7);
    driver = "wayland"; gamescope = NULL; peak = 800;
    gfx_hdr_metadata(7);
    assert(calls == 6);
}
"""
    exe = srccut.build(tmp_path, harness, {"metadata.inc": cut})
    assert srccut.run(exe).returncode == 0
