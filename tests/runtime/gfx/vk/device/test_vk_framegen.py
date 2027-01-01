"""Compile the production frame-generation rate selector with display/game stubs, without Vulkan or game files.

Why: a 120 fps output target must adapt between 60x2 and 30x4, respect display, swapchain and vendor-provider
limits, retain the full native fallback, and preserve the existing automatic modes, movie bypass and refresh warning.
Images that did not fit in the GPU's memory are tried again every 10 s, without stopping the GPU, and the menu says so
meanwhile (they waited for the size to change: off for the whole session on a 1050 Ti, 15/11/2026).
With a free frame rate (MKW_FPS over 60) held at a number, the factor comes from that number, or from the images' real
length where the PC does not hold it; none with the monitor's rate or unlimited, which leave no room for made frames.
Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_framegen.py (or uv run --with ziglang pytest tests/test_framegen.py without a C compiler).
"""

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SRC = ROOT / "runtime/gfx/vk/device/vk_framegen.c"

STUBS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define VK_FG_MAX 4
enum { VK_TMP_OFF, VK_TMP_DLSS, VK_TMP_FSR3, VK_TMP_FSR4, VK_TMP_XESS };
static const char *setting;
static const char *engine;
static int temporal, ffx_available, ngx_generated;
static int iv, room, variable, movie, turbo;
static double hz;
#include "fg_fit.h"
static struct {
    uint64_t interval, asked, frames, made_total, fit_made;
    int auto_m, fit_idle, nomem_w;
    FgFit fit;
    double gen_ms;
} F;
static void rt_log(const char *fmt, ...) { (void)fmt; }
static int frame_present_interval(void) { return iv; }
static double vk_present_refresh_hz(void) { return hz; }
static int vk_present_ahead_max(void) { return room; }
static int cfg_bool(const char *key) { (void)key; return variable; }
static const char *cfg_value(const char *key) {
    return !strcmp(key, "MKW_FG_ENGINE") ? engine : setting;
}
static int vk_tmp_engine(void) { return temporal; }
static int vk_tmp_ffx_load(void) { return ffx_available; }
static int vk_tmp_ngx_fg_max(void) { return ngx_generated; }
static int turbo_speed(void) { return turbo; }
static int ov_movie_playing(void) { return movie; }
static int vk_st_mode(void) { return getenv("TEST_STEREO") != NULL; }
static int vr_on(void) { return getenv("TEST_VR") != NULL; }
// the selector's measuring gates (MKW_FG_BENCH, MKW_FG_AB=ab), at their defaults: bench on, no A/B
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode))
static int rt_ab(void) { return 0; }
static int rt_knob(const char *name, const char *def) { (void)name; return atoi(def); }
static const char *cfg_get(const char *key) { (void)key; return NULL; }
static int frame_logic_hz(void) { return 60; }
static int number(const char *k) { return getenv(k) ? atoi(getenv(k)) : 0; }
static int frame_fps_free(void) { return getenv("TEST_CAP") != NULL; }   // 0: the monitor's rate, unlimited
static int frame_fps_cap(void) { return number("TEST_CAP"); }
static int frame_free(void) { return frame_fps_free(); }
uint64_t gfx_free_period_ns(void);
uint64_t gfx_free_period_ns(void) { return (uint64_t)(1e9 / (frame_fps_cap() ? frame_fps_cap() : 480)); }
int vk_fg_wanted(void);
"""

MAIN = r"""
int main(int argc, char **argv) {
    if (argc != 14) return 2;
    int level = atoi(argv[12]), late = atoi(argv[13]);
    setting = argv[1]; iv = atoi(argv[2]); hz = atof(argv[3]); room = atoi(argv[4]);
    variable = atoi(argv[5]); movie = atoi(argv[6]); turbo = atoi(argv[7]);
    engine = argv[8]; temporal = atoi(argv[9]); ffx_available = atoi(argv[10]); ngx_generated = atoi(argv[11]);
    (void)vk_tmp_ffx_load();
    F.frames = 1; F.asked = (uint64_t)(game_ticks() * (1e9 / 60.0)) + 1;
    F.interval = late ? F.asked * 3 / 2 : F.asked;   // measured: a game slowed below the rate it asks for
    if (number("TEST_IMAGE_US")) F.interval = (uint64_t)number("TEST_IMAGE_US") * 1000;
    fit_frame(0);
    if (level < 0) {   // 60 game frames of 50 ms at 30 fps, the generation making its frames (-1) or none (-2)
        F.fit.level = FG_FIT_FULL, F.gen_ms = level == -1 ? 8 : 0;
        int off = 0;
        for (int i = 0; i < 60; i++) {
            fit_frame(50000000);
            off |= F.fit.level == FG_FIT_OFF;
            F.made_total += level == -1 && F.fit.level != FG_FIT_OFF;
        }
        printf("%d\n", off);
        return 0;
    }
    if (number("TEST_SHOWN")) return printf("%.2f\n", shown_frame_s() * 1000), 0;
    if (number("TEST_CAN_SHOW")) return printf("%d\n", vk_fg_can_show()), 0;
    F.fit.level = level;
    int fallback;
    int selected = mult_choice(&fallback);
    printf("%d %d %d %d %d\n", selected, fallback, vk_fg_uneven(), provider_made(1, 3), provider_made(0, 3));
    return 0;
}
"""


@pytest.fixture(scope="module")
def selector(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    command = [cc] if cc else []
    if not command:
        zig = shutil.which("zig")
        spec = importlib.util.find_spec("ziglang")
        if not zig and spec and spec.origin:
            zig = str(Path(spec.origin).parent / ("zig.exe" if os.name == "nt" else "zig"))
        if not zig:
            pytest.skip("no C compiler (use uv run --with ziglang pytest tests/test_framegen.py)")
        command = [zig, "cc"]
    src = SRC.read_text(encoding="utf-8")
    first, last = "static int game_ticks(void)", "// MKW_FG_DUMP="
    assert first in src and last in src, "frame-generation selector moved: update this harness"
    d = tmp_path_factory.mktemp("framegen")
    c = d / "selector.c"
    c.write_text(STUBS + src[src.index(first) : src.index(last)] + MAIN, encoding="utf-8")
    exe = d / "selector.exe"
    libm = [] if os.name == "nt" else ["-lm"]
    subprocess.run(
        [
            *command,
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-D_CRT_SECURE_NO_WARNINGS",  # the UCRT deprecates getenv (Windows CI)
            str(c),
            str(SRC.with_name("fg_fit.c")),
            "-I",
            str(SRC.parent),
            "-o",
            str(exe),
            *libm,
        ],
        check=True,
    )
    return exe


@pytest.mark.parametrize(
    ("mode", "iv", "hz", "room", "vrr", "movie", "turbo", "engine", "temporal", "ffx", "ngx", "expected"),
    [
        ("120", 1, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 2, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 0)),
        ("120", 1, 240, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),  # target stays 120 faster
        ("120", 2, 240, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 0)),
        ("120", 1, 119.88, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 2, 119.88, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 0)),
        ("120", 1, 60, 4, 0, 0, 1, "flow", 0, 0, 0, (1, 1, 0)),  # a 60 Hz panel cannot show more
        ("120", 2, 59.94, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 1, 144, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 1)),
        ("120", 1, 144, 4, 1, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 2, 120, 2, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),  # two swapchain slots
        ("120", 2, 120, 1, 0, 0, 1, "flow", 0, 0, 0, (1, 1, 0)),
        ("120", 3, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 1)),  # 4x: 20 -> 80
        ("120", 4, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 0)),  # 15 -> 60
        ("120", 1, 0, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),  # unknown display rate
        ("120", 0, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 1, 120, 4, 0, 1, 1, "flow", 0, 0, 0, (0, 0, 0)),
        ("120", 1, 120, 4, 0, 0, 2, "flow", 0, 0, 0, (0, 0, 0)),
        ("off", 1, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (0, 0, 0)),
        ("off", 1, 120, 4, 0, 0, 1, "fsr3", 1, 0, 0, (0, 0, 0)),
        ("120", 1, 120, 4, 0, 1, 1, "fsr3", 1, 0, 0, (0, 0, 0)),
        ("120", 1, 120, 4, 0, 0, 2, "dlss", 2, 0, 3, (0, 0, 0)),
        ("auto", 1, 240, 4, 0, 0, 1, "flow", 0, 0, 0, (4, 4, 0)),
        ("auto", 2, 60, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("auto", 1, 75, 4, 0, 0, 1, "flow", 0, 0, 0, (1, 1, 0)),
        ("auto", 1, 144, 4, 1, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("2", 1, 120, 4, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("3", 2, 60, 4, 0, 0, 1, "flow", 0, 0, 0, (3, 3, 1)),
        ("4", 2, 120, 2, 0, 0, 1, "flow", 0, 0, 0, (2, 2, 0)),
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 2, 1, 0, (2, 4, 0)),  # one generated frame
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 2, 0, 0, (2, 4, 0)),  # evaluate failure: native fallback
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 0, 1, 0, (4, 4, 0)),  # no temporal inputs: native
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 1, 0, 0, (2, 4, 0)),  # DLSS SR + FSR FG
        ("auto", 2, 90, 4, 0, 0, 1, "fsr3", 2, 1, 0, (1, 3, 0)),  # capped 2x would judder
        ("auto", 2, 90, 4, 0, 0, 1, "flow", 0, 0, 0, (3, 3, 0)),  # native 3x still fits
        ("auto", 2, 90, 4, 1, 0, 1, "fsr3", 1, 0, 0, (2, 3, 0)),  # VRR cap
        ("3", 2, 90, 4, 0, 0, 1, "fsr3", 2, 1, 0, (2, 3, 1)),
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 1, 0, 1, (2, 4, 0)),  # Ada one generated
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 1, 0, 2, (3, 4, 1)),
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 1, 0, 3, (4, 4, 0)),  # Blackwell three generated
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 1, 0, 9, (4, 4, 0)),  # capability clamp
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 2, 0, 1, (2, 4, 0)),  # FSR SR + DLSS FG
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 1, 0, 0, (4, 4, 0)),  # unavailable: native fallback
        ("auto", 2, 90, 4, 0, 0, 1, "dlss", 1, 0, 1, (1, 3, 0)),  # capped 2x would judder
        ("auto", 2, 120, 4, 0, 0, 1, "dlss", 1, 0, 2, (2, 4, 0)),  # choose within capped 3x
        # the temporal engine at FSR 4 (3): each row of FSR 3.1 (2) above, the same result: fsr4 is "temporal on"
        ("120", 1, 120, 4, 0, 0, 2, "dlss", 3, 0, 3, (0, 0, 0)),
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 3, 1, 0, (2, 4, 0)),
        ("120", 2, 119.88, 4, 0, 0, 1, "fsr3", 3, 0, 0, (2, 4, 0)),
        ("auto", 2, 90, 4, 0, 0, 1, "fsr3", 3, 1, 0, (1, 3, 0)),
        ("3", 2, 90, 4, 0, 0, 1, "fsr3", 3, 1, 0, (2, 3, 1)),
        ("120", 2, 240, 4, 0, 0, 1, "dlss", 3, 0, 1, (2, 4, 0)),
    ],
)
def test_output_rate(
    selector: Path,
    mode: str,
    iv: int,
    hz: float,
    room: int,
    vrr: int,
    movie: int,
    turbo: int,
    engine: str,
    temporal: int,
    ffx: int,
    ngx: int,
    expected: tuple[int, int, int],
) -> None:
    args = [
        str(selector),
        mode,
        str(iv),
        str(hz),
        str(room),
        str(vrr),
        str(movie),
        str(turbo),
        engine,
        str(temporal),
        str(ffx),
        str(ngx),
        "2",
        "0",
    ]
    out = subprocess.run(args, capture_output=True, text=True, check=True)
    assert tuple(map(int, out.stdout.split())) == (*expected, 1, 3)


@pytest.mark.parametrize(("case", "expected"), [(-1, 1), (-2, 0)])
def test_only_frames_that_were_made_are_blamed(selector: Path, case: int, expected: int) -> None:
    # fgfit1: no memory for the generation's images, so a game late for other reasons is not tested without it
    args = ["auto", 2, 60, 4, 0, 0, 1, "flow", 0, 0, 0, case, 0]
    out = subprocess.run([str(selector), *map(str, args)], capture_output=True, text=True, check=True)
    assert int(out.stdout) == expected


@pytest.mark.parametrize(
    ("mode", "iv", "hz", "vrr", "level", "late", "expected"),
    [
        ("auto", 1, 144, 1, 2, 1, 2),  # a game slowed to 40 fps does not get a third picture (it did: 3)
        ("auto", 2, 60, 1, 2, 1, 2),
        ("auto", 2, 60, 0, 0, 0, 1),  # no time on the GPU (fg_fit.c): no made frames
        ("auto", 2, 60, 1, 0, 0, 1),
        ("auto", 2, 120, 0, 1, 0, 2),  # time for one
        ("auto", 2, 90, 0, 1, 0, 1),  # 2x would judder
        ("2", 2, 60, 0, 0, 0, 2),  # a factor the player chose stays
        ("120", 2, 120, 0, 0, 0, 4),
    ],
)
def test_auto_gives_way_to_the_game(
    selector: Path, mode: str, iv: int, hz: float, vrr: int, level: int, late: int, expected: int
) -> None:
    args = [mode, iv, hz, 4, vrr, 0, 1, "flow", 0, 0, 0, level, late]
    out = subprocess.run([str(selector), *map(str, args)], capture_output=True, text=True, check=True)
    assert int(out.stdout.split()[0]) == expected


@pytest.mark.parametrize(
    ("mode", "hz", "room", "vrr", "engine", "expected"),
    [
        ("auto", 144.006, 4, 0, "flow", 0),  # 2.4 refreshes at 60 fps, 4.8 at 30: held at 30 for seconds for nothing
        ("auto", 165, 4, 0, "flow", 0),
        ("auto", 75, 4, 0, "flow", 0),
        ("auto", 60, 4, 0, "flow", 1),  # 30 fps x2
        ("auto", 90, 4, 0, "flow", 1),  # 30 fps x3
        ("auto", 90, 4, 0, "fsr3", 0),  # FSR makes one: 2x would judder
        ("auto", 90, 2, 0, "flow", 0),  # two swapchain slots
        ("auto", 240, 4, 0, "flow", 1),
        ("auto", 144, 4, 1, "flow", 1),  # a variable refresh shows any rate
        ("auto", 0, 4, 0, "flow", 1),  # unknown display rate
        ("2", 144, 4, 0, "flow", 1),  # a factor the player chose is made, even or not
        ("off", 60, 4, 0, "flow", 0),
    ],
)
def test_whether_the_screen_can_show_a_made_frame(
    selector: Path, mode: str, hz: float, room: int, vrr: int, engine: str, expected: int
) -> None:
    # the answer does not move with the game's interval, which it decides (game.c auto_want)
    for iv in (1, 2):
        args = [mode, iv, hz, room, vrr, 0, 1, engine, 1, 0, 0, 2, 0]
        env = {**os.environ, "TEST_CAN_SHOW": "1"}
        out = subprocess.run([str(selector), *map(str, args)], capture_output=True, text=True, check=True, env=env)
        assert int(out.stdout) == expected


def test_none_with_two_eyes_or_a_headset(selector: Path) -> None:
    args = [str(selector), "120", "1", "120", "4", "0", "0", "1", "flow", "0", "0", "0", "2", "0"]
    for env, made in (({}, 2), ({"TEST_STEREO": "1"}, 0), ({"TEST_VR": "1"}, 0)):
        out = subprocess.run(args, capture_output=True, text=True, check=True, env={**os.environ, **env})
        assert int(out.stdout.split()[0]) == made


@pytest.mark.parametrize(
    ("mode", "cap", "image_us", "hz", "expected"),
    [
        ("auto", 72, 13889, 144, 2),
        ("auto", 90, 11111, 180, 2),
        ("auto", 120, 8333, 240, 2),
        ("auto", 90, 11111, 144, 1),  # 1.6 refreshes a frame: no factor is even
        ("2", 90, 11111, 240, 2),
        ("120", 90, 11111, 240, 1),  # 90 of its own: the next whole factor is 180
        ("auto", 120, 16667, 240, 2),  # the PC gives 60 of the 120: no more made for it, they would slow it further
        ("auto", 300, 4000, 500, 1),  # 1.67 refreshes a frame
        ("auto", 118, 8475, 240, 1),  # 2.03: the pacer cannot lock it and a picture slips each second
        ("auto", 0, 8333, 240, 0),  # the monitor's or unlimited
        ("2", 0, 8333, 240, 0),
    ],
)
def test_with_a_free_frame_rate_held_at_a_number(
    selector: Path, mode: str, cap: int, image_us: int, hz: int, expected: int
) -> None:
    args = [mode, 1, hz, 4, 0, 0, 1, "flow", 0, 0, 0, 2, 0]
    env = {**os.environ, "TEST_CAP": str(cap), "TEST_IMAGE_US": str(image_us)}
    out = subprocess.run([str(selector), *map(str, args)], capture_output=True, text=True, check=True, env=env)
    assert int(out.stdout.split()[0]) == expected


@pytest.mark.parametrize(("cap", "image_us", "ms"), [(120, 8333, "8.33"), (120, 12500, "12.50"), (400, 2500, "2.50")])
def test_the_pictures_spread_over_the_image_the_pc_gives(selector: Path, cap: int, image_us: int, ms: str) -> None:
    args = ["auto", "1", "240", "4", "1", "0", "1", "flow", "0", "0", "0", "2", "0"]
    env = {**os.environ, "TEST_CAP": str(cap), "TEST_IMAGE_US": str(image_us), "TEST_SHOWN": "1"}
    out = subprocess.run([str(selector), *args], capture_output=True, text=True, check=True, env=env)
    assert out.stdout.strip() == ms


NOMEM = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define VK_FG_MAX 4
#define VK_IMAGE_USAGE_TRANSFER_SRC_BIT 1
#define VK_IMAGE_USAGE_TRANSFER_DST_BIT 2
enum { VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R16_SFLOAT, VK_FORMAT_R16G16_SFLOAT };
typedef int VkFormat, VkImageUsageFlags;
typedef struct { int device; } VkCtx;
typedef struct { int img; } Img;
static struct {
    Img pic[2], lf[2], lq[2], le[2], fl[6], made[3];
    int w, h, fresh, cur, nomem_w, nomem_h;
    uint64_t nomem_until;
} F;
static uint64_t now;
static int room, waits, logs, wanted = 1;
static uint64_t plat_now_ns(void) { return now; }
static void rt_log(const char *fmt, ...) { (void)fmt; logs++; }
static void vk_queue_lock(void) {}
static void vk_queue_unlock(void) {}
static void vkDeviceWaitIdle(int d) { (void)d; waits++; }
static int vk_fg_wanted(void) { return wanted; }
static void free_images(VkCtx *c) {
    (void)c;
    memset(F.pic, 0, sizeof F.pic), memset(F.made, 0, sizeof F.made);
}
static int make_img(VkCtx *c, Img *m, uint32_t w, uint32_t h, VkFormat f, VkImageUsageFlags u) {
    (void)c, (void)w, (void)h, (void)f, (void)u;
    return room && (m->img = 1);
}
static uint32_t grid(int n) { return ((uint32_t)n + 15) / 16; }

#include "nomem.inc"

static void at(double s, int w) {
    VkCtx c = {0};
    now = (uint64_t)(s * 1e9);
    int ok = ensure_images(&c, w, 720);
    printf("%d%d%d%d ", ok, vk_fg_nomem(), waits, logs);
}

int main(void) {
    at(1, 1280);              // no memory: said once, the menu's note on
    at(5, 1280);              // not tried yet
    at(12, 1280);             // tried, still none: no second line, the GPU never stopped
    room = 1, at(13, 1280);   // room now, but the next try is at 22 s
    at(23, 1280);             // made: the note goes
    room = 0, at(24, 1920);   // another size: the old images wait for the GPU, then no memory
    room = 1, at(25, 1280);   // back to a size not in question: made at once
    wanted = 0, room = 0, at(26, 1920);   // turned off: no note
    return 0;
}
"""


def test_images_that_did_not_fit_are_tried_again(tmp_path: Path) -> None:
    cut = srccut.between(SRC, "#define NOMEM_RETRY_NS", "// FSR describes motion vectors at its render size")
    cut += srccut.function(SRC, "int vk_fg_nomem(void)")
    exe = srccut.build(tmp_path, NOMEM, {"nomem.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    # made, note, waits for the GPU, log lines
    assert r.stdout.split() == ["0101", "0101", "0101", "0101", "1002", "0113", "1014", "0025"]
