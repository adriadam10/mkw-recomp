"""The temporal upscaler with the scene in chunks (runtime/gfx/vk/exec/vk_temporal.c vk_tmp_in_order, blend_note, cam_key, capture_camera), cut from the real source: a submission may go in chunks only once an upscale showed the SMAA blend's program (one made again later is known by its key when the walk meets it) and before the blend of its own frame, and the frame's camera is the first pass's of the largest size in whatever order the chunks record them.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_temporal_par.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_temporal.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void *VkImage;
typedef int PlatMutex;
#define plat_mutex_lock(m) ((void)(m))
#define plat_mutex_unlock(m) ((void)(m))
#define VK_IMAGE_ASPECT_DEPTH_BIT 2
#define CAM_ROWS 27
#define CAM_BYTES 0x700
enum { VK_TMP_OFF, VK_TMP_FSR4 = 3 };
typedef struct { VkImage image; int format, aspect, usage; uint32_t w, h; void *tex; } Img;
typedef struct { int usage; } TexImg;
typedef struct { uint64_t addr, size; } p_bind_buf;
typedef struct {
    p_bind_buf ubo[1][2];
    struct { VkImage image; int format; TexImg *img; uint32_t width, height; } depth;
    uint32_t pass_w, pass_h;
    uint64_t fence;
} VkExec;
static PlatMutex tlock;
static __thread int in_chunk;
static unsigned split_views;
static struct {
    int engine, rest, right, done, cam_ok;
    VkImage jdepth, smaa_out;
    uint64_t cam_key;
    float cam[CAM_ROWS * 4];
    Img depth;
} T = {.engine = VK_TMP_FSR4};
static int engine_now(void) { return T.rest ? VK_TMP_OFF : T.engine; }
static int rt_ab(void) { return 0; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static int rt_knob(const char *name, const char *def) { (void)name; return def[0] == '1'; }
static uint64_t op_pos;
static uint64_t vk_exec_op_pos(void) { return op_pos; }
static const uint8_t *vk_usnap_peek(uint64_t a, uint64_t n, uint64_t al) { (void)a, (void)n, (void)al; return NULL; }
static void vk_st_rows(const uint8_t *b, size_t n, uint8_t *out) { memcpy(out, b, n); }

// A program: its serial and whether its fragment shader is the SMAA blend's (-1: it has none)
typedef struct { uint64_t serial; int blend; } prog_t;
typedef struct { int blend; } GfxShader;
typedef struct { int x; } GfxShaderAnswers;
#define NVN_STAGE_FS 1
static int lookups;
static int find_stage(const prog_t *p, int st, const uint8_t **ctl, const uint8_t **code) {
    (void)st, *ctl = *code = (const uint8_t *)&p->blend;
    return p->blend >= 0;
}
static const GfxShader *gfx_shader_get(const uint8_t *ctl, const uint8_t *code, const GfxShaderAnswers *a) {
    (void)code, (void)a, lookups++;
    return (const GfxShader *)ctl;
}
static int smaa_pass(const GfxShader *fs) { return fs->blend ? 3 : 0; }

#include "order.inc"
#include "camera.inc"

static float blocks[8][CAM_ROWS * 4];
static void pass(int block, uint64_t fence, uint64_t pos, uint32_t w, uint32_t h) {
    VkExec ex = {.pass_w = w, .pass_h = h, .fence = fence};
    ex.ubo[0][1] = (p_bind_buf){(uintptr_t)blocks[block], CAM_BYTES};
    ex.depth.image = (VkImage)(uintptr_t)(block + 1), ex.depth.width = w, ex.depth.height = h;
    op_pos = pos;
    capture_camera(&ex);
}
static void camera(const char *what) {
    printf("%s: %d, depth %d\n", what, (int)T.cam[0], (int)(uintptr_t)T.depth.image - 1);
    T.cam_ok = 0, T.cam_key = 0;
}

static int is_blend(uint64_t serial, int blend) {
    prog_t p = {serial, blend};
    return vk_tmp_blend_prog(&p);
}

int main(void) {
    printf("no blend seen: %d\n", vk_tmp_in_order());
    blend_note(77), blend_note(77);
    printf("known: %d %d %d\n", is_blend(77, 0), is_blend(78, 0), is_blend(0, 1));
    lookups = 0;
    int first = is_blend(79, 1), again = is_blend(79, 1);
    printf("made again: %d, then %d with %d lookup\n", first, again, lookups);
    lookups = 0;
    first = is_blend(78, 0), again = is_blend(80, -1);
    printf("other programs: %d %d with %d lookups\n", first, again, lookups);
    printf("no upscale in the last frame: %d\n", vk_tmp_in_order());
    T.jdepth = &T;
    printf("the scene: %d\n", vk_tmp_in_order());
    T.smaa_out = &T;
    printf("after the blend: %d\n", vk_tmp_in_order());
    T.smaa_out = NULL, T.done = 1;
    printf("after the upscale: %d\n", vk_tmp_in_order());
    T.done = 0, T.right = 1;
    printf("the right eye: %d\n", vk_tmp_in_order());
    T.right = 0, T.jdepth = NULL, T.rest = 1;
    printf("at rest: %d\n", vk_tmp_in_order());
    for (int i = 0; i < 8; i++) blend_note(100 + (uint64_t)i);
    printf("eight programs later: %d %d\n", is_blend(77, 0), is_blend(107, 0));

    for (int i = 0; i < 8; i++) blocks[i][0] = (float)i;
    frame_fence = 10;
    pass(1, 11, 5, 640, 360), pass(2, 12, 100, 2560, 1440), pass(3, 12, 900, 2560, 1440), pass(4, 12, 950, 1280, 720);
    camera("in order");
    pass(4, 12, 950, 1280, 720), pass(3, 12, 900, 2560, 1440), pass(1, 11, 5, 640, 360), pass(2, 12, 100, 2560, 1440);
    camera("out of order");
    pass(5, 13, 1, 2560, 1440), pass(6, 12, 5000, 2560, 1440);
    camera("an earlier submission");
    return 0;
}
"""


def test_only_the_scene_goes_in_chunks_and_its_camera_does_not_depend_on_their_order(tmp_path: Path) -> None:
    order = srccut.between(SOURCE, "#define BLENDS 8", "void vk_tmp_viewport(")
    camera = srccut.between(SOURCE, "static uint64_t cam_key(", "static int run_upscaler(VkExec *ex, const Img *color, const Img *out, unsigned view, int via_draw);")
    exe = srccut.build(tmp_path, HARNESS, {"order.inc": order, "camera.inc": camera}, flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "no blend seen: 1",
        "known: 1 0 0",
        "made again: 1, then 1 with 1 lookup",
        "other programs: 0 0 with 0 lookups",
        "no upscale in the last frame: 1",
        "the scene: 0",
        "after the blend: 1",
        "after the upscale: 1",
        "the right eye: 1",
        "at rest: 0",
        "eight programs later: 0 1",
        "in order: 2, depth 2",
        "out of order: 2, depth 2",
        "an earlier submission: 6, depth 6",
    ]
