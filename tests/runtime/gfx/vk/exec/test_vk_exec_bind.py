"""The game's pushed constants in the replay's banks (runtime/gfx/vk/exec/vk_exec_bind.c c0_info and c24_info), cut
from the source with replay scratch as a counted arena and vk_c0_fill filling the bank with a marker:

- a compute program reads its pushed constants in c0 from byte 0x10, as many words as its table says, and they are
  part of the bank's cache key (171c247f, #384: photo mode's last step read zeros and wrote black).
- MKW_PUSH_CONST=0 puts zeros back there.
- the push-constant bank c24 holds what the stage pushed, from scratch only when it changed (8169dffa: the docked
  upscale pass sampled a cropped region with a zero scale).
- the vertex and the fragment stage's c0, written over the last draw's, is at each draw what vk_c0_fill (here the real
  one of vk_exec_ubuf.c) makes from nothing, for the shader and for the replay's own reads (ubo_host); a draw with the
  same storage buffers and base instance takes no new range.
- a mesh stage with the task stage's storage buffers gets them at its own place of the bank, not the task stage's.
- a bank made by a submission's first range, which clears what the thread keeps, holds its bytes all the same.
- a texture's descriptor (tex_info_any) is looked up once, and again when its slot, the samplers, or what it is asked
  for change; the layout is that of the moment, and a slot's storage is checked once per submission.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_bind.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_bind.c"
FILL = ROOT / "runtime/gfx/vk/exec/vk_exec_ubuf.c"
HEADER = ROOT / "runtime/gfx/vk/exec/vk_draw_internal.h"

TYPES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves c24_on unused
#pragma GCC diagnostic ignored "-Wunused-function"

typedef uint64_t VkBuffer, VkDeviceSize;
typedef struct { VkBuffer buffer; VkDeviceSize offset, range; } VkDescriptorBufferInfo;
typedef struct { int32_t stage, index; uint64_t addr, size; } p_bind_buf;
typedef struct GfxShader GfxShader;
enum { NVN_C24_BYTES = 256 };
#define VK_C0_BYTES 0x800u
#define NVN_STAGE_VS 0
#define NVN_STAGE_FS 1
#define NVN_STAGE_CS 5
typedef struct {
    p_bind_buf ssbo[8][16], ubo[8][18];
    uint64_t tex[8][128], img[8][32];
    uint8_t c24[2][NVN_C24_BYTES];
} VkExec;
static struct {
    uint8_t c0[3][VK_C0_BYTES];
    VkBuffer c0_buf[3];
    VkDeviceSize c0_off[3];
    int c0_valid[3];
    struct { p_bind_buf ssbo[16], ubo[16]; uint32_t dim[3], binst; uint8_t table[5]; uint64_t tex[128],
             img[32]; uint8_t pc[NVN_C24_BYTES]; } c0_in[3];
    uint8_t c24[3][NVN_C24_BYTES];
    VkBuffer c24_buf[3];
    VkDeviceSize c24_off[3];
    int c24_valid[3];
} B;
static uint32_t c0_dim[3], c0_binst;
static const GfxShader *c0_cs;
static uint8_t table5[5] = {1, 2, 0, 0, 8}, arena[1 << 16];
static size_t used;
static int knob = 1, fresh;   // fresh: the submission's first range is still to come
static const uint8_t *gfx_shader_cs_table(const GfxShader *s) { (void)s; return table5; }
static uint8_t *scratch(VkExec *ex, uint64_t size, VkBuffer *buf, VkDeviceSize *off) {
    (void)ex;
    if (fresh) fresh = 0, memset(&B, 0, sizeof B);   // cb_res_new
    *buf = 1, *off = used, used += size;
    return arena + *off;
}
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return knob; }
static int rt_ab(void) { return 0; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
"""

