"""Sizes and engine the temporal upscaler (DLSS, FSR) works with in runtime/gfx/vk/exec/vk_temporal.c, cut from the real
source (functions, and the sections of run_upscaler and dlss_feature between their comments):

- split_dispatch: three- and four-player views share the full-size upscale image with one dispatch per quadrant, each
  upscaled into its quadrant, not the whole image (#949), at every step the game scales by: told by the dispatch's
  groups, as the views' size is not the setting's share of a quadrant (#1401: 1397x786 at quality and 2160 lines).
- split_size: a picture of one such view's size is not the screen, whatever the setting's share.
- the upscaler's picture above 16:9: DLSS keeps one ratio for both sides, so it upscales to the scene's shape at the
  output's height and the blit stretches the rest (#893: 1120x630 into 2520x1080 failed every evaluation); within 3 %
  it is the same shape; FSR keeps the output's.
- the DLSS feature's render size is the setting's share of the game's screen, not of the retargeted output (#952:
  2628x1479 for 1707x960 frames failed every evaluation), within the frame and the output; a share that would be DLAA
  for a frame that is not gets the frame's own size, and so does a frame under half the output (#1261: the screen
  changed in the menu, the 3D lines only at the next start).
- MKW_TEMPORAL's text to the engine (fsr4 appended; an unlisted text is off) and the row of cfg.c that lists it; the
  engine that runs for the one asked (engine_in_use, one test per row): FSR 4 where it can run, else FSR 3.1 in its
  place, else off; and FSR 4 failing at run time (read_cfg, fsr4_failed): FSR 3.1 from the next frame, said once, kept
  through other settings' changes, undone when MKW_TEMPORAL changes.
- mip_bias: the scene's textures take the output's mip levels, in eighths, nothing at native, 0.75 at most (#1008).
- next_jitter: no jitter on a screen with a model or two, different offsets on a course (#1008), 8 x the area ratio of
  them before they repeat, whatever the engine (FSR and XeSS had 8 at every ratio: only DLSS's output width was read).
- use_fence_max: T.use_fence raised from several threads at once keeps the largest fence (#1227's shared texture lock
  lets chunk threads reach vk_tmp_sampled together).
- the DLSS evaluation of run_upscaler makes its NGX parameters once for the run and hands every value over each time;
  one object made and destroyed per frame grew the heap until the game ran at 20-30 fps (#1324).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_temporal.py
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_temporal.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_temporal.h"
CFG = ROOT / "runtime/core/base/cfg.c"

# vk_tmp_engine with the header's own engine values, and MKW_TEMPORAL's text as cfg_value hands it over
ENGINE = r"""
#include <stdio.h>
#include <string.h>
static const char *value;
static const char *cfg_value(const char *key) { return strcmp(key, "MKW_TEMPORAL") ? "" : value; }
#include "engine.inc"
int main(int argc, char **argv) {
    (void)argc;
    value = argv[1];
    printf("%d\n", vk_tmp_engine());
    return 0;
}
"""

# read_cfg with engine_in_use and fsr4_failed: which engine runs for the one asked, and FSR 4's run-time fallback, over
# stand-ins for the settings and the libraries. Steps on the command line: a value of MKW_TEMPORAL (a new setting),
# "other" (another setting changed), "frame" (read_cfg at a present, then the engine), "fail" (vk_tmp_fsr4_upscale
# returned 0); "engine A D F3 F4" prints engine_in_use alone.
MACHINE = r"""
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static struct {
    int engine, asked, fsr4_failed, xess_failed, warned_scene, kart, no_mip, debug, preset;
    unsigned cfg_seen;
    float jsign[2], sharp, cas;
} T = {.cfg_seen = ~0u};
static struct { int dlss; } N;
static int version, ffx_ok = 1, fsr4_ok = 1, fsr4_loads, vk_usnap_host_wanted;
static const char *temporal = "off";
static unsigned cfg_version(void) { return (unsigned)version; }
static int vk_tmp_engine(void) {
    return !strcmp(temporal, "dlss") ? 1 : !strcmp(temporal, "fsr3") ? 2 : !strcmp(temporal, "fsr4") ? 3
           : !strcmp(temporal, "xess") ? 4 : 0;
}
static int vk_tmp_xess_load(const char **why) { (void)why; return 1; }
static void vk_tmp_xess_off(void) { printf("xess contexts gone\n"); }
static int vk_tmp_ffx_load(void) { return ffx_ok; }
static int vk_tmp_fsr4_load(const char **why) { (void)why; fsr4_loads++; return fsr4_ok; }
static int romfs_resolution_scene_permille(void) { return 667; }
static int vk_tmp_scene_permille(void) { return 667; }
static int cfg_bool(const char *k) { (void)k; return 0; }
static int cfg_int(const char *k) { (void)k; return 0; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static const char *cfg_value(const char *k) { return !strcmp(k, "MKW_TEMPORAL") ? temporal : "off"; }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("log ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}
#include "machine.inc"
int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "host")) {   // the uniform snapshots' host copy, other readers' part first
        vk_usnap_host_wanted = atoi(argv[2]);
        for (int i = 3; i < argc; i++) temporal = argv[i], version++, read_cfg(), printf("host %d\n", vk_usnap_host_wanted);
        return 0;
    }
    if (argc >= 6 && !strcmp(argv[1], "engine")) {
        printf("%d\n", engine_in_use(atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), atoi(argv[5]), argc > 6 && atoi(argv[6])));
        return 0;
    }
    for (int i = 1; i < argc; i++) {
        const char *s = argv[i];
        if (!strcmp(s, "frame")) {
            read_cfg();
            printf("engine %d\n", T.engine);
        } else if (!strcmp(s, "fail")) {
            fsr4_failed();
        } else if (!strcmp(s, "xessfail")) {
            xess_failed();
        } else if (!strcmp(s, "other")) {
            version++;
        } else if (!strcmp(s, "noffx")) {
            ffx_ok = 0;
        } else {
            temporal = s, version++;
        }
    }
    printf("fsr4 asked %d times\n", fsr4_loads);
    return 0;
}
"""

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t w, h; } Img;
enum { VK_TMP_OFF, VK_TMP_DLSS, VK_TMP_FSR, VK_TMP_XESS };
static struct { int engine; } T;
static int permille;
static int romfs_resolution_scene_permille(void) { return permille; }
static int vk_tmp_scene_permille(void) { return permille; }

#include "fns.inc"

static void shape(uint32_t w, uint32_t h, uint32_t ow, uint32_t oh) {
#include "shape.inc"
    printf("%ux%u\n", uw, uh);
}
static void feature(uint32_t w, uint32_t h, uint32_t sw, uint32_t sh, uint32_t ow, uint32_t oh) {
#include "feature.inc"
    printf("%ux%u\n", mw, mh);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    permille = atoi(argv[2]);
    uint32_t a[6] = {0};
    for (int i = 0; i < 6 && 3 + i < argc; i++) a[i] = (uint32_t)atoi(argv[3 + i]);
    if (!strcmp(s, "split")) {
        printf("%d\n", split_dispatch(a[0], (int)a[1]));
    }
    if (!strcmp(s, "size")) printf("%d\n", split_size(a[0], a[1], a[2], a[3]));
    if (!strcmp(s, "shape")) T.engine = (int)a[4], shape(a[0], a[1], a[2], a[3]);
    if (!strcmp(s, "feature")) feature(a[0], a[1], a[2], a[3], a[4], a[5]);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "fns.inc": srccut.function(SOURCE, "static int split_dispatch(uint32_t out_w, int groups_x) {")
        + srccut.function(SOURCE, "static int split_size(uint32_t w, uint32_t h, uint32_t scene_w, uint32_t scene_h) {")
        + srccut.function(SOURCE, "static int perf_quality("),
        "shape.inc": srccut.between(SOURCE, "    uint32_t uw = ow, uh = oh;", "    // the camera: this frame's"),
        "feature.inc": srccut.between(SOURCE, "    int pm = vk_tmp_scene_permille();", "    ftick++;"),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_temporal"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: object) -> str:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


# The groups of the game's upscale dispatch in the runs of 27/12/2026: the output's columns, for one view, for a
# quadrant of 3-4 players
@pytest.mark.parametrize(
    ("columns", "whole", "quadrant"),
    [
        (2560, 64, 32),  # 1.25x
        (3840, 88, 44),  # 1.375x: quality at 2160 lines (#1401)
        (1920, 40, 20),  # 1.5x: quality at 1080 lines (#949)
        (3840, 80, 40),  # 1.71x, 2x and 3x
        (2560, 54, 27),  # the same at 1440 lines
        (2560, 59, 30),  # 2.2x
    ],
)
def test_split_screen_views_upscale_into_their_quadrant(exe: Path, columns: int, whole: int, quadrant: int) -> None:
    assert out(exe, "split", 667, columns, whole) == "0"
    assert out(exe, "split", 667, columns, quadrant) == "1"


@pytest.mark.parametrize(
    ("picture", "scene", "line"),
    [
        ((1397, 786), (2793, 1571), "1"),  # #1401
        ((854, 480), (1707, 960), "1"),
        ((2793, 1571), (2793, 1571), "0"),  # one view
        ((2560, 1440), (2793, 1571), "0"),
        ((640, 360), (0, 0), "0"),  # no upscale seen yet
    ],
)
def test_a_split_screen_view_is_not_the_screen(exe: Path, picture, scene, line: str) -> None:
    assert out(exe, "size", 667, *picture, *scene) == line


@pytest.mark.parametrize(
    ("args", "line"),
    [
        ((1120, 630, 2520, 1080, 1), "1920x1080"),  # #893: the scene's 16:9 at the output's height
        ((1280, 720, 1920, 1080, 1), "1920x1080"),  # same shape
        ((832, 464, 1280, 720, 1), "1280x720"),  # within 3 %: the dynamic resolution's rounding
        ((1280, 720, 1920, 1200, 1), "1920x1080"),  # taller output: the scene's shape at its width
        ((1120, 630, 2520, 1080, 2), "2520x1080"),  # FSR: the output's
    ],
)
def test_dlss_upscales_to_the_scenes_shape(exe: Path, args, line: str) -> None:
    assert out(exe, "shape", 0, *args) == line


@pytest.mark.parametrize(
    ("pm", "args", "line"),
    [
        (667, (1707, 960, 2560, 1440, 3940, 2216), "1708x961"),  # #952: of the screen, not the retargeted output
        (667, (1280, 720, 2560, 1440, 2560, 1440), "1708x961"),  # a smaller frame runs on the setting's feature
        (500, (1707, 960, 2560, 1440, 3940, 2216), "1707x960"),  # never under the frame
        (1000, (2560, 1440, 2560, 1440, 3840, 1820), "2560x1440"),  # "native" of a screen under a retargeted output
        (1000, (1280, 720, 1280, 720, 1300, 730), "1280x720"),  # DLAA's band for a frame that is in it
        (0, (1600, 900, 2560, 1440, 2560, 1440), "1600x900"),  # no setting: the frame's
        (667, (1746, 982, 3840, 2160, 3840, 2160), "1746x982"),  # #1261: screen changed in the menu, 3D not yet
    ],
)
def test_dlss_feature_render_size(exe: Path, pm: int, args, line: str) -> None:
    assert out(exe, "feature", pm, *args) == line


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(HEADER, "enum { VK_TMP_OFF", "\n") + "\n" + srccut.function(SOURCE, "int vk_tmp_engine(void) {")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("vk_tmp_engine"), ENGINE, {"engine.inc": cut}, flags=flags)


@pytest.mark.parametrize(
    ("value", "number"),
    [
        ("off", 0),
        ("dlss", 1),
        ("fsr3", 2),
        ("fsr4", 3),  # appended: the others keep their numbers
        ("xess", 4),
        ("fsr5", 0),  # a text the setting does not list: off, as cfg_value hands it over unchecked
    ],
)
def test_the_settings_text_to_the_engine(engine: Path, value: str, number: int) -> None:
    assert out(engine, value) == str(number)


def test_the_setting_lists_every_engine() -> None:
    # the row of runtime/core/base/cfg.c: the console's default (off), live like the other engines
    row = re.search(r'S\("TEMPORAL", "display", "([^"]*)", "([^"]*)", (\w+)\)', CFG.read_text(encoding="utf-8"))
    assert row and row.groups() == ("off", "off|dlss|fsr3|fsr4|xess", "LIVE")


@pytest.fixture(scope="module")
def machine(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(HEADER, "enum { VK_TMP_OFF", "\n") + "\n"
    cut += srccut.between(ROOT / "runtime/gfx/vk/device/vk.h", "#define VK_USNAP_HOST_TEMPORAL", "\n") + "\n"
    heads = ("static int engine_in_use(", "static void fsr4_failed(void) {", "static void xess_failed(void) {")
    for head in (*heads, "static void read_cfg(void) {"):
        cut += srccut.function(SOURCE, head)
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_tmp_machine"), MACHINE, {"machine.inc": cut}, flags=flags)


# engine_in_use(asked, dlss_ok, fsr3_ok, fsr4_ok, xess_ok), one row each: 0 off, 1 DLSS, 2 FSR 3.1, 3 FSR 4, 4 XeSS
@pytest.mark.parametrize(
    ("args", "engine"),
    [
        ((3, 0, 1, 1), 3),  # fsr4, and it can run
        ((3, 0, 0, 1), 3),  # fsr4 runs without the FSR 3.1 it would fall back to
        ((3, 0, 1, 0), 2),  # fsr4 cannot run, FSR 3.1 can: FSR 3.1 in its place
        ((3, 0, 0, 0), 0),  # neither
        ((2, 0, 1, 0), 2),  # fsr3 is FSR 3.1 whatever FSR 4 can do
        ((2, 0, 1, 1), 2),
        ((2, 0, 0, 1), 0),  # fsr3 without FSR 3.1: off, as before
        ((1, 1, 1, 1), 1),  # DLSS as before
        ((1, 0, 1, 1), 0),
        ((0, 1, 1, 1), 0),
        ((4, 0, 0, 0, 1), 4),
        ((4, 1, 1, 1, 0), 0),  # XeSS that cannot run: off, no other engine's library was asked for
    ],
)
def test_the_engine_in_use(machine: Path, args: tuple[int, ...], engine: int) -> None:
    assert out(machine, "engine", *args) == str(engine)


def line(engine: str, asked: str) -> str:
    return f"log temporal: {engine} (MKW_TEMPORAL {asked}, quality off, 3D at 667/1000 of the screen's lines)"


def test_turning_the_upscaler_off_ends_its_host_copy(machine: Path) -> None:
    # it stayed on, and the snapshots with it slower than on a run that never had an upscaler (#1402)
    def host(others: int, *steps: str) -> list[str]:
        return [s for s in out(machine, "host", str(others), *steps).splitlines() if s.startswith("host")]

    assert host(0, "off", "fsr3", "off", "fsr3") == ["host 0", "host 2", "host 0", "host 2"]
    assert host(1, "fsr3", "off") == ["host 3", "host 1"]  # another reader's request stays


def test_fsr4_failing_at_run_time_falls_back_until_the_setting_changes(machine: Path) -> None:
    # Review Focus 2 and 3: FSR 3.1 from the frame after, said once; another setting keeps it; fsr3 then fsr4 again
    # undoes the mark and FSR 4 is asked again
    steps = ("fsr4", "frame", "fail", "frame", "fail", "frame", "other", "frame", "fsr3", "frame", "fsr4", "frame")
    assert out(machine, *steps).splitlines() == [
        line("FSR 4", "fsr4"),
        "engine 3",
        "log ffx[fsr4]: FSR 4 did not run: FSR 3.1 in its place until MKW_TEMPORAL changes",
        "engine 2",
        "engine 2",
        line("FSR 3.1", "fsr4"),
        "engine 2",
        line("FSR 3.1", "fsr3"),
        "engine 2",
        line("FSR 4", "fsr4"),
        "engine 3",
        "fsr4 asked 2 times",
    ]


def test_xess_failing_at_run_time_leaves_the_games_upscale_until_the_setting_changes(machine: Path) -> None:
    steps = ("xess", "frame", "xessfail", "frame", "xessfail", "other", "frame", "fsr3", "frame", "xess", "frame")
    assert out(machine, *steps).splitlines()[:-1] == [
        line("XeSS", "xess"),
        "engine 4",
        "log xess: XeSS did not run: the game's own upscale until MKW_TEMPORAL changes",
        "engine 0",
        "log temporal: WARNING: the 3D scene renders at 667/1000 of the screen's lines for an upscaler that is not "
        "available; the game's own upscale stretches it (set MKW_TEMPORAL=off and restart)",
        line("off", "xess"),
        "engine 0",
        "xess contexts gone",
        line("FSR 3.1", "fsr3"),
        "engine 2",
        line("XeSS", "xess"),
        "engine 4",
    ]


def test_fsr4_failing_without_fsr3_leaves_the_games_upscale(machine: Path) -> None:
    assert out(machine, "noffx", "fsr4", "frame", "fail", "frame").splitlines()[1:4] == [
        "engine 3",
        "log ffx[fsr4]: FSR 4 did not run: the game's own upscale until MKW_TEMPORAL changes",
        "engine 0",
    ]


# vk_tmp_menu_state and vk_tmp_engine_usable for fsr4, over stand-ins: "menu VALUE FFX FSR4 WHY DEVICE LIBRARY" and
# "usable VALUE FFX LIBRARY" (WHY "-": none). The device is an AMD one; DLSS's own files are never there.
STATE = r"""
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifndef _WIN32
#include <dirent.h>
#include <unistd.h>
#endif
static const char *value, *fsr4_why;
static int ffx_ok, fsr4_ok, has_device, lib_found;
static const char *cfg_value(const char *key) {
    const char *mode = getenv("TEST_MODE");
    return strcmp(key, "MKW_OPERATION_MODE") ? value : mode ? mode : "docked";
}
static int vk_tmp_ffx_load(void) { return ffx_ok; }
static int vk_tmp_fsr4_load(const char **why) { if (why) *why = fsr4_why; return fsr4_ok; }
static int vk_tmp_fsr4_library_path(char *out, size_t cap) { if (cap) *out = 0; return lib_found; }
static int vk_tmp_xess_load(const char **why) { if (why) *why = fsr4_why; return fsr4_ok; }
static int vk_tmp_xess_library(void) { return lib_found; }
typedef struct { struct { uint32_t vendorID; } props; } VkCtx;
static const VkCtx amd = {{0x1002}};
static const VkCtx *vk_ctx(void) { return has_device ? &amd : NULL; }
static struct { int loaded, wanted_at_start, up, fg_max, dlss; } N;
static int core_load(void) { return 0; }
static void rt_log(const char *f, ...) { (void)f; }
#include "menu.inc"
#ifndef _WIN32
static const char *const *ngx_dirs(void) { static const char *const d[2] = {"", ""}; return d; }
#include "usable.inc"
#endif
int main(int argc, char **argv) {
    (void)argc;
    value = argv[2], ffx_ok = atoi(argv[3]);
    if (!strcmp(argv[1], "menu")) {
        fsr4_ok = atoi(argv[4]), fsr4_why = strcmp(argv[5], "-") ? argv[5] : NULL;
        has_device = atoi(argv[6]), lib_found = atoi(argv[7]);
        printf("%d\n", vk_tmp_menu_state("MKW_TEMPORAL"));
    }
#ifndef _WIN32
    else {
        lib_found = atoi(argv[4]);
        printf("%d\n", vk_tmp_engine_usable());
    }
#endif
    return 0;
}
"""
WINDOWS = sys.platform == "win32"


@pytest.fixture(scope="module")
def state(tmp_path_factory: pytest.TempPathFactory) -> Path:
    enum = srccut.between(HEADER, "enum { VK_TMP_OFF", "\n") + "\n"
    cuts = {
        "menu.inc": enum + srccut.function(SOURCE, "int vk_tmp_menu_state(const char *key) {"),
        "usable.inc": srccut.function(SOURCE, "int vk_tmp_engine(void) {")
        + srccut.function(SOURCE, "int vk_tmp_engine_usable(void) {"),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("vk_tmp_state"), STATE, cuts, flags=flags)


# The menu's note under the row for fsr4: 0 none, 1 "from the next start", 2 "not available on this PC".
@pytest.mark.parametrize(
    ("ffx", "fsr4", "why", "device", "library", "note"),
    [
        (1, 1, "-", 1, 1, 0),  # it runs
        (0, 0, "next start", 1, 1, 1),  # Linux, picked after the start: the device was not made for it
        (1, 0, "no library", 1, 0, 2),
        (1, 0, "no FSR 4 for this GPU", 1, 1, 2),
        (1, 0, "no compute derivatives", 1, 1, 2),
        (0, 0, "no AMD library", 1, 0, 2),
        (1, 0, "-", 1, 1, 2),  # refused with no reason given: not "next start"
        # before the device (the start screen) the version list cannot be asked: Linux goes by its library being
        # found, Windows by AMD's library loading
        (0, 0, "no device yet", 0, 1, 2 if WINDOWS else 0),
        (1, 0, "no device yet", 0, 0, 0 if WINDOWS else 2),
        (0, 0, "no device yet", 0, 0, 2),
        (1, 0, "no device yet", 0, 1, 0),
    ],
)
def test_the_menus_note_for_fsr4(
    state: Path, ffx: int, fsr4: int, why: str, device: int, library: int, note: int
) -> None:
    assert out(state, "menu", "fsr4", ffx, fsr4, why, device, library) == str(note)


# the same machine for xess: FSR4 is whether XeSS can run, LIBRARY whether libxess.dll loads
@pytest.mark.parametrize(
    ("xess", "why", "device", "library", "note"),
    [
        (1, "-", 1, 1, 0),
        (0, "next start", 1, 1, 1),  # picked after the start, as DLSS
        (0, "unavailable", 1, 1, 2),
        (0, "no device yet", 0, 1, 0),  # the start screen
        (0, "no device yet", 0, 0, 2),
    ],
)
def test_the_menus_note_for_xess(state: Path, xess: int, why: str, device: int, library: int, note: int) -> None:
    assert out(state, "menu", "xess", 0, xess, why, device, library) == str(note)


@pytest.mark.parametrize(("device", "note"), [(0, 0), (1, 2)])
def test_the_menus_note_for_dlss(state: Path, device: int, note: int) -> None:
    # #1261: before the device (the start screen) NGX is never loaded, so no "after a restart" there; a device that is
    # not NVIDIA's (the harness's) says "not available"
    assert out(state, "menu", "dlss", 0, 0, "-", device, 0) == str(note)


@pytest.mark.parametrize(("value", "note"), [("fsr4", 4), ("fsr3", 4), ("xess", 4), ("dlss", 4), ("off", 0)])
def test_the_menus_note_in_handheld_mode(state: Path, monkeypatch: pytest.MonkeyPatch, value: str, note: int) -> None:
    # #1319: the game has no upscale to replace in handheld mode, so FSR 4 on a card that runs it did nothing
    monkeypatch.setenv("TEST_MODE", "handheld")
    assert out(state, "menu", value, 1, 1, "-", 1, 1) == str(note)


# Whether the scene is made smaller for the engine asked: fsr4 when FSR 3.1 can come up (it takes FSR 4's place) or
# FSR 4's own library is found; fsr3 only on its own library.
@pytest.mark.skipif(WINDOWS, reason="the cut's DLSS part is the POSIX one; the fsr4 lines above it are the same")
@pytest.mark.parametrize(
    ("value", "ffx", "library", "usable"),
    [
        ("fsr4", 1, 0, 1),
        ("fsr4", 0, 1, 1),
        ("fsr4", 1, 1, 1),
        ("fsr4", 0, 0, 0),
        ("fsr3", 0, 1, 0),  # FSR 4's library is of no use to fsr3
        ("fsr3", 1, 0, 1),
        ("off", 1, 1, 0),
        ("xess", 1, 0, 0),  # FSR 3.1 does not take its place
        ("xess", 0, 1, 1),
    ],
)
def test_the_scene_is_scaled_for_fsr4_when_something_can_upscale_it(
    state: Path, value: str, ffx: int, library: int, usable: int
) -> None:
    assert out(state, "usable", value, ffx, library) == str(usable)


SPLITS = r"""
#include <stdio.h>
#include <stdlib.h>
#include "splits.inc"
int main(int argc, char **argv) { printf("%d\n", splits_views(atoi(argv[1]))); return 0; }
"""


@pytest.mark.parametrize("windows", [0, 1])
def test_only_an_engine_with_a_history_per_view_upscales_split_views(tmp_path: Path, windows: int) -> None:
    # #1145, #1222 (11/12/2026): FSR 3.1 on Windows ran on each 3-4 player quadrant as if it were the whole screen,
    # player 1 drawn over the others and the karts shaking; clean with temporal = off, the game's own upscale
    cut = srccut.between(HEADER, "enum { VK_TMP_OFF", "\n") + "\n"
    cut += f"#define FSR_SPLIT {0 if windows else 1}\n" + srccut.function(
        SOURCE, "static int splits_views(int engine) {"
    )
    exe = srccut.build(tmp_path, SPLITS, {"splits.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    got = [srccut.run(exe, str(e)).stdout.strip() for e in range(4)]  # off, DLSS, FSR 3.1, FSR 4
    assert got == ["0", "1", "0" if windows else "1", "0"]


def test_a_split_view_the_engine_cannot_keep_goes_to_the_games_upscale() -> None:
    body = srccut.function(SOURCE, "int vk_tmp_dispatch(VkExec *ex, const GfxShader *cs, int groups_x) {")
    assert (
        "if (split && !splits_views(engine_now()))" in body
        and "return 0;" in body.split("splits_views(engine_now()))")[1][:600]
    )


# use_fence_max on real threads (Win32's on Windows): every thread raises T.use_fence to its own fences at once, as
# chunk threads do under the shared texture lock since #1227; the last value must be the largest any of them gave.
FENCE = r"""
#include <stdint.h>
#include <stdio.h>
static struct { uint64_t use_fence; } T;
#include "fence.inc"
#define THREADS 8
#define STEPS 200000
static void *raise_all(void *arg) {
    uint64_t k = (uint64_t)(uintptr_t)arg;
    for (uint64_t i = 0; i < STEPS; i++) use_fence_max(i * THREADS + k);
    return NULL;
}
#ifdef _WIN32
#include <windows.h>
static DWORD WINAPI start(LPVOID a) { raise_all(a); return 0; }
int main(void) {
    HANDLE h[THREADS];
    for (int k = 0; k < THREADS; k++) h[k] = CreateThread(NULL, 0, start, (LPVOID)(uintptr_t)k, 0, NULL);
    WaitForMultipleObjects(THREADS, h, TRUE, INFINITE);
#else
#include <pthread.h>
int main(void) {
    pthread_t t[THREADS];
    for (int k = 0; k < THREADS; k++) pthread_create(&t[k], NULL, raise_all, (void *)(uintptr_t)k);
    for (int k = 0; k < THREADS; k++) pthread_join(t[k], NULL);
#endif
    printf("%llu\n", (unsigned long long)T.use_fence);
    return 0;
}
"""


def test_use_fence_keeps_the_largest_across_threads(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static void use_fence_max(uint64_t f) {")
    flags = ("-std=gnu11", "-Wall", "-Werror") + (() if sys.platform == "win32" else ("-pthread",))
    exe = srccut.build(tmp_path, FENCE, {"fence.inc": cut}, flags=flags)
    assert srccut.run(exe).stdout.strip() == str(199999 * 8 + 7)
    for site in ("vk_tmp_sampled", "int vk_tmp_target("):
        head = "void vk_tmp_sampled(" if site == "vk_tmp_sampled" else site
        assert "use_fence_max(" in srccut.function(SOURCE, head), site  # no plain read-modify-write left


# mip_bias: "W OW" to the bias of the scene's textures.
MIP = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "mip.inc"
int main(int argc, char **argv) {
    (void)argc;
    printf("%.3f\n", mip_bias((uint32_t)atoi(argv[1]), (uint32_t)atoi(argv[2])));
    return 0;
}
"""


def test_the_scene_textures_take_the_mip_levels_of_the_output(tmp_path: Path) -> None:
    # #1008: DLSS and FSR below native kept the texture detail of the render size
    cut = srccut.between(SOURCE, "#define MIP_MIN", "\n") + "\n" + srccut.function(SOURCE, "static float mip_bias(")
    exe = srccut.build(tmp_path, MIP, {"mip.inc": cut})
    # past -0.75 a glint came up on the start arch (the normal maps' highlights, spread by the bloom)
    want = {
        (1920, 1920): 0,  # DLAA: the game's own levels
        (2560, 1920): 0,  # a smaller window
        (0, 1920): 0,
        (1280, 1920): -0.625,  # quality, 2/3
        (1279, 1920): -0.625,  # dynamic resolution by a few pixels: the same samplers
        (1114, 1920): -0.75,  # balanced, 0.58
        (960, 1920): -0.75,  # performance: the finest
        (640, 1920): -0.75,
    }
    got = {k: float(srccut.run(exe, str(k[0]), str(k[1])).stdout) for k in want}
    assert got == want


# next_jitter: "DRAWS" to eight frames' offsets.
JITTER = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static struct { uint32_t jidx; float jx, jy; } T;
#include "jitter.inc"
int main(int argc, char **argv) {
    (void)argc;
    for (int i = 0; i < 8; i++) next_jitter(1280, 1920, (uint32_t)atoi(argv[1])), printf("%.3f %.3f\n", T.jx, T.jy);
    return 0;
}
"""


def test_no_jitter_on_the_screens_of_one_model(tmp_path: Path) -> None:
    # #1008: the character select shook with the jitter, up to 0.27 px of it in the picture (18 scene draws a frame)
    cut = srccut.function(SOURCE, "static float halton(") + srccut.between(SOURCE, "#define MODEL_DRAWS", "\n") + "\n"
    exe = srccut.build(tmp_path, JITTER, {"jitter.inc": cut + srccut.function(SOURCE, "static void next_jitter(")})
    assert set(srccut.run(exe, "18").stdout.splitlines()) == {"0.000 0.000"}
    assert len(set(srccut.run(exe, "1000").stdout.splitlines())) == 8


# The present's call after an upscale of any engine: "RENDER OUTPUT" widths to 70 frames' offsets.
PHASES = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static struct { uint32_t jidx, jw, jh, jow, scene_draws; float jx, jy; void *jdepth; struct { void *image; } depth; } T;
static struct { uint32_t ow; } F;   /* the DLSS feature: none with another engine */
#include "jitter.inc"
int main(int argc, char **argv) {
    (void)argc, (void)F;
    uint32_t w = (uint32_t)atoi(argv[1]), h = w * 9 / 16, uw = (uint32_t)atoi(argv[2]);
    T.scene_draws = 1000;
#include "upscaled.inc"
    for (int i = 0; i < 70; i++) {
#include "present.inc"
        printf("%.4f %.4f\n", T.jx, T.jy);
    }
    return 0;
}
"""


def test_jitter_phases_follow_the_upscale_of_every_engine(tmp_path: Path) -> None:
    text = SOURCE.read_text()
    cut = srccut.function(SOURCE, "static float halton(") + srccut.between(SOURCE, "#define MODEL_DRAWS", "\n") + "\n"
    exe = srccut.build(
        tmp_path,
        PHASES,
        {
            "jitter.inc": cut + srccut.function(SOURCE, "static void next_jitter("),
            "upscaled.inc": next(ln for ln in text.splitlines() if ln.strip().startswith("T.jw = w,")) + "\n",
            "present.inc": next(ln for ln in text.splitlines() if ln.strip().startswith("next_jitter(T.jw")) + "\n",
        },
    )
    # quality, performance, native, and a ratio past the 64 kept
    for sizes, phases in {(1280, 1920): 18, (1280, 2560): 32, (1920, 1920): 8, (640, 2560): 64}.items():
        offsets = srccut.run(exe, *map(str, sizes)).stdout.splitlines()
        assert len(set(offsets)) == phases, sizes
        assert offsets[phases:] == offsets[: 70 - phases], sizes


REFUSED = r"""
#include <stdio.h>
#include <stdlib.h>
typedef struct { int in_pass; } VkExec;
static int pre, out, runs;
/* run_upscaler closes the pass whether it upscales or not */
static int run_upscaler(VkExec *ex, const int *a, const int *b, unsigned v, int d) { (void)a; (void)b; (void)v; (void)d; return ex->in_pass = 0, runs; }
static void vk_exec_pass_begin(VkExec *ex) { ex->in_pass = 1; }
static int blend(VkExec *ex) {
#include "refused.inc"
}
int main(int argc, char **argv) {
    VkExec ex = {1};
    (void)argc;
    runs = atoi(argv[1]);
    int draw = blend(&ex);
    printf("draw %d in a pass %d\n", draw, ex.in_pass);
}
"""


@pytest.mark.parametrize("runs,line", [(1, "draw 0 in a pass 0"), (0, "draw 1 in a pass 1")])
def test_a_refused_upscale_leaves_the_games_blend_its_pass(tmp_path: Path, runs: int, line: str) -> None:
    """Drawn outside of any pass the blend left the race black under the HUD (Linux, HDR display, FSR 3.1, 26/12/2026)."""
    draw = srccut.function(SOURCE, "int vk_tmp_draw(")
    cut = draw[draw.index("run_upscaler(ex, &pre, &out, 0, 1)") :]
    head = "if (" if draw[draw.index(cut) - 4 :].startswith("if (") else "return "
    exe = srccut.build(tmp_path, REFUSED, {"refused.inc": head + cut[: cut.rindex("}")]}, flags=("-std=gnu11", "-Wall"))
    assert out(exe, str(runs)) == line


# The DLSS evaluation of run_upscaler over a counting NGX: "frames N" evaluates N frames, "fail N" with the first
# allocation refused. Prints objects made, destroyed, evaluations, and the values set by the first and the last one.
EVAL = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int NgxResult;
#define NGX_OK(r) (((unsigned)(r) & 0xFFF00000u) != 0xBAD00000u)
typedef struct { int sets; } NgxParam;
static int made, destroyed, evals, refuse, first_sets, last_sets;
static NgxResult t_alloc(NgxParam **p) {
    if (refuse) return refuse--, (int)0xBAD00001u;
    made++;
    *p = calloc(1, sizeof **p);
    return 1;
}
static NgxResult t_destroy(NgxParam *p) { destroyed++; free(p); return 1; }
static NgxResult t_eval(int cb, int feat, NgxParam *p, void *callback) {
    (void)cb, (void)feat, (void)callback;
    last_sets = p->sets, p->sets = 0;
    if (!evals++) first_sets = last_sets;
    return 1;
}
static struct {
    NgxResult (*alloc_params)(NgxParam **);
    NgxResult (*destroy_params)(NgxParam *);
    NgxResult (*evaluate)(int, int, NgxParam *, void *);
} N = {t_alloc, t_destroy, t_eval};
#define p_setp(p, n, v) ((void)(v), (p)->sets++)
#define p_setf(p, n, v) ((void)(v), (p)->sets++)
#define p_seti(p, n, v) ((void)(v), (p)->sets++)
#define p_setu(p, n, v) ((void)(v), (p)->sets++)
typedef struct { int unused; } NgxResourceVK;
#define res_image(...) ((NgxResourceVK){0})
#define rt_log(...) ((void)0)
#define dlss_feature(...) 1
static struct { struct { int reset; } last; uint64_t frame; int fails; } T;
static struct { int feat; uint64_t last_frame; uint32_t w, h; int q; } F;
#include "params.inc"
static int frame(void) {
    int ok = 0, cb = 0;
    uint32_t w = 1280, h = 720;
    float jx = 0, jy = 0, frame_ms = 16;
    if (1) {
#include "eval.inc"
    }
    return ok;
}
int main(int argc, char **argv) {
    (void)argc;
    refuse = !strcmp(argv[1], "fail");
    int n = atoi(argv[2]), oks = 0;
    for (int i = 0; i < n; i++, T.frame++) oks += frame();
    printf("made %d destroyed %d evals %d ok %d sets %d", made, destroyed, evals, oks, first_sets == last_sets);
    eval_params_release();
    eval_params_release();
    printf(" released %d\n", destroyed);
    return 0;
}
"""


@pytest.fixture(scope="module")
def eval_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "params.inc": "static NgxParam *evalp;\n"
        + srccut.function(SOURCE, "static NgxParam *eval_params(void) {")
        + srccut.function(SOURCE, "static void eval_params_release(void) {"),
        "eval.inc": srccut.between(
            SOURCE, "        if (dlss_feature(cb, w, h, big", "    } else if (T.engine == VK_TMP_FSR3"
        ),
    }
    flags = ("-std=gnu11", "-w")
    return srccut.build(tmp_path_factory.mktemp("vk_temporal_eval"), EVAL, cuts, flags=flags)


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (("frames", "600"), "made 1 destroyed 0 evals 600 ok 600 sets 1 released 1"),
        # a refused allocation costs that frame its upscale and is asked for again at the next
        (("fail", "600"), "made 1 destroyed 0 evals 599 ok 599 sets 1 released 1"),
    ],
)
def test_the_dlss_evaluations_share_one_parameter_object(eval_exe: Path, args: tuple[str, str], want: str) -> None:
    assert srccut.run(eval_exe, *args).stdout.strip() == want
