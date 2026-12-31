"""The 2D's scissors and captures on a wider output (#1418): the hook sites of the three versions, and the real
host_ui_scissor / host_ui_capture of patches.c over authored DrawInfo and register fixtures; no game required."""

import math
import re
import subprocess
import sys

import pytest

from test_patches_aspect import LIBM, ROOT, function

sys.path.insert(0, str(ROOT / "recomp"))
import patches  # noqa: E402

# per version: its table, its patch page, the site in ScissorPane's draw and the canvas it reads, the capture's fmov and
# its register
SITES = {
    "1.0.0": ("patches-mkw.txt", 0x3410000, 0x815B2C, 0x33D6BE0, 0x76BB80, 3),
    "1.8.0": ("patches-mkw-180.txt", 0x37F0000, 0x8EB518, 0x37B84B0, 0x2F828C, 5),
    "1.9.0": ("patches-mkw-190.txt", 0x3820000, 0x8BA68, 0x37E9C10, 0x328208, 5),
}


@pytest.mark.parametrize("ver", SITES)
def test_sites_replace_the_scissors_width_and_the_captures_half(ver):
    name, page, scissor, canvas, capture, half = SITES[ver]
    table = patches.load(
        ROOT / "recomp" / name,
        [("main", 0, page), ("subsdk0", 0x5000000, 0), ("subsdk1", 0x6000000, 0), ("sdk", 0x7000000, 0)],
    )
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    hosts = {n: int(v, 16) for n, v in re.findall(r"#define (\w+_HOST) (0x[0-9a-f]+)", source)}
    assert len(hosts) == len(set(hosts.values()))
    for site, original, host in (
        (scissor, 0x1E263A03, "UI_SCISSOR_HOST"),  # fsub s3, s16, s6
        (capture, 0x1E2C1000 | half, "UI_CAPTURE_HOST"),  # fmov s<half>, #0.5
    ):
        k, replacement, guard = table.sites["main"][site]
        assert table.sets[k][0] == "uiproj" and guard == original and len(replacement) == 1
        assert replacement[0] == 0x94000000 | ((page + hosts[host] - site) >> 2 & 0x3FFFFFF)
    version = (ROOT / "runtime/core/boot/version.c").read_text()
    assert f".ui_canvas = {canvas:#x}," in version


@pytest.fixture(scope="module")
def cut(tmp_path_factory):
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    code = r"""
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cpu/cpu.h"
static float aspect_scale;
static uint64_t ui_rally_row;   // host_pane_matrix's (test_patches_hud.py): the pane of the Knockout Tour's row
static struct { uint64_t ui_canvas; uint8_t ui_capture_v[3]; } version = {0, {4, 3, 5}};
#define rt_version() (&version)
static uint64_t rt_main_addr(uint64_t p) { return p; }
static uint64_t frame_step_ticks(void) { return 0; }
static int seqwatch_probe(void) { return 0; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
"""
    code += "\n".join(
        function(source, n) for n in ("ui_cut_stretch", "ui_cut_sides", "host_ui_scissor", "host_ui_capture")
    )
    code += r"""
// scissor: scale outw outh vx0 vx1 cw ch from left right top bottom; from: 0 the game's canvas, 1 the layout's, 2 a unit
// is a pixel
// capture: scale pw ph vw vh cw ch
int main(int argc, char **argv) {
    float a[12] = {0};
    for (int i = 2; i < argc && i < 14; i++) a[i - 2] = strtof(argv[i], 0);
    aspect_scale = a[0];
    Cpu c = {0};
    if (argv[1][0] == 's') {
        static uint64_t draw[6], info[0x40];
        int from = (int)a[7];
        float out[4] = {0, 0, a[1], a[2]}, view[6] = {0, 0, a[3], 0, a[4], a[2]}, canvas[2] = {0}, layout[12] = {0};
        if (from != 2) memcpy(from ? &layout[10] : canvas, &a[5], 8);   // the one not used says nothing
        draw[0] = (uint64_t)(uintptr_t)out, draw[2] = (uint64_t)(uintptr_t)view;
        *(uint8_t *)&draw[5] = from == 2, info[0xc0 / 8] = (uint64_t)(uintptr_t)layout;
        version.ui_canvas = (uint64_t)(uintptr_t)canvas;
        c.x[19] = (uint64_t)(uintptr_t)draw, c.x[20] = (uint64_t)(uintptr_t)info;
        const int reg[4] = {6, 16, 7, 17};
        float s[4], w;
        for (int i = 0; i < 4; i++) memcpy(&c.v[reg[i]], &a[8 + i], 4);
        c.x[22] = 0x5678;
        const char *row = getenv("ROW");
        ui_rally_row = !row ? 0 : !strcmp(row, "this") ? c.x[22] : 0x9abc;
        host_ui_scissor(&c);
        for (int i = 0; i < 4; i++) memcpy(&s[i], &c.v[reg[i]], 4);
        memcpy(&w, &c.v[3], 4);
        if (w != s[1] - s[0]) return 3;   // what the instruction it stands for gave
        printf("%g %g %g %g\n", s[0], s[1], s[2], s[3]);
        return 0;
    }
    float half, w, h;
    memcpy(&c.v[10], &a[1], 4), memcpy(&c.v[9], &a[2], 4), memcpy(&c.v[4], &a[3], 4), memcpy(&c.v[3], &a[4], 4);
    memcpy(&c.v[0], &a[5], 4), memcpy(&c.v[1], &a[6], 4);
    host_ui_capture(&c);
    memcpy(&half, &c.v[5], 4), memcpy(&w, &c.v[0], 4), memcpy(&h, &c.v[1], 4);
    printf("%g %.6g %.6g\n", half, w, h);
}
"""
    root = tmp_path_factory.mktemp("ui-cut")
    (root / "t.c").write_text(code)
    subprocess.run(
        ["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-D_CRT_SECURE_NO_WARNINGS", "-I" + str(ROOT / "runtime"),
         str(root / "t.c"), *LIBM, "-o", str(root / "t.exe")],
        check=True,
    )  # fmt: skip
    return lambda *a: list(map(float, subprocess.check_output([str(root / "t.exe"), *map(str, a)]).split()))