HARNESS = r"""
static int fills;
static void vk_c0_fill(uint8_t *o, int st, const p_bind_buf *ssbo, const p_bind_buf *ubo, const uint32_t *dim,
                       uint32_t binst, const uint8_t *table, const uint64_t *tex, const uint64_t *img) {
    (void)st, (void)ssbo, (void)ubo, (void)dim, (void)binst, (void)table, (void)tex, (void)img;
    memset(o, 0xee, VK_C0_BYTES), fills++;
}
static void vk_c0_draw(uint8_t *o, int st, const p_bind_buf *ssbo, uint32_t binst) { (void)o, (void)st, (void)ssbo, (void)binst; }
#include "banks.inc"

static VkExec ex;

static void push(int st, uint8_t first) {
    for (int i = 0; i < NVN_C24_BYTES; i++) ex.c24[st == NVN_STAGE_CS][i] = (uint8_t)(first + i);
}

int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "cs")) {   // a dispatch with 8 pushed words, the same again, then other constants
        if (argc > 2) knob = 0;   // MKW_PUSH_CONST=0
        push(NVN_STAGE_CS, 1);
        VkDescriptorBufferInfo a = c0_info(&ex, NVN_STAGE_CS);
        const uint8_t *c0 = arena + a.offset;
        printf("%u %u %u %u %u ", c0[0x0f], c0[0x10], c0[0x2f], c0[0x30], (unsigned)a.range);
        VkDescriptorBufferInfo same = c0_info(&ex, NVN_STAGE_CS);
        push(NVN_STAGE_CS, 100);
        VkDescriptorBufferInfo b = c0_info(&ex, NVN_STAGE_CS);
        printf("%d %u %d\n", same.offset == a.offset, arena[b.offset + 0x10], fills);
    }
    if (!strcmp(s, "c24")) {   // a vertex stage's bank, the same again, then changed
        push(NVN_STAGE_VS, 7);
        VkDescriptorBufferInfo a = c24_info(&ex, NVN_STAGE_VS);
        int ok = !memcmp(arena + a.offset, ex.c24[NVN_STAGE_VS == NVN_STAGE_CS], NVN_C24_BYTES);
        VkDescriptorBufferInfo same = c24_info(&ex, NVN_STAGE_VS);
        push(NVN_STAGE_VS, 9);
        VkDescriptorBufferInfo b = c24_info(&ex, NVN_STAGE_VS);
        printf("%d %u %d %d %u\n", ok, (unsigned)a.range, same.offset == a.offset, b.offset != a.offset,
               arena[b.offset]);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"banks.inc": srccut.between(SOURCE, "static int c24_on(void);", "// The buffer range limits")}
    return srccut.build(tmp_path_factory.mktemp("bind"), TYPES + HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[int]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


def test_compute_push_constants_in_c0_at_0x10(exe: Path) -> None:
    before, first, last, after, size, reused, changed, fills = out(exe, "cs")
    assert (before, first, last, after, size) == (0xEE, 1, 32, 0xEE, 0x800)  # 8 words from 0x10 (#384)
    assert reused == 1 and changed == 100 and fills == 2  # part of the bank's key


def test_push_const_off_puts_zeros_back(exe: Path) -> None:
    assert out(exe, "cs", "off")[1:3] == [0, 0]


def test_c24_holds_what_the_stage_pushed(exe: Path) -> None:
    assert out(exe, "c24") == [1, 256, 1, 1, 9]  # 8169dffa


DRAW_HARNESS = r"""
#include <assert.h>
enum { VK_C0_DISPATCH = 4, TASK = 6, MESH = 7 };
#include "fill.inc"
#include "banks.inc"

static VkExec ex;

static const uint8_t *draw(int st, int fresh_range) {   // the bank a draw's stage reads, checked against one from nothing
    static uint8_t want[VK_C0_BYTES];
    size_t was = used;
    VkDescriptorBufferInfo i = c0_info(&ex, st);
    assert(i.buffer == 1 && i.range == VK_C0_BYTES && used - was == (fresh_range ? VK_C0_BYTES : 0));
    vk_c0_fill(want, st, ex.ssbo[st], ex.ubo[st], c0_dim, c0_binst, NULL, NULL, NULL);
    assert(!memcmp(arena + i.offset, want, VK_C0_BYTES));
    assert(!memcmp(B.c0[st < 2 ? st : 2], want, VK_C0_BYTES));   // what ubo_host reads
    return arena + i.offset;
}
static uint64_t at(const uint8_t *bank, int offset) { uint64_t v; return memcpy(&v, bank + offset, 8), v; }

