"""The dispatches the game waits for, run as soon as their inputs are ready (MKW_HOIST, runtime/gfx/vk/exec/vk_exec_hoist.c),
cut from the source with a submission of made-up ops: two dispatches at its end read a depth image and a block of constants
and write a block of storage, one of whose pages the game waits for.

They go to the first target change after the last op that matters to them: the pass that draws the depth, also when another
queue's ops come in between; an update of the constants; a copy into the depth; a dispatch that has the block bound. With
nothing to gain, or with the block still bound when they run, they stay. Their writes then count at the new place, and only
the two dispatches are skipped at the old one.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_hoist.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_exec_hoist.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { OP_SET_RT = 1, OP_BIND_UBO, OP_BIND_SSBO, OP_BIND_TEX, OP_BIND_SAMP, OP_BIND_IMG, OP_BIND_VBUF, OP_BIND_PROGRAM, OP_PUSH_CONST,
       OP_SET_TEX_POOL, OP_SET_SAMP_POOL, OP_DISPATCH, OP_DISPATCH_IND, OP_BARRIER, OP_BIND_STATE, OP_BIND_VATTR, OP_BIND_VSTREAM,
       OP_COPY_B2B, OP_COPY_B2T, OP_COPY_T2T, OP_COPY_T2B, OP_CLEAR_TEX, OP_CLEAR_COLOR, OP_CLEAR_DS, OP_STEREO, OP_QUEUE, OP_DRAW, OP_DRAW_IDX, OP_DRAW_IDX_IND, OP_DRAW_MESH, OP_UPDATE_UB };
enum { NVN_BIND_STAGES = 8, NVN_STAGE_CS = 5, NVN_C24_BYTES = 16, VK_EXEC_QUEUES = 4, RT_TRACE_PERF = 1 };
enum { GFX_RES_TEX, GFX_RES_IMG, GFX_RES_SSBO, GFX_RES_UBO };
typedef struct { uint32_t op, size; } op_hdr;
typedef struct { uint64_t addr, size; } tex_t;
typedef struct { uint64_t addr, size, key; uint32_t sub; } VkTexStorage;
typedef struct { int n; const tex_t *color[8], *depth; } p_set_rt;
typedef struct { int stage, index; uint64_t addr, size; } p_bind_buf;
typedef struct { int stage, first, n; uint64_t h[32]; } p_bind_handles;
typedef struct { uint64_t address, size; } NVNbufferRange;
typedef struct { int first, n; NVNbufferRange r[16]; } p_bind_vbuf;
typedef struct { const void *prog; int stages; } p_bind_program;
typedef struct { int stage, offset, size; uint8_t data[4]; } p_push_const;
typedef struct { const void *pool; } p_set_pool;
typedef struct { uint64_t id; } p_queue;
typedef struct { uint64_t ibuf; } p_draw_idx;
typedef struct { uint64_t ind; } p_draw_idx_ind, p_dispatch_ind;
typedef struct { uint64_t caller; } p_dispatch;
typedef struct { uint64_t src, dst, size; } p_copy_b2b;
typedef struct { uint64_t src; const tex_t *tex; } p_copy_b2t;
typedef struct { const tex_t *src, *dst; } p_copy_t2t;
typedef struct { const tex_t *tex; } p_clear_tex;
typedef struct {
    uint64_t fence;
    p_set_rt rt;
    const void *prog, *tex_pool, *samp_pool;
    int prog_stages;
    p_bind_buf ubo[8][18], ssbo[8][16];
    uint64_t tex[8][128], samp[8][128], img[8][32];
    uint8_t c24[2][16];
    NVNbufferRange vbuf[16];
} VkExec;
typedef struct { struct { uint64_t id; VkExec st; } q[4]; int n; uint64_t cur; } VkExecQueues;
typedef struct { const op_hdr *h; } VkExecPos;
typedef struct { VkExecPos at; uint64_t first, last; VkExec st; } VkExecHoist;
typedef struct { int slot, count, flags, cbuf_slot; } GfxShaderRes;
typedef struct { int x; } GfxShader;
enum { WAITED = 0x105000, BLOCK = 0x100000, BLOCK_SIZE = 0x5ac0, CONST = 0x200000, OTHER = 0x300000, DEPTH = 0x400000, SCREEN = 0x500000, NEXT = 0x600000 };
static uint32_t rt_trace;
static const char *cfg_get(const char *n) { (void)n; return NULL; }
static const char *rt_ahead(void) { return "1"; }
static int rt_knob(const char *n, const char *d) { (void)n; return d[0] == '1'; }
#define RT_KNOB_ON(v) (v)
#define rt_log(...) ((void)0)
#define rt_fatal(...) abort()
#define NVN_HANDLE_TEX(h) ((int)(h))
static int vk_st_planned(void) { return 0; }
static int mem_early_part_pages(uint64_t *p, int max, uint64_t f) { (void)max, (void)f; p[0] = WAITED, p[1] = NEXT; return 2; }
static const tex_t depth = {DEPTH, 0x40000}, screen = {SCREEN, 0x40000};
static int vk_texture_storage(const tex_t *t, const void *v, VkTexStorage *s) { (void)v; s->addr = t->addr, s->size = t->size; return 1; }
static int vk_texture_slot_storage(int id, VkTexStorage *s) { return vk_texture_storage(id == 1 ? &depth : &screen, NULL, s); }
static void vk_exec_draw_thread(void) {}
static const GfxShader *shader_for(VkExec *ex, int st, int *present) { static GfxShader s; (void)ex, (void)st; *present = 1; return &s; }
static int gfx_shader_resources(const GfxShader *s, int kind, const GfxShaderRes **r) {
    static const GfxShaderRes tex = {0, 1, 0, -1}, buf = {0, 1, 1, 0}, ub = {3, 1, 0, 0};
    (void)s;
    *r = kind == GFX_RES_TEX ? &tex : kind == GFX_RES_SSBO ? &buf : &ub;
    return kind != GFX_RES_IMG;
}
static int vk_exec_ssbo_at(const VkExec *ex, int st, const GfxShaderRes *r, p_bind_buf *b) { *b = ex->ssbo[st][r->slot]; return 1; }
static int vk_exec_queue_swap(VkExecQueues *t, VkExec *ex, uint64_t id) {
    int to = -1, from = -1;
    for (int i = 0; i < t->n; i++) from = t->q[i].id == t->cur ? i : from, to = t->q[i].id == id ? i : to;
    if (t->cur && from < 0) from = t->n++, t->q[from].id = t->cur;
    if (from >= 0) t->q[from].st = *ex;
    t->cur = id;
    if (to < 0) return 1;
    *ex = t->q[to].st;
    return 2;
}
static const void *nvn_op_payload(const op_hdr *h) { return h + 1; }
#include "hoist.inc"

static uint64_t pos;
static struct { op_hdr h; union { p_set_rt rt; p_bind_buf buf; p_bind_handles hs; p_queue q; p_copy_b2t cp; p_dispatch d; } u; } op[20000];
static int due_from[64], ndue;
static void go(uint32_t o) {
    op[pos].h.op = o;
    const VkExecPos at = {&op[pos].h};
    vk_exec_hoist_op(&at, pos + 1), pos++;
}
int main(int argc, char **argv) {
    static VkExec ex0;
    (void)argc;
    vk_exec_hoist_begin(&ex0);
    for (const char *s = argv[1]; *s; s++) {
        uint64_t p = pos + 1;
        switch (*s) {
        case 'T': case 'S': op[pos].u.rt.depth = *s == 'T' ? &depth : &screen, due_from[ndue++] = (int)p, go(OP_SET_RT); break;
        case 'd': go(OP_DRAW); break;
        case 'z': go(OP_CLEAR_DS); break;
        case 'q': case 'p': op[pos].u.q.id = *s == 'q' ? 1 : 2, go(OP_QUEUE); break;
        case 'c': op[pos].u.cp.tex = &depth, op[pos].u.cp.src = OTHER, go(OP_COPY_B2T); break;
        case 'u': vk_exec_hoist_wrote(CONST, CONST + 64, p, 1), go(OP_UPDATE_UB); break;
        case 'b': op[pos].u.buf = (p_bind_buf){NVN_STAGE_CS, 0, OTHER, 64}, go(OP_BIND_SSBO); break;
        case 'E':   /* another page the game waits for, made from the screen */
            op[pos].u.buf = (p_bind_buf){NVN_STAGE_CS, 0, NEXT, 64}, go(OP_BIND_SSBO);
            op[pos].u.hs = (p_bind_handles){NVN_STAGE_CS, 0, 1, {2}}, go(OP_BIND_TEX);
            vk_exec_hoist_wrote(NEXT, NEXT + 64, pos + 1, 0), go(OP_DISPATCH);
            break;
        case 'N': go(OP_DISPATCH); break;
        case 'R':   /* the block emptied, as the frame's first dispatch does */
        case 'D':
            op[pos].u.buf = (p_bind_buf){NVN_STAGE_CS, 0, BLOCK, BLOCK_SIZE}, go(OP_BIND_SSBO);
            op[pos].u.buf = (p_bind_buf){NVN_STAGE_CS, 0, CONST, 768}, go(OP_BIND_UBO);
            op[pos].u.hs = (p_bind_handles){NVN_STAGE_CS, 0, 1, {*s == 'D' ? 1 : 2}}, go(OP_BIND_TEX);
            vk_exec_hoist_wrote(BLOCK, BLOCK + BLOCK_SIZE, pos + 1, 0), go(OP_DISPATCH);
            break;
        default: for (int i = 0; i < 3000; i++) go(OP_BIND_STATE);
        }
    }
    vk_exec_hoist_end();
    const VkExecHoist *h = NULL;
    for (int i = 0; i < ndue && !h; i++)
        if ((h = vk_exec_hoist_due((uint64_t)due_from[i]))) {
            int skipped = 0, moved = 1;
            for (uint64_t p = 1; p <= pos; p++)
                if (op[p - 1].h.op == OP_DISPATCH && vk_exec_hoisted(p)) skipped++, moved &= vk_exec_hoist_pos(p) == (uint64_t)due_from[i] - 2;
            printf("before target change %d: %d dispatches, writes %s, depth %d, other %d", i, skipped, moved ? "moved" : "left",
                   (int)h->st.tex[NVN_STAGE_CS][0], vk_exec_hoist_pos(1) != 1 || vk_exec_hoist_due((uint64_t)due_from[i]) != NULL);
        }
    printf(h ? "\n" : "stay\n");
}
"""


