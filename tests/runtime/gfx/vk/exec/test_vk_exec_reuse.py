"""MKW_REUSE, runtime/gfx/vk/exec/vk_exec_reuse.c, built whole over a model of the replay state (VkExec with the fields
it reads), of the recorder ring's side (vk_rec_reuse.c: a draw's window, its bound-state slots, the emission) and of
the texture, memory and set services, each draw printing whether it came from the cache:

- a draw equal to one of an earlier submission (or of this one) is a hit: its window up to the draw, its sets bound
  again, then the draw. Each key keeps an entry per set of inputs (the frame alternates two sets of buffers), and
  only the vertex streams and slots the draw read are inputs (ru13).
- the key ignores what the replay does not define: a view's padding and an unset field (ru6), a texture initialized
  again over the same memory, the bits around the state objects' fields (ru10); a field, the program or the payload
  changes it.
- a hit needs its handles not destroyed since (rab1-1: SIGSEGV in RADV), the bound state it relied on, its memory at
  the same buffer and offset, its textures and samplers, this submission's uniform copies, none of the attachments it
  samples written now; an entry not hit for 11 submissions goes, a hit keeps it.
- not cached: a draw noted bad (written memory, a storage image, a set without a template), a window the ring refused.
- check: a hit is replayed and its packets compared; store: every draw captured, none reused; off without the draw
  cache, with VRAM mirrors or MKW_REPLAY_PAR.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_reuse.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_reuse.c"
REC_REUSE = ROOT / "runtime/gfx/vk/device/vk_rec_reuse.h"
REUSE_H = ROOT / "runtime/gfx/vk/exec/vk_reuse.h"

HARNESS = r"""
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// ---- the types the file names, with the fields it reads
typedef struct Cb *VkCommandBuffer;
typedef void *VkBuffer, *VkImage, *VkDescriptorSet, *VkImageView, *VkSampler, *VkBufferView;
typedef int VkPipelineBindPoint;
enum { VK_PIPELINE_BIND_POINT_GRAPHICS = 0, VK_PIPELINE_BIND_POINT_COMPUTE = 1 };
typedef struct { VkBuffer buffer; uint64_t offset; } VkMemSpan;
typedef union { uint64_t w[3]; } VkDescSlot;
typedef struct { VkPipelineBindPoint bind_point; void *tpl[4]; } VkPipeInfo;
typedef struct { int id; } VkTexImage;
typedef struct { uint32_t format, width, height, depth; uint16_t swizzle_pad, flags; } nvn_texdesc;
typedef struct { void *mem; nvn_texdesc d; uint32_t serial; } tex_t;
typedef struct {
    uint8_t set_levels, set_layers, set_format, set_target, set_swizzle, set_dsmode, pad1;
    uint16_t base_level, nlevels, min_layer, nlayers;
    uint32_t format, target, dsmode;
    uint8_t swz[4];
} view_t;
typedef struct { int n; tex_t *color[8]; uint8_t has_cview[8]; view_t cview[8]; tex_t *depth; uint8_t has_dview; view_t dview; } p_set_rt;
typedef struct { uint32_t target, src_rgb, dst_rgb, src_a, dst_a, eq_rgb, eq_a, junk; } blend_st;
typedef struct {
    uint32_t color_fmt[8];
    blend_st blend[8];
    struct { uint32_t blend_en, logic_op, alpha_func, junk; } color;
    struct { uint32_t cull, front, mode, offset_en, junk; } poly;
    struct { uint32_t dt, dw, df, st, sf_f, sf_b, fail_f, zfail_f, zpass_f, fail_b, zfail_b, zpass_b, junk; } ds;
    uint32_t vattr[4], vstream[4];
} VkPipeState;
typedef struct { uint64_t addr, size; } p_bind_buf;
typedef struct { uint64_t addr, size, stride; } p_vbuf;
typedef struct { uint64_t serial; } Prog;
typedef struct {
    VkCommandBuffer cb;
    uint64_t recorded;
    uint32_t dirty, fb_dirty;
    p_set_rt rt;
    float vp[16];
    int has_vp;
    int scissor[4], misc;
    uint32_t copy_stride;
    uint64_t tex_pool, samp_pool;
    VkPipeState pipe;
    const Prog *prog;
    int prog_stages, in_pass, render_disabled;
    uint32_t fbl_mask, nfbl;
    VkImage fbl_img[4], dopt_img;
    p_vbuf vbuf[16];
    uint64_t tex[6][32];
    p_bind_buf ssbo[6][16], ubo[6][18];
} VkExec;
typedef struct { uint32_t v[4]; } p_draw;
typedef struct { uint32_t v[5]; } p_draw_idx;
enum { OP_DRAW = 1, OP_DRAW_IDX = 2, VK_EXEC_DIRTY_ALL = 31, RT_TRACE_PERF = 1 };