int main(void) {
    memset(arena, 0xab, sizeof arena), memset(B.c0, 0xcd, sizeof B.c0);   // a bank's first draw finds anything there
    for (int st = 0; st < 2; st++) {
        int table = st == NVN_STAGE_VS ? 0x110 : 0x510;
        p_bind_buf *b = ex.ssbo[st];
        b[0] = (p_bind_buf){st, 0, 0x1234567890ull + st, 0x100}, b[15] = (p_bind_buf){st, 15, 0x7700, 0x40}, c0_binst = 3;
        assert(at(draw(st, 1), table) == 0x1234567890ull + st && at(draw(st, 0), table + 0xf0) == 0x7700);
        b[0] = (p_bind_buf){0}, b[4] = (p_bind_buf){st, 4, 0x9000, 0x20};   // slot 0 unbound, another bound
        assert(!at(draw(st, 1), table) && at(draw(st, 0), table + 0x40) == 0x9000);
        c0_binst = 70;   // another base instance alone
        assert((uint32_t)at(draw(st, 1), 0x644) == 70);
    }
    c0_binst = 3;
    assert((uint32_t)at(draw(NVN_STAGE_VS, 1), 0x644) == 3);   // the vertex stage's bank after the fragment one's

    // a submission's first range is a bank's (MKW_SEG: a segment's draws are filled before any other)
    for (int st = 0; st < 2; st++) ex.ssbo[st][4].addr = 0xa000, fresh = 1, draw(st, 1), draw(st, 0);

    // the task and the mesh stage of a draw with the same buffer bound: each slot says whose it is
    ex.ssbo[TASK][0] = (p_bind_buf){TASK, 0, 0x5000, 0x10}, ex.ssbo[MESH][0] = (p_bind_buf){MESH, 0, 0x5000, 0x10};
    assert(at(draw(TASK, 1), 0x670) == 0x5000 && at(draw(MESH, 1), 0x770) == 0x5000 && at(draw(MESH, 0), 0x670) == 0);

    static uint8_t cs[VK_C0_BYTES];   // a compute stage's fixed tables
    ex.ssbo[NVN_STAGE_CS][2].addr = 0x6000, ex.ubo[NVN_STAGE_CS][3].addr = 0x8000;
    vk_c0_fill(cs, NVN_STAGE_CS, ex.ssbo[NVN_STAGE_CS], ex.ubo[NVN_STAGE_CS], c0_dim, 9, NULL, NULL, NULL);
    assert(at(cs, 0x330) == 0x6000 && at(cs, 0x240) == 0x8000 && !at(cs, 0x640));
    puts("ok");
    return 0;
}
"""


def test_a_draws_constant_bank_is_its_own(tmp_path: Path) -> None:
    fill = srccut.function(HEADER, "static inline int c0_ssbo_base(").replace("inline ", "")
    fill += srccut.between(FILL, "static void c0_table(", "// The inline uniform updates")
    cuts = {"fill.inc": fill, "banks.inc": srccut.between(SOURCE, "static int c24_on(void);", "// The buffer range limits")}
    exe = srccut.build(tmp_path, TYPES + DRAW_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


TEX_HARNESS = r"""
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t VkImage, VkSampler, VkImageView;
typedef enum { VK_IMAGE_LAYOUT_GENERAL = 1, VK_IMAGE_LAYOUT_ATTACHMENT_FEEDBACK_LOOP_OPTIMAL_EXT = 7 } VkImageLayout;
typedef struct { VkSampler sampler; VkImageView imageView; VkImageLayout imageLayout; } VkDescriptorImageInfo;
typedef struct { uint16_t type; } GfxShaderRes;
typedef struct { int nfbl; VkImage fbl_img[9]; } VkExec;
static int pd_on, ru_cap, memo = 1, checked, lookups, checks, scene;
static uint32_t gen = 1, epoch = 1, sgen = 1;
static uint64_t moved;   // the slot was registered again
static VkImage skipped;
static uint64_t plat_cycles(void) { return 0; }
static void vk_texture_lock(void) {}
static void vk_texture_lock_shared(void) {}
static void vk_texture_unlock_shared(void) {}
static int td_mode(void) { return memo; }
static int vk_tmp_hl_redo(void) { return 0; }
static void vk_tmp_hl_seen(VkImage i) { (void)i; }
static void vk_exec_dc_read(VkImage i) { (void)i; }
static void ru_note_tex(uint64_t h, VkImage i, int storage) { (void)h, (void)i, (void)storage; }
static uint32_t vk_texture_slots_gen(void) { return gen; }
static uint32_t vk_texture_epoch(void) { return epoch; }
static uint32_t vk_sampler_gen(void) { return sgen; }
static int vk_tmp_scene_draw(void) { return scene; }
static int vk_tmp_memo_skip(VkImage i) { return i == skipped; }
static const char *cfg_get(const char *name) { (void)name; return NULL; }
static int vk_texture_checked(int id, uint32_t ep) { (void)id, (void)ep; return checked; }
static void vk_texture_by_id_locked(int id, void *view, int *has) { (void)id, (void)view, (void)has, checks++; }
static uint64_t token_of(uint64_t h) { return (h & 0xfffff) + 100 + moved; }
static int slot_still(uint32_t *egen, uint64_t etok, uint64_t h, uint32_t g) {
    if (*egen == g) return 1;
    if (token_of(h) != etok) return 0;
    *egen = g;
    return 1;
}
static int in_fbl(const VkExec *ex, VkImage i) { return ex->fbl_img[0] == i; }
#define rt_fatal(...) (printf(__VA_ARGS__), exit(9))
// what the full lookup gives: the image by the slot, the view by what is asked, the sampler by the handle's upper bits
static VkDescriptorImageInfo full(const GfxShaderRes *r, uint64_t h, int separate, VkImage *image) {
    *image = (h & 0xfffff) * 16 + moved;
    return (VkDescriptorImageInfo){(h >> 20) + 1000 * sgen + (uint64_t)scene, *image * 64 + r->type * 2 + (uint64_t)separate,
                                   VK_IMAGE_LAYOUT_GENERAL};
}
static void tex_info_full(VkExec *ex, const GfxShaderRes *r, uint64_t h, int storage, int separate, VkDescriptorImageInfo *out,
                          VkImage *image) {
    (void)ex, (void)storage;
    lookups++, *out = full(r, h, separate, image);
}
static int tex_info_full_shared(VkExec *ex, const GfxShaderRes *r, uint64_t h, int storage, int separate,
                                VkDescriptorImageInfo *out, VkImage *image) {
    (void)ex, (void)r, (void)h, (void)storage, (void)separate, (void)out, (void)image;
    return 0;
}
#include "tex.inc"

