"""The recorder ring's side of MKW_REUSE, runtime/gfx/vk/device/vk_rec_reuse.c, built whole over a model of the ring
(vk_rec.c's rec_put pads to the end as the real one does) and the real packet structs of vk_rec_int.h:

- a captured draw keeps its packets but the descriptor-set binds (bound again by the reusing draw), with each pointer
  into a packet kept as its offset and moved to where the packet lands when emitted; a pad in the ring (the producer
  wrapped) is skipped.
- emitting leaves out a packet whose bound-state slots hold its values already, and sets the slots from the window;
  [from, to) emits the draw apart from the state before it, as vk_exec_reuse.c's hit does.
- the slots a window relied on match again when an equal packet is published elsewhere in the ring (pointers hashed
  relative to their packet) and not when another value is.
- a capture is refused for a new part, a fallback call, a packet that is not bound state or a draw (a barrier, a
  pass), a window not ending in a draw, more than 16 vertex buffers or 8 targets, too many slot writes or packets,
  and a command buffer not recorded through the ring; a fourth command through rec_bool stops.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_rec_reuse.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_rec_reuse.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rec_types.inc"

struct Cb { int id; };
static void rt_fatal(const char *fmt, ...) {
    printf("fatal: %s\n", fmt);
    fflush(stdout);
    exit(3);
}
static int guard;
static int vk_guard_on(void) { return guard; }
static void vk_guard_bound_pipe(VkCommandBuffer cb, VkPipelineBindPoint bp, VkPipeline p) {
    (void)cb;
    printf("  guard pipe %d %d\n", bp, (int)(intptr_t)p);
}

// The ring (vk_rec.c): packets never wrap, a pad fills the end.
#define RING 4096
static uint64_t ring[RING], put_h, last_pk;
VkCommandBuffer rec_cb;
int rec_live;
uint32_t lz[256];
int nlz;
void *rec_put(uint32_t op, size_t bytes) {
    uint64_t n = 1 + (bytes + 7) / 8, pos = put_h % RING;
    if (pos + n > RING) {
        ring[pos] = (uint64_t)R_PAD | (RING - pos) << 32;
        put_h += RING - pos, pos = 0;
    }
    ring[pos] = (uint64_t)op | n << 32;
    memset(&ring[pos + 1], 0, 8 * (n - 1));
    last_pk = pos, put_h += n;
    return &ring[pos + 1];
}
void rec_pub(void) {
    if (rec_slots_on) rec_slot_note((uint32_t)(ring[last_pk] & 0xffff), &ring[last_pk + 1], (uint32_t)(ring[last_pk] >> 32) - 1);
}
void rec_fallback(void) { rec_cap_note_fallback(); }
uint64_t rec_put_pos(void) { return put_h; }
const uint64_t *rec_ring_word(uint64_t pos) { return &ring[pos % RING]; }

#include "reuse.inc"

static const char *name(uint32_t op) {
    switch (op) {
    case R_PAD: return "pad";
    case R_BindPipeline: return "pipeline";
    case R_SetViewportWithCount: return "viewport";
    case R_BindDescriptorSets: return "sets";
    case R_Draw: return "draw";
    case R_PipelineBarrier2: return "barrier";
    case R_BeginRendering: return "pass";
    default: return "?";
    }
}
static const char *why(int w) {
    switch (w) {
    case 0: return "none";
    case 1: return "new part";
    case 2: return "fallback";
    case 3: return "vertex buffers";
    case 4: return "targets";
    case 5: return "pairs";
    case 62: return "no draw last";
    case 63: return "too large";
    default: return w >= REC_WHY_OP ? name((uint32_t)(w - REC_WHY_OP)) : "?";
    }
}

// The producer's packets, as the rc_* commands make them.
static void pipe(int bp, int id) {
    A_BindPipeline *a = rec_put(R_BindPipeline, sizeof *a);
    a->bp = bp, a->p = (VkPipeline)(intptr_t)id;
    rec_pub();
}
static void viewport(float w) {
    A_SetViewportWithCount *a = rec_put(R_SetViewportWithCount, sizeof *a + sizeof(VkViewport));
    VkViewport *v = (VkViewport *)(a + 1);
    *v = (VkViewport){0, 0, w, w, 0, 1};
    a->n = 1, a->v = v;
    rec_pub();
}
static void sets(void) {
    A_BindDescriptorSets *a = rec_put(R_BindDescriptorSets, sizeof *a + 8);
    VkDescriptorSet *s = (VkDescriptorSet *)(a + 1);
    s[0] = (VkDescriptorSet)(intptr_t)77;
    a->n = 1, a->s = s;
    rec_pub();
}
static void op(uint32_t o) {
    rec_put(o, 16);
    rec_pub();
}
static void vbufs(uint32_t first, uint32_t n) {
    A_BindVertexBuffers2 *a = rec_put(R_BindVertexBuffers2, sizeof *a + 16 * n);
    VkBuffer *b = (VkBuffer *)(a + 1);
    VkDeviceSize *o = (VkDeviceSize *)(b + n);
    for (uint32_t i = 0; i < n; i++) b[i] = (VkBuffer)(intptr_t)(100 + i), o[i] = 0;
    a->first = first, a->n = n, a->b = b, a->o = o;
    rec_pub();
}
static void blend_enable(uint32_t first, uint32_t n) {
    A_Targets *a = rec_put(R_BlendEnable, sizeof *a + 4 * n);
    VkBool32 *v = (VkBool32 *)(a + 1);
    for (uint32_t i = 0; i < n; i++) v[i] = 1;
    a->first = first, a->n = n, a->v = v;
    rec_pub();
}
static void clamp_a(VkCommandBuffer cb, VkBool32 v) { (void)cb, (void)v; }
static void clamp_b(VkCommandBuffer cb, VkBool32 v) { (void)cb, (void)v; }
static void clamp_c(VkCommandBuffer cb, VkBool32 v) { (void)cb, (void)v; }
static void clamp_d(VkCommandBuffer cb, VkBool32 v) { (void)cb, (void)v; }
static void boolc(PFN_vkCmdSetDepthClampEnableEXT fn) {
    A_Bool *a = rec_put(R_Bool, sizeof *a);
    a->fn = fn, a->v = 1;
    rec_pub();
}

static struct Cb cbs[2];
static RecWin w;

static void begin(void) {
    int b = rec_cap_begin(rec_cb, &w);
    printf("begin %d\n", b);
}
static void end(void) {
    int ok = rec_cap_end();
    printf("end %d why %s packets %u relocs %u pairs %u:", ok, why(rec_cap_why()), w.npk, w.nreloc, w.npair);
    for (uint32_t at = 0, k = 0; k < w.npk; k++) {
        printf(" %s", name((uint32_t)(w.words[at] & 0xffff)));
        at += (uint32_t)(w.words[at] >> 32);
    }
    printf("\n");
}
// Emits w's packets [from, to) and prints what landed in the ring, a viewport with where its array points.
static void emit(int from, int to) {
    uint64_t at = put_h;
    rec_win_emit(rec_cb, &w, from, to);
    printf("emit %d..%d:", from, to);
    while (at != put_h) {
        uint64_t *p = &ring[at % RING];
        uint32_t o = (uint32_t)(*p & 0xffff), n = (uint32_t)(*p >> 32);
        printf(" %s", name(o));
        if (o == R_SetViewportWithCount) {
            const A_SetViewportWithCount *a = (const void *)(p + 1);
            int inside = (const void *)a->v == (const void *)(a + 1);
            if (inside) printf("(width %g)", a->v->width);
            else printf("(points outside)");
        }
        at += n;
    }
    printf("\n");
}
// A draw from nothing bound: pipeline 9, a 64 viewport, its sets.
static void capture(void) {
    begin();
    pipe(VK_PIPELINE_BIND_POINT_GRAPHICS, 9);
    viewport(64);
    sets();
    op(R_Draw);
    end();
}

int main(int argc, char **argv) {
    const char *t = argv[1];
    (void)argc;
    rec_slots_on = 1, rec_cb = &cbs[0], rec_live = 1;
    rec_slots_reset();
    if (!strcmp(t, "capture")) {   // emitted into a new command buffer: every packet, its array moved with it
        pipe(VK_PIPELINE_BIND_POINT_GRAPHICS, 5);   // an earlier draw's
        capture();
        rec_slots_reset();
        op(R_Draw), op(R_Draw);   // elsewhere in the ring
        emit(0, (int)w.npk);
    } else if (!strcmp(t, "skip")) {   // packets whose state is bound already are left out
        capture();
        emit(0, (int)w.npk);
        pipe(VK_PIPELINE_BIND_POINT_GRAPHICS, 5);
        emit(0, (int)w.npk);
        viewport(32);
        emit(0, (int)w.npk);
        pipe(VK_PIPELINE_BIND_POINT_COMPUTE, 5);   // another slot
        emit(0, (int)w.npk);
    } else if (!strcmp(t, "split")) {   // the hit: the draw apart, after the state before it
        capture();
        rec_slots_reset();
        emit((int)w.npk - 1, (int)w.npk);
        emit(0, (int)w.npk - 1);
        emit(0, (int)w.npk - 1);
    } else if (!strcmp(t, "deps")) {   // a window relying on a viewport set before it
        viewport(64);
        begin();
        pipe(VK_PIPELINE_BIND_POINT_GRAPHICS, 9);
        op(R_Draw);
        end();
        uint8_t sl[REC_SLOTS];
        uint64_t h[REC_SLOTS];
        int n = 0;
        for (int s = 0; s < REC_SLOTS; s++)
            if (!(w.written[s >> 6] >> (s & 63) & 1) && w.before[s]) sl[n] = (uint8_t)s, h[n] = w.before[s], n++;
        printf("deps %d\n", n);
        int m = rec_slots_match(sl, h, n);
        printf("match %d\n", m);
        viewport(32);
        m = rec_slots_match(sl, h, n);
        printf("another viewport: match %d\n", m);
        op(R_Draw), op(R_Draw), op(R_Draw);
        viewport(64);
        m = rec_slots_match(sl, h, n);
        printf("an equal viewport elsewhere: match %d\n", m);
    } else if (!strcmp(t, "pad")) {   // the producer wrapped inside the window
        put_h = RING - 6;
        capture();
        rec_slots_reset();
        emit(0, (int)w.npk);
    } else if (!strcmp(t, "guard")) {
        guard = 1;
        capture();
        rec_slots_reset();
        emit(0, (int)w.npk);
    } else if (!strcmp(t, "refused")) {
        begin(), pipe(0, 9), op(R_PipelineBarrier2), op(R_Draw), end();
        begin(), op(R_BeginRendering), op(R_Draw), end();
        begin(), op(R_Draw), pipe(0, 9), end();
        begin(), pipe(0, 9), rec_slots_reset(), op(R_Draw), end();
        begin(), rec_fallback(), op(R_Draw), end();
        begin(), vbufs(16, 2), op(R_Draw), end();
        begin(), blend_enable(7, 2), op(R_Draw), end();
        begin();
        for (int i = 0; i < 9; i++) vbufs(0, 16);   // 144 slot writes
        op(R_Draw), end();
        begin();
        for (int i = 0; i < 48; i++) viewport((float)i);
        op(R_Draw), end();
        int b = rec_cap_begin(&cbs[1], &w);
        printf("another command buffer: begin %d\n", b);
    } else if (!strcmp(t, "bool")) {
        boolc(clamp_a), boolc(clamp_b), boolc(clamp_a), boolc(clamp_c);
        printf("three commands\n");
        fflush(stdout);
        boolc(clamp_d);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory, rec_types: str) -> Path:
    cut = SOURCE.read_text(encoding="utf-8").split('#include "vk_rec_reuse.h"\n', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("rec_reuse"), HARNESS, {"rec_types.inc": rec_types, "reuse.inc": cut})


def run(exe: Path, what: str) -> list[str]:
    r = srccut.run(exe, what)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


WINDOW = "end 1 why none packets 3 relocs 1 pairs 2: pipeline viewport draw"


def test_a_window_moves_its_pointers_where_it_lands(exe: Path) -> None:
    assert run(exe, "capture") == ["begin 1", WINDOW, "emit 0..3: pipeline viewport(width 64) draw"]


def test_bound_state_is_left_out(exe: Path) -> None:
    assert run(exe, "skip") == [
        "begin 1", WINDOW,
        "emit 0..3: draw",
        "emit 0..3: pipeline draw",
        "emit 0..3: viewport(width 64) draw",
        "emit 0..3: draw",  # the compute pipeline is another slot
    ]  # fmt: skip


def test_the_draw_apart_from_its_state(exe: Path) -> None:
    assert run(exe, "split") == [
        "begin 1", WINDOW, "emit 2..3: draw", "emit 0..2: pipeline viewport(width 64)", "emit 0..2:",
    ]  # fmt: skip


def test_slots_relied_on_match_an_equal_packet_anywhere(exe: Path) -> None:
    assert run(exe, "deps") == [
        "begin 1", "end 1 why none packets 2 relocs 0 pairs 1: pipeline draw",
        "deps 1", "match 1", "another viewport: match 0", "an equal viewport elsewhere: match 1",
    ]  # fmt: skip


def test_a_pad_in_the_window_is_skipped(exe: Path) -> None:
    assert run(exe, "pad") == ["begin 1", WINDOW, "emit 0..3: pipeline viewport(width 64) draw"]


def test_the_guard_sees_an_emitted_pipeline(exe: Path) -> None:
    assert "  guard pipe 0 9" in run(exe, "guard")


def test_refused_windows(exe: Path) -> None:
    out = [line.split(" packets")[0] for line in run(exe, "refused") if line != "begin 1"]
    assert out == [
        "end 0 why barrier",
        "end 0 why pass",  # apart from the fallback's code 2, the pass's op
        "end 0 why no draw last",
        "end 0 why new part",
        "end 0 why fallback",
        "end 0 why vertex buffers",
        "end 0 why targets",
        "end 0 why pairs",
        "end 0 why too large",
        "another command buffer: begin 0",
    ]  # fmt: skip


def test_a_fourth_bool_command_stops(exe: Path) -> None:
    r = srccut.run(exe, "bool")
    assert r.returncode == 3
    assert r.stdout.splitlines() == ["three commands", "fatal: vk_rec_reuse: a fourth command through rec_bool"]