WIDE = 3840 / 1080 / (16 / 9)


def game_cut(lo, hi, out, v0, v1, canvas):
    """The game's sides for canvas lo..hi about the view's middle: the canvas stretched over the whole output, and cut to
    the output (not to the view)."""
    return [min(max((v0 + v1) / 2 + x * out / canvas, 0), out) for x in (lo, hi)]


def inwards(lo, hi):
    """The whole pixels a cut is given: never outside its place, where the list's fade does not reach."""
    return [math.ceil(lo - 0.01), math.floor(hi + 0.01)]


# #1093: one player's character list (S_Scissor_00 of CharaSelect_00) and its fades (P_Cap_00, P_Cap_01), from the layout
@pytest.mark.parametrize("wide", [3440 / 1440, 21 / 9, 32 / 9, 2560 / 1080, 5294 / 2216])
def test_a_list_does_not_show_beside_its_fades(cut, wide):
    scale, unit = wide / (16 / 9), 1280 / 1920 / (wide / (16 / 9))  # the game's output: 1280x720 whatever the window's
    x = game_cut(-908.5, 78.5, 1280, 0, 1280, 1920)
    left, right, _, _ = cut("scissor", scale, 1280, 720, 0, 1280, 1920, 1080, 0, *x, 40, 680)
    assert (left, right) == (round(left), round(right))  # so the game's own rounding leaves them
    assert 640 - 909 * unit <= left <= 640 - 908.5 * unit + 1
    assert 640 + 78.5 * unit - 1 <= right <= 640 + 79 * unit


@pytest.mark.parametrize("source", [0, 1])
@pytest.mark.parametrize("scale", [21 / 9 / (16 / 9), WIDE])
def test_a_list_is_cut_where_its_names_are_drawn(cut, scale, source):
    out = 1920 * scale
    x = game_cut(-800, -220, out, 0, out, 1920)  # the course list of #1418, about these canvas places
    got = cut("scissor", scale, out, 1080, 0, out, 1920, 1080, source, *x, 100, 900)
    assert got == pytest.approx([out / 2 - 800, out / 2 - 220, 100, 900], abs=0.01)  # one unit is one pixel here


@pytest.mark.parametrize("out", [2560, 1280])
def test_each_players_half_is_cut_about_its_own_middle(cut, out):
    """The right half at 32:9; 1.0.0 draws its 2D in 1280x720 and the output stretches it to 2560x720."""
    mid, unit = out * 3 / 4, out / 1920 / 2  # a unit is drawn half as wide as the game takes it to be
    x = game_cut(-440, 440, out, out / 2, out, 1920)  # the character list
    got = cut("scissor", WIDE, out, 720, out / 2, out, 1920, 1080, 0, *x, 100, 600)
    assert got == pytest.approx([mid - 440 * unit, mid + 440 * unit, 100, 600], abs=0.01)
    got = cut("scissor", f"{WIDE}/{WIDE / 2}", out, 720, out / 2, out, 1920, 1080, 0, *x, 100, 600)
    assert got == pytest.approx([*inwards(mid - 440 * unit, mid + 440 * unit), 100, 600], abs=0.01)


