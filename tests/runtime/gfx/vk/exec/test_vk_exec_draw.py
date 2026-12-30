"""Draw-side decisions of runtime/gfx/vk/exec/vk_exec_draw.c that need no GPU, cut from the real source:

- cs_answers: the compute program's TEX/IMG bindings with an integer-format view bound are read as integer images
  (a float image over an integer view is undefined; Intel Arc drew the race black, #64, 4d8830fb); arrays, bindings
  past 63, unbound slots and buffer textures are left as float, and MKW_INT_IMAGES=0 keeps them all float.
- the shadow-map census (MKW_SHADOW_DRAWS): runs of draws into a shadow map and its distinct maps (8 at most) are
  counted; a second run is published to the queue order at once, on the replay thread only. The walk of a submission
  in chunks takes the census and commits it only if the frame did not turn over meanwhile (#600: chunk threads only
  read it). vk_exec_frame_views answers with the runs of the frame being recorded, never an older frame's.
- feedback_prepare / feedback_scan / FeedMemo: early-outs when !fb_dirty && !fbl_mask && !dopt_img; keys FeedMemo by
  texture id (bits 0..19) so sampler-only handle changes hit without re-querying sampled_sub; memoizes feedback_scan
  on fs_tex_serial rather than tex_serial.
- ph_textures: a texture noted since the last barrier is not asked about again (vk_exec_passhz.c ph_period), until its
  slot is registered again or it was written.
- find_stage: a program's shaders are looked up once per serial, also with the 900 programs of a busy frame, and a
  program without a serial (released), one pushed out of its set and one given new shaders get the right answer.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_draw.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_draw.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_exec.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define NVN_STAGE_CS 5
enum { GFX_RES_TEX = 1, GFX_RES_IMG = 2 };
enum { GFX_TYPE_FLOAT, GFX_TYPE_UINT, GFX_TYPE_SINT };
static const char *cfg_get(const char *k) { return getenv(k); }
typedef struct { int32_t binding, slot; uint16_t type; uint16_t count; } GfxShaderRes;
typedef struct { uint64_t img_uint, img_sint; } GfxShaderAnswers;
typedef struct GfxShader GfxShader;
typedef struct { uint64_t img[8][32], tex[8][128]; struct { const void *depth; } rt; int shadow; } VkExec;

// the program's resources and the format each bound handle has: uint for handles 0x1xx, sint for 0x2xx
static const GfxShaderRes tex_res[] = {
    {0, 0, 3, 1},     // 2D, uint view
    {1, 1, 3, 1},     // 2D, float view
    {2, 2, 2, 1},     // buffer texture: left as float
    {3, 3, 0x103, 4}, // array: left
    {70, 4, 3, 1},    // binding past 63: left
    {5, -1, 3, 1},    // no slot
};
static const GfxShaderRes img_res[] = {{8, 0, 3, 1}, {9, 1, 3, 1}, {10, 40, 3, 1}};   // slot 40: past the images
static int gfx_shader_resources(const GfxShader *s, int kind, const GfxShaderRes **res) {
    (void)s;
    *res = kind == GFX_RES_IMG ? img_res : tex_res;
    return kind == GFX_RES_IMG ? 3 : 6;
}
static int vk_exec_res_numeric(uint64_t h, const GfxShaderRes *r, int storage) {
    (void)r, (void)storage;
    return h >> 8 == 1 ? GFX_TYPE_UINT : h >> 8 == 2 ? GFX_TYPE_SINT : GFX_TYPE_FLOAT;
}

#include "shadow_h.inc"
static VkExecShadow SH;
static int qo_few = 5, in_chunk;
static uint64_t frame_now = 1;
#define vk_exec_presented frame_now
static int vk_exec_in_chunk(void) { return in_chunk; }
static void nvn_qorder_views(int runs) { printf("views %d\n", runs); }
static void shadow_init(void) {}
static void shadow_frame(void) { if (SH.frame != frame_now) memset(&SH, 0, sizeof SH), SH.frame = frame_now; }
static int shadow_is(const VkExec *ex) { return ex->shadow; }

#include "draw.inc"

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    static VkExec ex;
    if (!strcmp(s, "answers")) {
        ex.tex[NVN_STAGE_CS][0] = 0x101, ex.tex[NVN_STAGE_CS][1] = 0x5, ex.tex[NVN_STAGE_CS][2] = 0x101;
        ex.tex[NVN_STAGE_CS][3] = 0x101, ex.tex[NVN_STAGE_CS][4] = 0x101;
        ex.img[NVN_STAGE_CS][0] = 0x201, ex.img[NVN_STAGE_CS][1] = 0x102;
        GfxShaderAnswers a = {0, 0};
        cs_answers(&ex, (const GfxShader *)&ex, &a);   // any program: its resources are the tables above
        printf("uint %#llx sint %#llx\n", (unsigned long long)a.img_uint, (unsigned long long)a.img_sint);
    }
    if (!strcmp(s, "census")) {   // shadow, shadow (same run), other, shadow (2nd run), 10 maps in a 3rd run
        static int depth[10];
        int seq[] = {1, 1, 0, 1, 0};
        for (int i = 0; i < 5; i++) ex.shadow = seq[i], ex.rt.depth = &depth[0], shadow_count(&SH, &ex, ex.shadow, 1);
        for (int i = 0; i < 10; i++) ex.shadow = 1, ex.rt.depth = &depth[i], shadow_count(&SH, &ex, 1, 1);
        printf("runs %d maps %d qo_few %d\n", SH.runs, SH.nmaps, qo_few);
    }
    if (!strcmp(s, "views")) {   // two views, then a frame without a draw
        int none = vk_exec_frame_views();
        shadow_frame();
        for (int i = 0; i < 3; i++) ex.shadow = i != 1, shadow_count(&SH, &ex, ex.shadow, 0);
        int two = vk_exec_frame_views();
        frame_now++;
        int next = vk_exec_frame_views();
        printf("before %d, split %d, next %d\n", none, two, next);
    }
    if (!strcmp(s, "walk")) {   // argv[2]: the frame turns over during the walk
        VkExecShadow c;
        vk_exec_shadow_walk(&c, NULL, VK_SHADOW_BEGIN);
        ex.shadow = 1, vk_exec_shadow_walk(&c, &ex, VK_SHADOW_DRAW);
        ex.shadow = 0, vk_exec_shadow_walk(&c, &ex, VK_SHADOW_DRAW);
        ex.shadow = 1, vk_exec_shadow_walk(&c, &ex, VK_SHADOW_DRAW);
        printf("walk runs %d, census %d\n", c.runs, SH.runs);
        if (argc > 2) frame_now++, shadow_frame();
        vk_exec_shadow_walk(&c, NULL, VK_SHADOW_COMMIT);
        printf("committed census %d\n", SH.runs);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "shadow_h.inc": srccut.between(HEADER, "typedef struct {\n    uint64_t frame;", "void vk_exec_shadow_walk("),
        "draw.inc": srccut.function(SOURCE, "static void cs_answers(")
        + srccut.function(SOURCE, "static void shadow_count(")
        + srccut.function(SOURCE, "void vk_exec_shadow_walk(")
        + srccut.function(SOURCE, "int vk_exec_frame_views("),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_draw"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str, **env: str) -> list[str]:
    old = {k: os.environ.pop(k, None) for k in ("MKW_INT_IMAGES", *env)}
    os.environ.update(env)
    try:
        r = srccut.run(exe, *args)
    finally:
        for k, v in old.items():
            os.environ.pop(k, None)
            if v is not None:
                os.environ[k] = v
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_integer_views_make_integer_images(exe: Path) -> None:
    # texture binding 0 (uint view) and image 9 (uint), image 8 (sint); the rest stay float
    assert out(exe, "answers") == ["uint 0x201 sint 0x100"]


def test_int_images_off_keeps_them_float(exe: Path) -> None:
    assert out(exe, "answers", MKW_INT_IMAGES="0") == ["uint 0 sint 0"]


def test_shadow_census_counts_runs_and_maps(exe: Path) -> None:
    # the second run is published at once (and resets the few-views count); 10 maps, 8 kept
    assert out(exe, "census") == ["views 2", "views 3", "runs 3 maps 8 qo_few 0"]


def test_the_views_are_the_frames_own(exe: Path) -> None:
    assert out(exe, "views") == ["before 0, split 2, next 0"]


def test_the_walk_commits_its_census(exe: Path) -> None:
    assert out(exe, "walk") == ["walk runs 2, census 0", "views 2", "committed census 2"]


FB_HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t VkImage;
enum { NVN_STAGE_FS = 4, GFX_RES_SSBO = 0, GFX_RES_TEX = 1, GFX_RES_IMG = 2, VK_FEEDBACK_OFF = 0, VK_FEEDBACK_LAYOUT = 2 };
typedef struct { int32_t slot; uint16_t count, flags; } GfxShaderRes;
typedef struct GfxShader { int unused; } GfxShader;
typedef struct { int depth_sampled, fb_usage, fb_learned; } VkTexImage;
typedef struct { VkImage image; uint32_t level, base_layer, layers; int is3d; const VkTexImage *img; } VkExecTarget;
typedef struct { VkImage image; uint32_t l0, l1, a0, a1, bound; } SubRange;
typedef struct {
    int in_pass;
    uint32_t pass_ncolor, fb_dirty, fbl_mask;
    VkImage dopt_img;
    VkExecTarget color[8], depth;
    uint64_t tex[8][128];
    const void *fb_fs;
    uint32_t fb_serial, fb_pass, fb_sampled, tex_serial, fs_tex_serial, pass_serial;
} VkExec;

typedef struct { int feedback; } VkCtx;
static VkCtx ctx = {VK_FEEDBACK_LAYOUT};
static VkCtx *vk_ctx(void) { return &ctx; }
static struct { int dopt_restarts, fb_draws, fb_restarts; } vk_exec_frame;
static const GfxShaderRes fs_res[] = {{0, 2, 0}};   // two textures; the second slot is empty at first
static int gfx_shader_resources(const GfxShader *s, int kind, const GfxShaderRes **res) {
    (void)s;
    *res = fs_res;
    return kind == GFX_RES_TEX;
}
static int memo = 1;
static int td_mode(void) { return memo; }
static uint32_t slot_gen = 1;
static uint32_t vk_texture_slots_gen(void) { return slot_gen; }
static uint64_t moved;   // the slots were registered again
static uint64_t token_of(uint64_t h) { return (h & 0xfffff) ? (h & 0xfffff) + 100 + moved : 0; }
static int slot_still(uint32_t *egen, uint64_t etok, uint64_t h, uint32_t gen) {
    if (*egen == gen) return 1;
    uint64_t t = token_of(h);
    if (!t || t != etok) return 0;
    *egen = gen;
    return 1;
}
static int lookups;
static SubRange sampled_sub(uint64_t h) {
    lookups++;
    return (SubRange){.image = (VkImage)(h & 0xfffff), .l0 = 0, .l1 = 1, .a0 = 0, .a1 = 1};
}
static void vk_exec_pass_end(VkExec *ex) { ex->in_pass = 0; }
static void vk_exec_pass_begin(VkExec *ex) { ex->in_pass = 1; ex->fb_dirty = 0; ex->pass_serial++; }
static void rt_fatal(const char *f, ...) { puts(f), exit(9); }
static uint64_t ph_period = 1;
static int asked;
static VkImage written;   // what vk_exec_passhz.c is asked, and the image it says was written
static int ph_sample(const SubRange *s, uint64_t *noted) {
    assert(s->image);
    if (s->image != written) *noted = ph_period;
    return asked++, s->image == written;
}
static int ph_stores(void) { return 0; }

#include "fb.inc"

int main(int argc, char **argv) {
    (void)argv;
    static FeedMemo fm_buf[FM_N];
    FM = fm_buf;
    VkExec ex = {.in_pass = 1, .pass_ncolor = 1, .pass_serial = 1};
    ex.color[0] = (VkExecTarget){.image = 0x123, .level = 0, .base_layer = 0, .layers = 1};
    ex.tex[NVN_STAGE_FS][0] = (1ull << 20) | 0x123;
    GfxShader fs = {0};

    // 1. Early-out when !fb_dirty && !fbl_mask && !dopt_img: zero lookups
    assert(feedback_prepare(&ex, &fs) == 0 && lookups == 0);

    // 2. Enable fbl_mask -> feedback_scan runs once and caches in FeedMemo & ex.fb_*
    ex.fbl_mask = 1;
    assert(feedback_prepare(&ex, &fs) == 1 && lookups == 1);

    // 3. Bumping tex_serial alone (VS/IMG bind) does NOT invalidate feedback_scan
    ex.tex_serial++;
    assert(feedback_prepare(&ex, &fs) == 1 && lookups == 1);

    // 4. Same texture id (0x123) with a DIFFERENT sampler in upper bits + fs_tex_serial bump:
    //    feedback_scan re-runs, but FeedMemo hits on id 0x123 -> zero new sampled_sub lookups!
    ex.tex[NVN_STAGE_FS][0] = (7ull << 20) | 0x123;
    ex.fs_tex_serial++;
    assert(feedback_prepare(&ex, &fs) == 1 && lookups == 1);

    // 5. Different texture id (0x456) + fs_tex_serial bump: misses FeedMemo -> lookup runs, no feedback hit
    ex.tex[NVN_STAGE_FS][0] = (7ull << 20) | 0x456;
    ex.fs_tex_serial++;
    assert(feedback_prepare(&ex, &fs) == 0 && lookups == 2);

    // 6. ph_textures asks about a texture once in a period, whatever its sampler, and again in the next one
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 1 && lookups == 2);
    ex.tex[NVN_STAGE_FS][0] = (9ull << 20) | 0x456;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 1);
    ph_period++;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && !ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 2 && lookups == 2);
    // the slot registered again: another texture, not asked about yet
    slot_gen++, moved = 7;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && !ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 3 && lookups == 3);
    // one that was written is asked about until the barrier comes
    ph_period++, written = 0x456;
    assert(ph_textures(&ex, &fs, NVN_STAGE_FS) == 1 && ph_textures(&ex, &fs, NVN_STAGE_FS) == 1 && asked == 5);
    ex.tex[NVN_STAGE_FS][1] = 0x789;   // and beside it one that was not
    assert(ph_textures(&ex, &fs, NVN_STAGE_FS) == 1 && asked == 7 && lookups == 4);
    ex.tex[NVN_STAGE_FS][1] = 0, written = 0, ph_period++;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 8);
    // MKW_TEX_MEMO=0 keeps nothing; =check asks about what was noted too, and stops when that was written after all
    memo = 0;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && !ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 10 && lookups == 6);
    memo = 2;
    assert(!ph_textures(&ex, &fs, NVN_STAGE_FS) && !ph_textures(&ex, &fs, NVN_STAGE_FS) && asked == 12);
    if (argc > 1) written = 0x456, ph_textures(&ex, &fs, NVN_STAGE_FS);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def fb_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    fb = (
        srccut.function(SOURCE, "static uint32_t attached_as(")
        + srccut.between(SOURCE, "#define FM_N", "// One lookup per texture lock")
        + srccut.function(SOURCE, "static FeedMemo *range_of(")
        + srccut.function(SOURCE, "static uint32_t feedback_scan(")
        + srccut.function(SOURCE, "static int ph_textures(")
        + srccut.function(SOURCE, "static uint32_t feedback_prepare(")
    )
    return srccut.build(
        tmp_path_factory.mktemp("vk_exec_draw_fb"),
        FB_HARNESS,
        {"fb.inc": fb},
        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"),
    )


def test_feedback_early_out_and_memo(fb_exe: Path) -> None:
    r = srccut.run(fb_exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
    r = srccut.run(fb_exe, "written")
    assert r.returncode == 9 and "noted since the last barrier" in r.stdout, r.stdout + r.stderr


STAGE_HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { uint64_t data; const void *control; } NVNshaderData;
typedef struct { uint32_t magic, nstage; NVNshaderData sd[6]; uint64_t serial; } prog_t;
enum { VS = 0, FS = 1, CS = 5, MESH = 7 };
static int reads;   // control blocks read for their stage
static int nvn2_program_stage(const uint8_t *control, const uint8_t *code) { (void)code; return reads++, *control; }
static uint32_t said;
static int says;
static void nvn_progw_present(uint64_t serial, uint32_t stages) { (void)serial, said = stages, says++; }

#include "stage.inc"

static const uint8_t vs[2] = {VS, VS}, fs[2] = {FS, FS}, mesh = MESH, code[8];
static _Alignas(64) StageM table[STAGEM_SETS][STAGEM_WAYS];
static prog_t many[900];
#define SHADER(control, n) {(uint64_t)(uintptr_t)&code[n], control}

static int is(const prog_t *p, int stage, const uint8_t *control, int n) {   // the shader n of that control block
    const uint8_t *ctl = NULL, *at = NULL;
    return find_stage(p, stage, &ctl, &at) && ctl == control && at == &code[n];
}
static int none(const prog_t *p, int stage) {
    const uint8_t *ctl, *at;
    return !find_stage(p, stage, &ctl, &at);
}

int main(void) {
    stagem = table;

    // the first shader of a stage serves it; one without a control block or code does not count
    prog_t p = {.nstage = 6, .serial = 1,
                .sd = {SHADER(&fs[0], 0), SHADER(NULL, 1), {0, &mesh}, SHADER(&vs[0], 3), SHADER(&fs[1], 4)}};
    assert(is(&p, FS, &fs[0], 0) && is(&p, VS, &vs[0], 3) && none(&p, MESH) && none(&p, CS) && none(&p, 8) && none(&p, -1));
    assert(reads == 3 && says == 1 && said == (1u << VS | 1u << FS));

    // a program object given other shaders has a new serial, and answers with them
    p = (prog_t){.nstage = 1, .serial = 2, .sd = {SHADER(&mesh, 5)}};
    assert(is(&p, MESH, &mesh, 5) && none(&p, FS) && says == 2 && said == 1u << MESH);

    // released: read again each time, nothing kept or said of it
    p.serial = 0, reads = 0;
    assert(is(&p, MESH, &mesh, 5) && is(&p, MESH, &mesh, 5) && none(&p, VS) && reads == 3 && says == 2);

    // the programs of a busy frame, over two frames: the second one reads no control block
    int n = sizeof many / sizeof *many;
    for (int i = 0; i < n; i++)
        many[i] = (prog_t){.nstage = 2, .serial = 1000 + 13 * (uint64_t)i, .sd = {SHADER(&vs[i & 1], 0), SHADER(&fs[i & 1], 1)}};
    for (int frame = 0; frame < 2; frame++) {
        reads = 0;
        for (int i = 0; i < n; i++) assert(is(&many[i], VS, &vs[i & 1], 0) && is(&many[i], FS, &fs[i & 1], 1));
        assert(reads == (frame ? 0 : 2 * n));
    }

    // one program more than a set holds: the first one entered leaves, is read again and is right
    prog_t s[STAGEM_WAYS + 1];
    uint64_t serial = 100000, set = serial * 0x9E3779B97F4A7C15ull >> 55;
    for (int i = 0; i <= STAGEM_WAYS; i++, serial++) {
        while (serial * 0x9E3779B97F4A7C15ull >> 55 != set) serial++;
        s[i] = (prog_t){.nstage = 1, .serial = serial, .sd = {SHADER(&vs[i & 1], i)}};
        assert(is(&s[i], VS, &vs[i & 1], i));
    }
    reads = 0;
    for (int i = STAGEM_WAYS; i > 0; i--) assert(is(&s[i], VS, &vs[i & 1], i));
    assert(reads == 0 && is(&s[0], VS, &vs[0], 0) && reads == 1);
    puts("ok");
    return 0;
}
"""


def test_a_programs_shaders_are_looked_up_once(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "static void stages_of(", "// Which TEX/IMG bindings of a compute program have")
    exe = srccut.build(tmp_path, STAGE_HARNESS, {"stage.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_the_walk_drops_its_census_when_the_frame_turned_over(exe: Path) -> None:
    assert out(exe, "walk", "turned") == ["walk runs 2, census 0", "committed census 0"]  # #600