static VkExec ex;
static uint16_t type = 3;
static int separate, storage;
static int ask(uint64_t h) {   // the lookups one draw's binding of h makes, its descriptor checked
    int was = lookups, locked = 0;
    GfxShaderRes r = {type};
    VkImage image, got;
    VkDescriptorImageInfo out, want = full(&r, h, separate, &image);
    got = tex_info_any(&ex, &r, h, storage, separate, &out, &locked);
    assert(got == image && out.sampler == want.sampler && out.imageView == want.imageView);
    assert(out.imageLayout == (ex.nfbl && lookups == was ? VK_IMAGE_LAYOUT_ATTACHMENT_FEEDBACK_LOOP_OPTIMAL_EXT : VK_IMAGE_LAYOUT_GENERAL));
    return lookups - was;
}

int main(void) {
    TD = aligned_block(sizeof *TD * TD_N);
    enum { A = 0x123 };
    assert(ask(A) == 1 && ask(A) == 0 && !checks);
    epoch++;   // another submission: its storage is checked at the first draw that binds it
    assert(ask(A) == 0 && checks == 1 && ask(A) == 0 && checks == 1);
    epoch++, checked = 1;   // unless another thread did
    assert(ask(A) == 0 && checks == 1);
    assert(ask(A | 5ull << 20) == 1 && ask(A | 5ull << 20) == 0 && ask(A) == 0);   // another sampler
    type = 4;
    assert(ask(A) == 1 && ask(A) == 0);
    separate = 1;
    assert(ask(A) == 1 && ask(A) == 0);
    scene = 1;
    assert(ask(A) == 1 && ask(A) == 0);
    type = 3, separate = scene = 0;
    assert(ask(A) == 0);
    sgen++;   // a sampler was registered
    assert(ask(A) == 1 && ask(A) == 0);
    gen++;   // another slot was
    assert(ask(A) == 0);
    gen++, moved = 1;   // this one
    assert(ask(A) == 1 && ask(A) == 0);
    ex.nfbl = 1, ex.fbl_img[0] = A * 16 + moved;   // its image is a target of the open pass in the feedback layout
    assert(ask(A) == 0);
    ex.nfbl = 0;
    assert(ask(A) == 0);
    skipped = 0x77 * 16 + moved;   // the image the upscaler swaps: never kept
    assert(ask(0x77) == 1 && ask(0x77) == 1);
    skipped = 0;   // nor what was given for it, once it is an image like the others
    assert(ask(0x77) == 1 && ask(0x77) == 0);
    for (uint32_t i = 0; i < 1u << 16; i++) type = (uint16_t)i, ask(A);   // eight times the places there are
    storage = 1;
    assert(ask(A) == 1 && ask(A) == 1);
    storage = 0, memo = 0;
    assert(ask(A) == 1 && ask(0) == 1);
    puts("ok");
    return 0;
}
"""


def test_a_textures_descriptor_is_looked_up_once(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define TD_N", "// Whose split-screen part") + srccut.function(SOURCE, "static VkImage tex_info_any(")
    block = srccut.function(ROOT / "runtime/gfx/vk/exec/vk_exec_draw.c", "void *vk_exec_thread_block(")
    harness = TEX_HARNESS.replace('#include "tex.inc"', '#include "tex.inc"\n' + block.replace("vk_exec_thread_block", "aligned_block"))
    r = srccut.run(srccut.build(tmp_path, harness, {"tex.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror")))
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_live_hdr_support(tmp_path: Path) -> None:
    """One consistent set per command buffer, without disturbing viewport, alpha test or point size."""
    cut = srccut.between(SOURCE, "static float hdr_percent(", "// MKW_BIND_STATS=1:")
    cut += srccut.function(SOURCE.with_name("vk_temporal.c"), "static int plain_scale(")
    cut += srccut.function(SOURCE.with_name("vk_temporal.c"), "int vk_tmp_hdr_hud(")
    cut += srccut.function(SOURCE, "static void support_in(")
    harness = r"""
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
enum { SUPPORT_BYTES = 1408, SUP_IN = 6 };
static struct { uint8_t support[SUPPORT_BYTES]; int sup_valid, hdr_ready; float hdr[5]; } B;
enum { NVN_ALPHA_FUNC_ALWAYS = 8 };
typedef struct {
    int in_pass, has_vp, pass_w, pass_h, pass_ncolor, pass_color[1];
    struct { int image; } depth, color[1];
    float vp[1][4], point_size, alpha_ref;
    struct { struct { int alpha_func; } color; } pipe;
} VkExec;
enum { VK_FORMAT_B10G11R11_UFLOAT_PACK32 = 122 };
static int hdr = 1, renodx = 1;
static int gfx_hdr_active(void) { return hdr; }
static int gfx_hdr_renodx(void) { return renodx; }
static struct { int ow, oh; } RT = {3840, 2160};
static struct { int done, screen; } T;
typedef struct { int image; } Img;
static int plain_scale_view(VkExec *ex, const Img *in, const Img *out, unsigned view) {
    (void)ex; (void)in; (void)out;
    return view == 0;
}
static void vk_tmp_scale_rect(const VkExec *ex, float *x, float *y, float *w, float *h) {
    (void)ex; (void)y; (void)h;
    *x *= 1.5f; *w *= 1.5f;
}
static unsigned version, warnings;
static const char *curve = "psychov", *sat = "100", *high = "100", *split = "0", *hud = "100";
static unsigned cfg_version(void) { return version; }
static const char *cfg_value(const char *k) {
    if (!strcmp(k, "MKW_HDR_CURVE")) return curve;
    if (!strcmp(k, "MKW_HDR_SATURATION")) return sat;
    if (!strcmp(k, "MKW_HDR_HIGHLIGHTS")) return high;
    if (!strcmp(k, "MKW_HDR_HUD")) return hud;
    assert(!strcmp(k, "MKW_HDR_COMPARE"));
    return split;
}
#define rt_log(...) (++warnings)
#include "hdr.inc"
int main(void) {
    float in[SUP_IN], prev[SUP_IN], data[SUPPORT_BYTES/4];
    VkExec ex = {.in_pass = 1, .has_vp = 1, .vp = {{0,0,2560,1440}}, .point_size = 2,
                 .alpha_ref = .25f, .pipe.color.alpha_func = 1};
    support_in(&ex, in);
    memcpy(prev, in, sizeof in);
    support_fill((uint8_t *)data, in);
    assert(data[0] == .25f && data[40] == 2560 && data[41] == 1440 && data[348] == 2);
    assert(!data[42] && !data[349] && !data[350] && !data[351]);
    memcpy(B.support, data, sizeof data);
    B.sup_valid = 1;
    support_in(&ex, in);
    assert(!memcmp(prev, in, sizeof in));  // same descriptor signature on draws one and two
    curve = "neutwo"; sat = "0"; high = "150"; split = "50"; version++;
    support_fill((uint8_t *)data, in);
    assert(!memcmp(data, B.support, sizeof data));
    B.sup_valid = B.hdr_ready = 0;
    support_in(&ex, in);
    support_fill((uint8_t *)data, in);
    assert(data[42] == 2 && data[349] == -1 && data[350] == .5f && data[351] == .5f);
    assert(data[43] == 1920);
    ex.vp[0][0] = ex.vp[0][2] = 640;
    support_in(&ex, in);
    support_fill((uint8_t *)data, in);
    assert(data[43] == 1440);
    split = "100"; version++;
    B.hdr_ready = 0;
    support_in(&ex, in);
    support_fill((uint8_t *)data, in);
    assert(data[43] == 1920);
    // Same viewport, different target. The descriptor signature must change with the HUD gain.
    ex.pass_w = 3840; ex.pass_h = 2160; ex.pass_color[0] = VK_FORMAT_B10G11R11_UFLOAT_PACK32;
    ex.pass_ncolor = 1;
    hud = "63"; version++;
    support_in(&ex, in);
    assert(!in[5]);  // still the old command buffer
    B.hdr_ready = 0;
    support_in(&ex, prev);
    support_fill((uint8_t *)data, prev);
    assert(data[38] < -.369f && data[38] > -.371f && data[43] == 1920);
    ex.pass_w = 2560;
    support_in(&ex, in);
    assert(!in[5] && memcmp(in, prev, sizeof in));
    T.screen = ex.color[0].image = 17;  // actual destination trumps the present size
    support_in(&ex, in);
    assert(in[5] == prev[5]);
    ex.pass_w = 3840; ex.color[0].image = 18;
    support_in(&ex, in);
    assert(!in[5]);
    Img src = {17}, dst = {18};
    T.done = 1;
    assert(plain_scale(&ex, &src, &dst));  // final blit changes the destination
    support_in(&ex, in);
    assert(in[5] == prev[5]);
    T.done = T.screen = 0; ex.depth.image = 1;
    assert(plain_scale(&ex, &src, &dst) && !T.screen);  // leave parallel recording alone
    support_in(&ex, in);
    assert(!in[5]);
    ex.depth.image = 0; ex.pass_color[0] = 37;
    support_in(&ex, in);
    assert(!in[5]);
    ex.pass_color[0] = VK_FORMAT_B10G11R11_UFLOAT_PACK32;
    hdr = B.hdr_ready = 0;
    support_in(&ex, in);
    assert(!in[5]);
    hdr = 1; renodx = B.hdr_ready = 0;
    support_in(&ex, in);
    assert(!in[5]);
    renodx = 1; hud = "24";
    curve = "matched"; sat = "bad"; high = "151"; split = "-1"; version++;
    B.hdr_ready = 0;
    support_in(&ex, in);
    support_fill((uint8_t *)data, in);
    assert(data[42] == 1 && !data[349] && !data[350] && !data[351] && !data[38] && warnings == 4);
}
"""
    exe = srccut.build(tmp_path, harness, {"hdr.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    assert srccut.run(exe).returncode == 0
