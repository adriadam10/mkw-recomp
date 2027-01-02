"""1.0.0's 3D scene on a wide output (set rendersize, #388) and over 1440 lines (#777): the table's site and the real
hook of patches.c, without the game.

The graphics settings give the GParam's lines 16:9's columns in code, so above 16:9 the scene was drawn at 1280x720 and
stretched to the output. The hook gives the twelve sizes the output's columns before the settings are read. They also cap
every size at 1440 lines, which the hook undoes when more are asked for.
"""

import re
import subprocess
import sys

import buildcache
import pytest

from test_patches_aspect import LIBM, ROOT, function

sys.path.insert(0, str(ROOT / "recomp"))
import patches  # noqa: E402

SITE = 0xC10410


def test_the_site_calls_the_registered_hook():
    table = patches.load(
        ROOT / "recomp/patches-mkw.txt",
        [("main", 0, 0x3410000), ("subsdk0", 0x5000000, 0), ("subsdk1", 0x6000000, 0), ("sdk", 0x7000000, 0)],
    )
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    version = (ROOT / "runtime/core/boot/version.c").read_text()
    index = next(i for i, row in enumerate(table.sets) if row[0] == "rendersize")
    sites = {at: row for at, row in table.sites["main"].items() if row[0] == index}
    assert list(sites) == [SITE]
    _, replacement, guard = sites[SITE]
    host = int(re.search(r"#define RENDER_SIZES_HOST (0x[0-9a-f]+)", source)[1], 16)
    assert "rt_register_host(g->patch_page + RENDER_SIZES_HOST, host_render_sizes)" in source
    assert replacement[0] >> 26 == 0x25  # BL, not a branch that loses the return address
    assert patches.branch_target(replacement[0] ^ 0x80000000, SITE) == table.page + host
    # the call it replaces is the one the hook makes
    replaced = int(re.search(r"\.render_sizes_next = (0x[0-9a-f]+)", version)[1], 16)
    assert patches.branch_target(guard ^ 0x80000000, SITE) == replaced


@pytest.fixture(scope="module")
def hook(tmp_path_factory):
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    defines = "".join(re.findall(r"#define RENDER_(?:SIZES(?:_AT)?|LINES_CAP) .*\n", source))
    code = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cpu/cpu.h"
static float aspect_out, aspect_scale;
static struct { uint64_t render_sizes_next; } version = {0xc10870};
#define rt_version() (&version)
static uint64_t rt_main_addr(uint64_t offset) { return 0x7000000000ull + offset; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static int asked_screen, asked_3d;
static int romfs_resolution_lines(void) { return asked_screen; }
static int romfs_resolution_3d_lines(void) { return asked_3d; }
static uint8_t settings[0x400];
static uint32_t seen;   // the first size when the game's call runs: it must already be the wide one
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, uint64_t x0) {
    if (fn != rt_main_addr(0xc10870) || n != 1 || x0 != c->x[0]) exit(3);
    memcpy(&seen, settings + 0x2d8, 4);
    return c->x[0] = 0x1234;
}
"""
    code += defines + "".join(function(source, n) for n in ("render_sizes_widen", "render_sizes_lift", "host_render_sizes"))
    code += r"""
int main(int argc, char **argv) {
    aspect_out = strtof(argv[1], 0); aspect_scale = aspect_out / (16.0f / 9);
    if (argc == 6) asked_screen = atoi(argv[4]), asked_3d = atoi(argv[5]);
    else if (argc != 4) return 6;
    uint32_t wh[14][2];   // one pair before the twelve and one after: not the hook's
    for (int i = 0; i < 14; i++) wh[i][0] = (uint32_t)atoi(argv[2]), wh[i][1] = (uint32_t)atoi(argv[3]);
    memcpy(settings + 0x2d0, wh, sizeof wh);
    uint64_t object = (uint64_t)(uintptr_t)settings;
    Cpu c = {0};
    c.x[0] = (uint64_t)(uintptr_t)&object;
    host_render_sizes(&c);
    if (c.x[0] != 0x1234) return 4;
    memcpy(wh, settings + 0x2d0, sizeof wh);
    if (seen != wh[1][0]) return 5;
    for (int i = 0; i < 14; i++) printf("%u %u\n", wh[i][0], wh[i][1]);
}
"""
    out = tmp_path_factory.mktemp("render_size")
    (out / "test.c").write_text(code)
    buildcache.build(["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-D_CRT_SECURE_NO_WARNINGS",
         "-I" + str(ROOT / "runtime"), "-I" + str(ROOT / "runtime/cpu"), str(out / "test.c"), *LIBM], out / "test.exe")  # fmt: skip
    return out / "test.exe"


def run(hook, aspect, w, h, *asked):
    lines = subprocess.check_output([str(hook), *map(str, (aspect, w, h, *asked))], text=True).splitlines()
    return [tuple(map(int, line.split())) for line in lines]


@pytest.mark.parametrize(
    "aspect,w,h,cols",
    [
        (21 / 9, 1280, 720, 1680),  # the size the output set makes at 21:9 and 720 lines
        (32 / 9, 2560, 1440, 5120),
        (48 / 9, 2560, 1440, 7680),  # #388's three screens
        (21 / 9, 1968, 1108, 2586),  # 720 / 0.65 lines: 1108 / 9 * 16 rounds down to 1968
        (3440 / 1440, 2560, 1440, 3440),
    ],
)
def test_the_twelve_sizes_take_the_output_columns(hook, aspect, w, h, cols):
    sizes = run(hook, aspect, w, h)
    assert sizes[1:13] == [(cols, h)] * 12
    assert sizes[0] == sizes[13] == (w, h)


@pytest.mark.parametrize("aspect,w,h", [(0, 2560, 1440), (16 / 9, 2560, 1440), (1.6, 2560, 1440), (21 / 9, 2048, 2048)])
def test_other_outputs_and_shapes_keep_their_size(hook, aspect, w, h):
    assert run(hook, aspect, w, h) == [(w, h)] * 14


@pytest.mark.parametrize(
    "aspect,screen,scene,even,odd",
    [
        (0, 2160, 2160, (3840, 2160), (3840, 2160)),  # MKW_RESOLUTION=2160, no upscaler or native
        (0, 2880, 1921, (5120, 2880), (3408, 1917)),  # an upscaler's share, still over the cap
        (0, 2160, 1441, (2560, 1440), (2560, 1440)),  # quality at 2160: the 3D fits, nothing changes
        (0, 1440, 1440, (2560, 1440), (2560, 1440)),
        (0, 0, 0, (2560, 1440), (2560, 1440)),  # MKW_RESOLUTION=original
        (32 / 9, 2160, 2160, (7680, 2160), (7680, 2160)),  # both: the lines first, then their columns
    ],
)
def test_the_capped_sizes_take_the_lines_asked_for(hook, aspect, screen, scene, even, odd):
    sizes = run(hook, aspect, 2560, 1440, screen, scene)
    assert sizes[1:13] == [even, odd] * 6
    assert sizes[0] == sizes[13] == (2560, 1440)


def test_sizes_under_the_cap_are_kept(hook):
    assert run(hook, 0, 1920, 1080, 2160, 2160) == [(1920, 1080)] * 14