#include "rec_reuse.inc"
#include "reuse_h.inc"

// ---- the services, as a model
static const char *cfg[8][2];
static const char *cfg_get(const char *k) {
    for (int i = 0; i < 8 && cfg[i][0]; i++)
        if (!strcmp(cfg[i][0], k)) return cfg[i][1];
    return NULL;
}
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("log ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}
static void rt_fatal(const char *fmt, ...) {
    printf("fatal %s\n", fmt);
    exit(3);
}
static int rt_trace = RT_TRACE_PERF, ab = 1, mirror;
#define vk_mirror_on mirror
static int rt_ab(void) { return ab; }
static int draw_cache = 1;
static int vk_pipeline_draw_cache(void) { return draw_cache; }
static int vk_dump_armed;
static int vk_spec_mode(void) { return 0; }
static int vk_spec_census_on(void) { return 0; }
static int vk_pt_enabled(void) { return 0; }
static int vk_pt_draw_mode(void) { return 0; }
static void vk_crumb_draw(VkCommandBuffer cb, const uint8_t *vs, const uint8_t *fs, uint32_t count) {
    (void)cb, printf("  mark a draw of %s\n", vs || fs || count ? "?" : "programs not known");
}
static uint64_t plat_cycles(void) { return 0; }
static int vk_exec_oq_state(void) { return 0; }
static void vk_texture_lock(void) {}
static void vk_texture_unlock(void) {}
static VkTexImage teximg[8];
static int tex_moved;   // the texture slot resolves to another entry
static uint64_t tok = 1;
static const VkTexImage *vk_texture_by_id_locked(int id, view_t *v, int *hv) {
    if (v) memset(v, 0, sizeof *v);
    if (hv) *hv = 0;
    return &teximg[(id + tex_moved) & 7];
}
static uint64_t token_of(uint64_t h) { return h ? tok : 1; }
static uint32_t vk_texture_epoch(void) { return 1; }
static void vk_exec_dc_read(VkImage i) { (void)i; }
static volatile uint64_t vk_destroy_gen;
static uint32_t samp_gen, c0_binst;
static uint32_t vk_sampler_gen(void) { return samp_gen; }
static VkBuffer mem_buf = (VkBuffer)(intptr_t)0x50;
static int vk_mem_resolve(uint64_t a, uint64_t s, VkMemSpan *sp) {
    (void)s;
    sp->buffer = mem_buf, sp->offset = a & 0xfff;
    return 1;
}
static uint32_t vk_exec_streams(const VkExec *ex, const VkPipeInfo *info) { (void)ex, (void)info; return 1; }   // stream 0
static void vk_exec_draw_forget(void) {}
static struct { uint64_t draws; } vk_exec_frame;
static int ubo_ok = 1;
int ru_ubo_ok(VkExec *ex, int st, int slot) { (void)ex, (void)st, (void)slot; return ubo_ok; }
int ru_bind_set(VkExec *ex, const VkPipeInfo *info, uint32_t s, VkDescSlot *ds, uint32_t n, uint32_t i0, uint32_t i1,
                const uint8_t *kind, const uint8_t *kst, const uint8_t *kslot, uint32_t c0, RuSetMemo *rs) {
    (void)ex, (void)info, (void)ds, (void)i0, (void)i1, (void)kst, (void)kslot, (void)c0, (void)rs;
    printf("  bind set %u (%u descriptors, the first of kind %d)\n", s, n, kind[0]);
    return 1;
}

// The ring's side: the bound-state slots, a window of the pipeline bind and the draw.
int rec_slots_on;
static uint64_t slot[REC_SLOTS];
static RecWin *capw;
static int refuse;
static uint32_t pipe_id = 9, drift;
int rec_owned(VkCommandBuffer cb) { (void)cb; return 1; }
int rec_cap_begin(VkCommandBuffer cb, RecWin *w) {
    (void)cb;
    capw = w;
    memcpy(w->before, slot, sizeof slot);
    memset(w->written, 0, sizeof w->written);
    w->nwords = w->nreloc = w->npk = w->npair = 0;
    return 1;
}
int rec_cap_end(void) {   // the replay bound the pipeline (slot 0) and drew
    if (refuse) return 0;
    RecWin *w = capw;
    slot[0] = pipe_id;
    w->written[0] |= 1;
    w->words[0] = 5 | 2ull << 32, w->words[1] = pipe_id, w->words[2] = 17 | 2ull << 32, w->words[3] = 42 + drift;
    w->nwords = 4, w->npk = 2, w->npair = 1, w->pk_pair[0] = 0, w->pk_pair[1] = 1, w->pk_pair[2] = 1;
    w->psl[0] = 0, w->ph[0] = pipe_id;
    return 1;
}
static int why_code = 62;   // why the ring refused: no draw last, or REC_WHY_OP + a pass's op
int rec_cap_why(void) { return why_code; }
const char *rec_op_name(uint32_t op) { return op == 17 ? "Draw" : op == 2 ? "BeginRendering" : "?"; }
int rec_slots_match(const uint8_t *sl, const uint64_t *h, int n) {
    for (int i = 0; i < n; i++)
        if (slot[sl[i]] != h[i]) return 0;
    return 1;
}
void rec_win_emit(VkCommandBuffer cb, const RecWin *w, int from, int to) {
    (void)cb;
    printf("  emit %d..%d:", from, to);
    for (uint32_t at = 0, k = 0; (int)k < to; k++) {
        if ((int)k >= from) printf(" %llu", (unsigned long long)w->words[at + 1]);
        at += (uint32_t)(w->words[at] >> 32);
    }
    printf("\n");
}

#include "reuse.inc"

// ---- the replay
static VkExec EX;
static tex_t tex_a = {(void *)0x1000, {7, 256, 256, 1, 0, 0}, 1}, tex_d = {(void *)0x2000, {9, 256, 256, 1, 0, 0}, 1};
static Prog prog = {100};
static VkPipeInfo info = {VK_PIPELINE_BIND_POINT_GRAPHICS, {(void *)1, (void *)1}};
static int bad;          // what the next replayed draw notes: a RUB_ cause
static uint32_t fbl;     // the attachments it samples

static void setup(void) {
    EX.cb = (VkCommandBuffer)(intptr_t)1, EX.in_pass = 1, EX.prog = &prog;
    EX.rt.n = 1, EX.rt.color[0] = &tex_a, EX.rt.depth = &tex_d, EX.rt.has_cview[0] = 1;
    EX.rt.cview[0].set_layers = 1, EX.rt.cview[0].nlayers = 1;
    EX.vp[2] = 1280, EX.vp[3] = 720, EX.pipe.poly.cull = 1;
    EX.vbuf[0] = (p_vbuf){0x10000, 4096, 16}, EX.vbuf[1] = (p_vbuf){0x20000, 4096, 16};
    EX.tex[0][3] = 0x00103, EX.tex[0][5] = 0x00105, EX.ubo[0][1] = (p_bind_buf){0x30000, 256};
    slot[5] = 77;   // a viewport an earlier draw bound
}

// One draw: from the cache, or replayed with what it resolves noted.
static void draw(uint32_t id) {
    p_draw pd = {{id, 3, 0, 0}};
    if (ru_draw(&EX, OP_DRAW, &pd)) {
        printf("draw %u: hit\n", id);
        return;
    }
    if (ru_cap) {
        VkMemSpan sp = {mem_buf, 0x40};
        VkDescSlot ds[2] = {{{1, 2, 3}}, {{4, 5, 6}}};
        ru_note_slot(0, 0, 3);
        ru_note_tex(EX.tex[0][3], (VkImage)&teximg[3], bad == RUB_STORAGE_IMG);
        ru_note_mem(0x8040, 256, &sp, 1);
        ru_note_desc(0, RUK_UBO, 0, 1);
        ru_note_desc(1, RUK_STABLE, 0, 0);
        info.tpl[0] = bad == RUB_NO_TPL ? NULL : (void *)1;
        ru_note_set(&info, 0, ds, 2, 0, 0, 2);
        if (fbl) ru_note_fbl(fbl);
        if (bad && bad != RUB_STORAGE_IMG && bad != RUB_NO_TPL) ru_note_bad(bad);
    }
    ru_draw_end(&EX);
    printf("draw %u: replayed\n", id);
}
static void submit(void) {
    ru_submission(&EX);
    printf("submission\n");
}

int main(int argc, char **argv) {
    const char *t = argv[1];
    for (int i = 2, n = 0; i < argc && n < 8; i++, n++) {   // KEY=VALUE settings
        char *eq = strchr(argv[i], '=');
        *eq = 0, cfg[n][0] = argv[i], cfg[n][1] = eq + 1;
    }
    if (cfg_get("NO_DRAW_CACHE")) draw_cache = 0;
    setup();
    submit();
    if (!strcmp(t, "hit")) {   // the next frame's equal draw; an equal draw in the same submission
        draw(1);
        submit();
        draw(1), draw(1);
        printf("recorded %llu draws %llu\n", (unsigned long long)EX.recorded, (unsigned long long)vk_exec_frame.draws);
    } else if (!strcmp(t, "inputs")) {
        draw(1);
        submit();
        EX.vbuf[1].addr = 0x21000, EX.tex[0][5] = 0x00106, EX.ssbo[0][0].addr = 0x9000;   // not read
        draw(1);
        EX.vbuf[0].addr = 0x11000;   // the frame's other set of buffers
        draw(1);
        submit();
        draw(1);
        EX.vbuf[0].addr = 0x10000;
        draw(1);
        EX.tex[0][3] = 0x00104;   // the texture it samples
        draw(1);
    } else if (!strcmp(t, "key")) {   // what changes the key
        draw(1);
        submit();
        EX.rt.cview[0].pad1 = 0x5a, EX.rt.cview[0].format = 123;   // padding, an unset field
        tex_a.serial = 2, tex_a.d.swizzle_pad = 7;                  // initialized again over the same memory
        EX.pipe.color.junk = 1, EX.pipe.poly.junk = 2, EX.pipe.ds.junk = 3, EX.pipe.blend[2].junk = 4;
        draw(1);
        EX.pipe.poly.cull = 2;
        draw(1);
        EX.pipe.poly.cull = 1, prog.serial = 101;
        draw(1);
        prog.serial = 100;
        draw(2);
        EX.rt.cview[0].nlayers = 6;
        draw(1);
    } else if (!strcmp(t, "valid")) {   // each thing a hit must find unchanged, one at a time
        for (int k = 0; k < 6; k++) {
            draw(1);
            submit();
            if (k == 0) vk_destroy_gen++;
            if (k == 1) slot[5] = 78;
            if (k == 2) mem_buf = (VkBuffer)(intptr_t)0x51;
            if (k == 3) {   // the slot registered again: a new token, the same entry and view
                tok = 2;
                draw(1);
                tok = 3, tex_moved = 1;   // another texture there
            }
            if (k == 4) samp_gen++;
            if (k == 5) ubo_ok = 0;
            draw(1);
            ubo_ok = 1;
        }
        ru_log();
    } else if (!strcmp(t, "fbl")) {
        fbl = 2;
        draw(1);
        submit();
        EX.fb_dirty = 1;
        draw(1);
        EX.fb_dirty = 2;
        draw(1);
    } else if (!strcmp(t, "stale")) {   // 11 submissions without a hit
        draw(1);
        for (int i = 0; i < 10; i++) submit();
        draw(1);
        for (int i = 0; i < 10; i++) submit();
        draw(1);
        for (int i = 0; i < 11; i++) submit();
        draw(1);
    } else if (!strcmp(t, "bad")) {   // not cached
        int why[] = {RUB_WRITTEN, RUB_STORAGE_IMG, RUB_NO_TPL, -1};
        for (int k = 0; k < 4; k++) {
            bad = why[k] > 0 ? why[k] : 0, refuse = why[k] < 0;
            draw(1);
            submit();
            bad = 0, refuse = 0;
            draw(1);   // still not cached: replayed and captured now
            submit();
            draw(1);
            draw(1);
            submit();
            prog.serial++;   // the next round starts with nothing cached
        }
        refuse = 1, why_code = REC_WHY_OP + 2;   // a pass begun in the window
        draw(1);
        ru_log();
    } else if (!strcmp(t, "check")) {
        draw(1);
        submit();
        draw(1);
        drift = 1;
        draw(1);
        ru_log();
    } else if (!strcmp(t, "plain")) {   // store, off, ab
        draw(1);
        submit();
        draw(1);
        ab = 0;
        draw(1);
        ab = 1, EX.in_pass = 0;
        draw(1);
        ru_log();
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    def after(path: Path, line: str) -> str:
        return path.read_text(encoding="utf-8").split(line + "\n", 1)[1].replace("#pragma once\n", "")

    cuts = {
        "rec_reuse.inc": after(REC_REUSE, '#include "vk.h"'),
        "reuse_h.inc": after(REUSE_H, '#include "vk_exec.h"'),
        "reuse.inc": after(SOURCE, '#include "vk_reuse.h"'),
    }
    return srccut.build(tmp_path_factory.mktemp("exec_reuse"), HARNESS, cuts)


def run(exe: Path, what: str, *cfg: str) -> list[str]:
    r = srccut.run(exe, what, *cfg)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


def draws(exe: Path, what: str, *cfg: str) -> list[str]:
    """Each draw's outcome, with "|" for each submission after the first."""
    out = run(exe, what, *cfg, "MKW_REUSE=1")  # the first setting of a key counts: the case's before the default
    return [
        "|" if line == "submission" else line.split(": ")[1] for line in out[2:] if line.startswith(("draw", "sub"))
    ]


def stats(exe: Path, what: str, *cfg: str) -> str:
    return next(line for line in run(exe, what, *cfg) if line.startswith("log perf: reuse: ") and " draws, " in line)


def test_a_hit_emits_the_state_binds_its_sets_then_draws(exe: Path) -> None:
    out = run(exe, "hit", "MKW_REUSE=1")
    hit = ["  emit 0..1: 9", "  bind set 0 (2 descriptors, the first of kind 1)",
           "  mark a draw of programs not known", "  emit 1..2: 42", "draw 1: hit"]  # fmt: skip
    assert out[2:] == ["draw 1: replayed", "submission", *hit, *hit, "recorded 6 draws 2"]


def test_an_entry_per_set_of_inputs_read(exe: Path) -> None:
    # not read: another vertex stream, texture slot or storage block; read: stream 0 (two sets of buffers), slot 3
    assert draws(exe, "inputs") == ["replayed", "|", "hit", "replayed", "|", "hit", "hit", "replayed"]


def test_the_key_ignores_what_the_replay_does_not_define(exe: Path) -> None:
    # padding, an unset view field, a texture again over its memory, the bits around the state fields: a hit; the
    # cull mode, the program, the payload, the view's layer count: a new key
    assert draws(exe, "key") == ["replayed", "|", "hit", "replayed", "replayed", "replayed", "replayed"]


def test_a_hit_needs_everything_it_relied_on_unchanged(exe: Path) -> None:
    assert draws(exe, "valid") == [
        "replayed", "|", "replayed",  # a handle destroyed since
        "hit", "|", "replayed",  # the bound viewport it relied on
        "hit", "|", "replayed",  # its memory in another buffer
        "hit", "|", "hit", "replayed",  # a new token over the same texture; another texture
        "hit", "|", "replayed",  # the samplers
        "hit", "|", "replayed",  # no uniform copy this submission
    ]  # fmt: skip
    s = stats(exe, "valid", "MKW_REUSE=1")
    for miss in ("destroyed 1", "bound state 1", "memory 1", "texture 1", "samplers 1", "uniform copy 1"):
        assert miss in s


def test_no_hit_while_an_attachment_it_samples_is_written(exe: Path) -> None:
    assert draws(exe, "fbl") == ["replayed", "|", "hit", "replayed"]


def test_an_entry_goes_after_11_submissions_without_a_hit(exe: Path) -> None:
    out = [d for d in draws(exe, "stale") if d != "|"]
    assert out == ["replayed", "hit", "hit", "replayed"]  # after 10, 10 (the hit kept it) and 11


def test_draws_noted_bad_are_not_cached(exe: Path) -> None:
    # written memory, a storage image, a set without a template, a window the ring refused: replayed next time
    assert draws(exe, "bad") == ["replayed", "|", "replayed", "|", "hit", "hit", "|"] * 4 + ["replayed"]
    # a pass's op (2) counted apart from the fallback's code (2)
    assert "log perf: reuse: windows not kept by cause: last 1 BeginRendering 1" in run(exe, "bad", "MKW_REUSE=1")
    s = stats(exe, "bad", "MKW_REUSE=1")
    assert "not cached: window 2, scratch copy 0, written 1" in s
    assert "storage image 1, scratch index 0, no template 1" in s


def test_check_replays_a_hit_and_compares(exe: Path) -> None:
    out = run(exe, "check", "MKW_REUSE=check")
    assert [line for line in out if line.startswith("draw")] == ["draw 1: replayed"] * 3
    assert "log vk_reuse check: a hit's packets differ from its replay: 4/4 words, first difference at word 3 (Draw " \
           "word 1; cached 0x2a, replayed 0x2b)" in out  # fmt: skip
    assert "log perf: reuse check: 1 hits replayed equal, 1 differ, 0 hash drifts" in out


@pytest.mark.parametrize(
    ("cfg", "outcomes", "stored"),
    [
        (["MKW_REUSE=store"], ["replayed", "|", "replayed", "replayed", "replayed"], "3 stored"),
        (["MKW_REUSE=ab"], ["replayed", "|", "hit", "replayed", "replayed"], "1 stored"),  # A blocks, outside a pass
        (["MKW_REPLAY_PAR=2"], ["replayed", "|", "replayed", "replayed", "replayed"], None),
        (["NO_DRAW_CACHE=1"], ["replayed", "|", "replayed", "replayed", "replayed"], None),
    ],
)
def test_modes(exe: Path, cfg: list[str], outcomes: list[str], stored: str | None) -> None:
    assert draws(exe, "plain", *cfg) == outcomes
    out = run(exe, "plain", *cfg, "MKW_REUSE=1")
    if stored:
        assert stored in stats(exe, "plain", *cfg, "MKW_REUSE=1")
    else:
        assert any("vk_reuse: MKW_REUSE needs" in line or "not with VRAM mirrors" in line for line in out)


def test_off_by_default(exe: Path) -> None:
    assert run(exe, "plain") == ["submission", "draw 1: replayed", "submission"] + ["draw 1: replayed"] * 3