def test_a_half_narrower_than_16_9_is_cut_at_full_height(cut):
    """#1093: two players at 21:9. Each half is 840x720 and its 2D is drawn 1080 units high, so a unit is 2/3 of a pixel
    both ways: the game has the height right and takes the width for 1920 units over the output's 1680."""
    wide, unit = 21 / 9 / (16 / 9), 720 / 1080
    x = game_cut(-400, 220, 1680, 840, 1680, 1920)
    got = cut("scissor", wide, 1680, 720, 840, 1680, 1920, 1080, 0, *x, 160, 493)
    assert got == pytest.approx([1260 - 400 * unit, 1260 + 220 * unit, 160, 493], abs=0.01)
    # the copy: the canvas is the whole output's, 1680x720 pixels
    assert cut("capture", wide, 100, 1000, 1680, 720, 1920, 1080) == pytest.approx([0.5, 1680 / unit, 1080], rel=1e-4)
    y = game_cut(-300, 200, 720, 0, 720, 1080)
    got = cut("scissor", f"{wide}/{wide / 2}", 1680, 720, 840, 1680, 1920, 1080, 0, *x, *y)
    x, y = inwards(1260 - 400 * unit, 1260 + 220 * unit), inwards(360 - 300 * unit, 360 + 200 * unit)
    assert got == pytest.approx([*x, *y], abs=0.01)
    # the copy: the canvas is the whole output's, 1680x720; the half's units are 1920 over 840 pixels
    assert cut("capture", f"{wide}/{wide / 2}", 100, 1000, 1680, 720, 1920, 1080) == pytest.approx(
        [0.5, 1680 / unit, 720 / unit], rel=1e-4
    )


def test_sides_on_the_views_edge_stay_there(cut):
    assert cut("scissor", WIDE, 3840, 1080, 0, 3840, 1920, 1080, 0, 0, 3840, 0, 1080) == [0, 3840, 0, 1080]
    left, right, _, _ = cut("scissor", WIDE, 3840, 1080, 0, 3840, 1920, 1080, 0, 0, 1000, 0, 1080)
    assert left == 0 and right == pytest.approx(1920 - 920 / 2)


# #1093: the Knockout Tour's row of rallies is as wide as the canvas and masked at its sides, so it is cut there
@pytest.mark.parametrize("scale", [21 / 9 / (16 / 9), WIDE])
@pytest.mark.parametrize("row,half", [("this", 960), ("another", None)])
def test_the_rallies_row_is_cut_at_the_canvas_sides(cut, monkeypatch, scale, row, half):
    monkeypatch.setenv("ROW", row)
    out = 1920 * scale
    half = half - 1 if half else out / 2  # a pixel inside the masks' sides: the game rounds the cut to whole pixels
    got = cut("scissor", scale, out, 1080, 0, out, 1920, 1080, 0, 0, out, 657, 1080)
    assert got == pytest.approx([out / 2 - half, out / 2 + half, 657, 1080], abs=0.01)


def test_a_canvas_already_as_wide_as_the_output_is_left_alone(cut):
    assert cut("scissor", WIDE, 3840, 1080, 0, 3840, 0, 0, 2, 500, 1500, 10, 90) == [500, 1500, 10, 90]


@pytest.mark.parametrize("scale", [1, 2448 / 1848 / (16 / 9)])
def test_other_outputs_keep_the_games_cut(cut, scale):
    assert cut("scissor", scale, 1920, 1080, 0, 1920, 1920, 1080, 0, 100, 800, 10, 90) == [100, 800, 10, 90]
    assert cut("capture", scale, 100, 1080, 1920, 1080, 1920, 1080) == [0.5, 1920, 1080]


def test_a_capture_takes_the_view_as_wide_as_it_is_drawn(cut):
    assert cut("capture", WIDE, 100, 1080, 3840, 1080, 1920, 1080) == [0.5, 3840, 1080]
    # the view of 1.0.0, 1280x720 whatever the output, also in a player's half
    assert cut("capture", WIDE, 80, 710, 1280, 720, 1920, 1080) == [0.5, 3840, 1080]
    # a capture of the whole canvas keeps the whole view: it is drawn over all of it
    assert cut("capture", WIDE, 1920, 1080, 3840, 1080, 1920, 1080) == [0.5, 1920, 1080]


@pytest.mark.parametrize("height", [540, 1080, 2160])
def test_a_capture_of_a_players_canvas_keeps_their_whole_view(cut, height):
    """#1093: the blur behind a player's settings (Setting_4, and Setting_2, whose second step is 2160 high)."""
    assert cut("capture", 21 / 16, 960, height, 1680, 720, 1920, 1080) == [0.5, 1920, 1080]
