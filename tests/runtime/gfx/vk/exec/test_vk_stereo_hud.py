"""A race's HUD apart from its scene for a VR headset (runtime/gfx/vk/exec/vk_stereo_hud.c), its two decisions cut from the source.

- the HUD begins where the texture that the last draw reads is drawn into for the second time: a race's own order of
  targets (its scene, antialiasing, the last pass, the HUD, the window's picture)
- a frame whose last texture is drawn into once has no HUD that can be told apart, nor one with nothing before the
  window's picture
- the HUD's blending over an empty picture: its colours multiplied by its alpha, laid over a scene, give what the game's
  own blending gives, for draws over it, glows and draws that replace it

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_stereo_hud.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_stereo_hud.c"

PLAN = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { int id; } tex_t;
typedef struct { int n; const tex_t *color[8]; } p_set_rt;
enum { RUNS = 16 };
#define rt_log(...) ((void)0)
static int wanted(void) { return 1; }
static struct {
    struct { const void *at; const tex_t *tex; } run[RUNS];
    unsigned n;
    const void *at;
    const tex_t *tex, *canvas;
} H;
#include "plan.inc"
int main(int argc, char **argv) {   /* the texture of each target in turn; the last one is presented */
    static tex_t t[64];
    static p_set_rt r[64];
    vk_st_hud_plan_begin();
    for (int i = 1; i < argc; i++) r[i].n = 1, r[i].color[0] = &t[atoi(argv[i])], vk_st_hud_plan_rt(&r[i]);
    vk_st_hud_plan_end(&t[atoi(argv[argc - 1])]);
    printf("%d\n", H.at ? (int)((const p_set_rt *)H.at - r) : 0);
}
"""

BLEND = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
enum { NVN_BLEND_FUNC_ZERO = 1, NVN_BLEND_FUNC_ONE = 2, NVN_BLEND_FUNC_SRC_ALPHA = 5, NVN_BLEND_FUNC_ONE_MINUS_SRC_ALPHA = 6,
       NVN_BLEND_EQUATION_ADD = 1 };
typedef struct { uint64_t target : 3, src_rgb : 7, dst_rgb : 7, src_a : 7, dst_a : 7, eq_rgb : 3, eq_a : 3; } blend_st;
#include "blend.inc"
static double f(int k, double a) { return k == 1 ? 0 : k == 2 ? 1 : k == 5 ? a : 1 - a; }
int main(int argc, char **argv) {   /* scene, then for each draw its two factors, colour and alpha */
    double scene = atof(argv[1]), c = 0, a = 0, want = scene;
    for (int i = 2; i + 3 < argc; i += 4) {
        blend_st b = {.src_rgb = (unsigned)atoi(argv[i]), .dst_rgb = (unsigned)atoi(argv[i + 1]), .src_a = 1, .dst_a = 2, .eq_rgb = 1, .eq_a = 1};
        double sc = atof(argv[i + 2]), sa = atof(argv[i + 3]);
        want = sc * f(b.src_rgb, sa) + want * f(b.dst_rgb, sa);
        vk_st_hud_blend(&b);
        c = sc * f(b.src_rgb, sa) + c * f(b.dst_rgb, sa);
        a = sa * f(b.src_a, sa) + a * f(b.dst_a, sa);
    }
    printf("%.9f %.9f\n", c + (1 - a) * scene, want);
}
"""


@pytest.fixture(scope="module")
def plan(tmp_path_factory):
    cut = srccut.between(SOURCE, "void vk_st_hud_plan_begin(", "// ---- the images")
    exe = srccut.build(tmp_path_factory.mktemp("plan"), PLAN, {"plan.inc": cut}, flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))
    return lambda *targets: int(srccut.run(exe, *map(str, targets)).stdout)


def test_hud_begins_at_the_second_time_the_last_texture_is_drawn(plan):
    # scene 1, bright parts 2, antialiasing 3 and 4, the finished scene 5, the HUD 5, the window's picture 6
    assert plan(1, 2, 3, 4, 5, 5, 6) == 6
    assert plan(1, 2, 3, 4, 5, 5, 5, 6) == 6, "a HUD in two parts begins at the first"
    assert plan(1, 2, 3, 4, 5, 7, 5, 6, 6) == 7, "with a texture of its own in between"


def test_no_hud_to_tell_apart(plan):
    assert plan(1, 2, 3, 6) == 0
    assert plan(6) == 0


def test_only_the_last_targets_count(plan):
    assert plan(5, *range(10, 40), 5, 6) == 0, "the same texture long before is another use of it"


@pytest.mark.parametrize(
    "draws",
    [
        [(5, 6, 0.8, 0.25)],
        [(5, 6, 0.8, 0.25), (5, 6, 0.1, 0.5), (2, 6, 0.3, 0.6)],
        [(5, 6, 0.8, 0.25), (5, 2, 0.4, 0.5)],
        [(5, 6, 0.8, 0.25), (2, 1, 0.7, 1.0), (5, 6, 0.2, 0.3)],
    ],
)
def test_the_panel_over_the_scene_is_the_games_picture(tmp_path, draws):
    cut = srccut.function(SOURCE, "void vk_st_hud_blend(")
    exe = srccut.build(tmp_path, BLEND, {"blend.inc": cut}, flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))
    got, want = map(float, srccut.run(exe, "0.6", *(str(v) for d in draws for v in d)).stdout.split())
    assert got == pytest.approx(want, abs=1e-6)