@pytest.fixture(scope="module")
def frame(tmp_path_factory: pytest.TempPathFactory):
    text = SOURCE.read_text(encoding="utf-8")
    exe = srccut.build(tmp_path_factory.mktemp("hoist"), HARNESS, {"hoist.inc": text[text.index("#define PAGE ") :]}, flags=("-std=gnu11", "-Wall"))
    return lambda ops: srccut.run(exe, ops).stdout.strip()


@pytest.mark.parametrize(
    "ops,change",
    [
        ("RNbSdTdSd.SdDD", 2),
        ("RNbTdSdTdSd.DD", 3),  # the depth again: a pass that may write it
        ("RNbTdSdudSd.DD", 2),  # the constants updated in the second pass
        ("RNbTdSdcSd.DD", 2),  # a copy into the depth there
        ("bTdSdRNbSd.DD", 2),  # the block emptied there
        ("qRNbTdpNqdSd.DD", 1),  # the depth's pass goes on after another queue's turn
        ("RNTdSdbSd.DD", 2),  # the block bound until there
        ("RNbTdSdSd.EDD", 1),  # one in a row with them that reads the screen just drawn: it alone stays
        ("RNbTdSdSd.TDDdS", 1),  # the depth's targets bound again where they run, and drawn to only after them
    ],
)
def test_the_run_goes_to_the_first_target_change_its_inputs_allow(frame, ops: str, change: int) -> None:
    assert frame(ops) == f"before target change {change}: 2 dispatches, writes moved, depth 1, other 0"


@pytest.mark.parametrize(
    "ops",
    [
        "RNbSdTdSdDD",  # too near
        "RNTdSdNSd.DD",  # the block still bound when they run
        "RNbTdSd.cDD",  # the depth written just before
        "RNbTdSd.TdDD",  # the depth drawn again in the pass they run in
        "RNbTdSd.TzDD",  # cleared there
        "RNbSd.SdNN",  # nothing the game waits for at the end
        ".TdSd.RNbSdDD",  # the block emptied late: that alone could go, and gains nothing
    ],
)
def test_it_stays(frame, ops: str) -> None:
    assert frame(ops) == "stay"
