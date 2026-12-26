"""A race's HUD apart from its scene for a VR headset (runtime/gfx/vk/exec/vk_stereo_hud.c), its two decisions cut from the source.

- the HUD begins where the texture that the last draw reads is drawn into for the second time: a race's own order of
  targets (its scene, antialiasing, the last pass, the HUD, the window's picture)
- a frame whose last texture is drawn into once has no HUD that can be told apart, nor one with nothing before the
  window's picture
- the HUD's blending over an empty picture: its colours multiplied by its alpha, laid over a scene, give what the game's
  own blending gives, for draws over it, glows and draws that replace it
- its images are made under a lock and come out the same in whatever order the eyes' threads record: a Grand Prix's first frame
  ended in vmaCreateImage with both eyes making the same one (26/12/2026)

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
    uint64_t frame;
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


RECORD = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uintptr_t VkImage, VmaAllocation, VkCommandBuffer;
typedef int VkFormat, VkResult;
typedef struct { int id; } tex_t;
typedef struct { VkImage image; } VkTexImage;
typedef struct { int n; const tex_t *color[8]; } p_set_rt;
typedef struct { VkImage image; VkFormat format; uint32_t level, base_layer, width, height, samples; uint8_t is3d, blocks; int nvn_format;
                 const VkTexImage *img; } VkExecTarget;
typedef struct { VkCommandBuffer cb; int eye, hud, pend_clr_mask, rt_resolved, recorded; p_set_rt rt; VkExecTarget color[8]; } VkExec;
typedef struct { int color, planes, one, base, count; } VkImageSubresourceRange;
typedef struct { struct { float float32[4]; } f; } VkClearColorValue;
typedef struct { struct { int a, l, b, n; } srcSubresource, dstSubresource; struct { uint32_t w, h, d; } extent; } VkImageCopy;
typedef struct { VkImage image; VkFormat format; uint32_t w, h; } VkStPicture;
typedef struct { VkImage img; VmaAllocation alloc; VkFormat fmt; uint32_t w, h, layers; int fresh; } Own;
typedef int PlatMutex;
enum { SETS = 6, VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_LAYOUT_GENERAL = 1, VK_FORMAT_R16G16B16A16_SFLOAT = 97, NVN_FORMAT_RGBA16F = 3 };
static struct Set { VkImage canvas; Own scene, hud; int have; uint64_t frame; } set[SETS];
static PlatMutex set_lock;
static struct { const void *at; const tex_t *tex, *canvas; uint64_t frame; } H;
static VkTexImage canvas = {7};
static int made, unlocked;
static void plat_mutex_lock(PlatMutex *m) { ++*m; }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static const VkTexImage *vk_texture_get(const tex_t *t) { (void)t; return &canvas; }
static void own_drop(Own *o) { memset(o, 0, sizeof *o); }
static int own_make(Own *o, VkFormat fmt, uint32_t w, uint32_t h, uint32_t layers) {
    if (!set_lock) unlocked++;
    if (o->img && o->fmt == fmt && o->w == w && o->h == h) return 1;
    *o = (Own){.img = (VkImage)(100 + ++made), .fmt = fmt, .w = w, .h = h, .layers = layers, .fresh = 1};
    return 1;
}
static void ready(VkExec *ex, Own *o) { if (o->fresh) printf("%s:%s ", ex->eye == 2 ? "right" : "left", o->layers == 2 ? "scene" : "hud"); o->fresh = 0; }
static int wanted(void) { return 1; }
static void vk_exec_flush_clears(VkExec *ex) { (void)ex; }
static void vk_exec_pass_end(VkExec *ex) { (void)ex; }
static void vk_exec_barrier(VkExec *ex) { (void)ex; }
static void resolve_rt(VkExec *ex) { ex->color[0] = (VkExecTarget){.image = 50, .format = 122, .width = 64, .height = 32, .samples = 1}; }
#define vkCmdCopyImage(...) ((void)c)
#define vkCmdClearColorImage(...) ((void)none, (void)all)
#include "set.inc"
#include "walk.inc"
int main(int argc, char **argv) {   /* the order of recording: l and r an eye's beginning, h a later chunk of the right eye's HUD, n a frame */
    static tex_t scene;
    p_set_rt r = {.n = 1, .color = {&scene}};
    H.at = &r, H.tex = &scene, H.canvas = &scene, H.frame = 1;
    (void)argc;
    for (const char *c = argv[1]; *c; c++) {
        VkExec ex = {.eye = *c == 'l' ? 1 : 2, .rt = r};
        if (*c == 'n') { H.frame++; continue; }
        if (*c != 'h') { vk_st_hud_begins(&ex, &r); continue; }
        ex.hud = 1;
        resolve_rt(&ex);
        vk_st_hud_target(&ex, &ex.color[0]);
        printf("%s ", ex.color[0].image == set[0].hud.img ? "apart" : "scene");
    }
    VkStPicture a, b;
    printf("| made %d unlocked %d shown %d\n", made, unlocked, vk_st_hud_pictures(canvas.image, &a, &b));
}
"""


@pytest.fixture(scope="module")
def record(tmp_path_factory):
    cuts = {"set.inc": srccut.between(SOURCE, "static struct Set *set_find(", "static void ready("),
            "walk.inc": srccut.between(SOURCE, "int vk_st_hud_begins(", "// What a draw leaves")
            + srccut.function(SOURCE, "int vk_st_hud_pictures(")}
    exe = srccut.build(tmp_path_factory.mktemp("record"), RECORD, cuts, flags=("-std=gnu11", "-Wall"))
    return lambda order: srccut.run(exe, order).stdout.strip()


@pytest.mark.parametrize("order", ["lrh", "rlh", "hrl", "hlr"])
def test_the_images_do_not_depend_on_which_eye_is_recorded_first(record, order):
    done, _, end = record(order).partition("| ")
    assert end == "made 2 unlocked 0 shown 1"
    assert sorted(done.split()) == ["apart", "left:scene", "right:hud"], "each image's first barrier in the commands that run first"


def test_an_older_frames_panel_is_not_shown(record):
    assert record("lrn").endswith("shown 0")
    assert record("lrnlr").endswith("made 2 unlocked 0 shown 1")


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
