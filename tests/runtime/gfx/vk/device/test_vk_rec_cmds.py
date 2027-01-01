"""The recorder's commands with arrays and its extension commands, runtime/gfx/vk/device/vk_rec_cmds.c, built whole
over a model of the ring (vk_rec.c's rec_put, the real rec_tail_copy) and the real packet structs of vk_rec_int.h:

- each command copies its arguments into one packet with its arrays after them, every pointer into the packet, the
  arrays whole and apart (a packet sized short, or two arrays overlapping, garbles one); an absent array stays NULL.
- a command buffer not recorded through the ring gets the driver call at once; a barrier, a pass or a pushed write
  with a pNext chain goes there too, after everything queued (a fallback).
- MKW_REC_DIFF: the dynamic offsets of a set bind and the buffer and offset words of a template's buffer descriptors
  are noted as words that may move (24-byte slots whose third word is a range of 16 B to 64 KiB, not a layout).
- the guard hears every set bind and pushed set, also outside the ring.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_rec_cmds.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_rec_cmds.c"
RING = ROOT / "runtime/gfx/vk/device/vk_rec.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "rec_types.inc"

struct Cb { int id; };
static int guard, rec_diff_on;
static int vk_guard_on(void) { return guard; }
static void vk_guard_bound_sets(VkCommandBuffer cb, VkPipelineBindPoint bp, uint32_t first, uint32_t n, const VkDescriptorSet *s) {
    (void)cb, (void)s;
    printf("guard sets %d %u+%u\n", bp, first, n);
}
static void vk_guard_pushed(VkCommandBuffer cb, VkPipelineBindPoint bp, uint32_t set) {
    (void)cb;
    printf("guard pushed %d %u\n", bp, set);
}
#define DIRECT(name) static void vkCmd##name(VkCommandBuffer cb, ...) { (void)cb; printf("direct " #name "\n"); }
DIRECT(SetViewportWithCount) DIRECT(SetScissorWithCount) DIRECT(BindDescriptorSets) DIRECT(BindVertexBuffers2)
DIRECT(BlitImage) DIRECT(CopyImage) DIRECT(ResolveImage) DIRECT(CopyBuffer) DIRECT(CopyBufferToImage)
DIRECT(CopyImageToBuffer) DIRECT(ClearAttachments) DIRECT(ClearColorImage) DIRECT(ClearDepthStencilImage)
DIRECT(PushConstants) DIRECT(PipelineBarrier2) DIRECT(BeginRendering)

// The ring (vk_rec.c): one packet at a time, its size as asked.
static uint64_t ring[1 << 14], *pk;
static size_t pk_bytes;
static int npk, nfallback;
VkCommandBuffer rec_cb;
int rec_live;
_Thread_local RecLocal rec_l;
uint32_t lz[256];
int nlz;
void *rec_put(uint32_t op, size_t bytes) {
    size_t n = 1 + (bytes + 7) / 8;
    memset(ring, 0xAB, sizeof ring);   // what a packet past its size would read
    ring[0] = (uint64_t)op | (uint64_t)n << 32;
    memset(&ring[1], 0, 8 * (n - 1));
    pk = &ring[1], pk_bytes = 8 * (n - 1);
    return pk;
}
void rec_pub(void) { npk++; }
void *rec_local_put(uint32_t op, size_t bytes) { return rec_put(op, bytes); }   // same scratch storage, only ring packets publish
void rec_fallback(void) {
    nfallback++;
    printf("fallback\n");
}
static int vk_lean;   // vk_lean.h: what the barriers keep count of
static void vk_lean_mark(int *l, VkCommandBuffer cb) { (void)cb, ++*l; }
#include "tail_copy.inc"
#include "cmds.inc"

// Prints whether an array of the packet lies inside it and holds src.
static void arr(const char *what, const void *p, const void *src, size_t bytes) {
    const uint8_t *b = (const uint8_t *)p, *lo = (const uint8_t *)pk;
    if (!src) { printf(" %s %s", what, p ? "set" : "null"); return; }
    if (!p || b < lo || b + bytes > lo + pk_bytes) { printf(" %s outside", what); return; }
    printf(" %s %s", what, memcmp(p, src, bytes) ? "differs" : "ok");
}
static void done(const char *what) {
    printf("%s: %llu words", what, (unsigned long long)(ring[0] >> 32));
}

static void f_tpl(VkCommandBuffer cb, VkDescriptorUpdateTemplate t, VkPipelineLayout l, uint32_t s, const void *d) {
    (void)cb, (void)t, (void)l, (void)s, (void)d;
    printf("direct push template\n");
}
static void f_upd(VkDevice dev, VkDescriptorSet set, VkDescriptorUpdateTemplate t, const void *d) {
    (void)dev, (void)set, (void)t, (void)d;
    printf("direct update template\n");
}
static void f_push(VkCommandBuffer cb, VkPipelineBindPoint bp, VkPipelineLayout l, uint32_t s, uint32_t n, const VkWriteDescriptorSet *w) {
    (void)cb, (void)bp, (void)l, (void)s, (void)n, (void)w;
    printf("direct push\n");
}
static void f_vi(VkCommandBuffer cb, uint32_t nb, const VkVertexInputBindingDescription2EXT *b, uint32_t na,
                 const VkVertexInputAttributeDescription2EXT *v) {
    (void)cb, (void)nb, (void)b, (void)na, (void)v;
    printf("direct vertex input\n");
}
static void f_bool(VkCommandBuffer cb, VkBool32 v) { (void)cb, (void)v; printf("direct bool\n"); }
static void f_eq(VkCommandBuffer cb, uint32_t f, uint32_t n, const VkColorBlendEquationEXT *v) {
    (void)cb, (void)f, (void)n, (void)v;
    printf("direct blend equation\n");
}
static void f_mesh(VkCommandBuffer cb, uint32_t x, uint32_t y, uint32_t z) { (void)cb, (void)x, (void)y, (void)z; }

static struct Cb cb0;
#define H(x) ((void *)(intptr_t)(x))

static const VkViewport vps[2] = {{0, 0, 1280, 720, 0, 1}, {0, 0, 640, 360, 0, 1}};
static const VkRect2D rects[3] = {{{0, 0}, {1280, 720}}, {{1, 2}, {3, 4}}, {{5, 6}, {7, 8}}};
static const VkDescriptorSet dsets[3] = {H(11), H(12), H(13)};
static const uint32_t dyn[3] = {256, 512, 768};
static const VkBuffer bufs[2] = {H(21), H(22)};
static const VkDeviceSize offs[2] = {0, 64}, strides[2] = {12, 16};
static const VkClearAttachment catt[2] = {{1, 0, {{{0, 0, 0, 1}}}}, {1, 1, {{{1, 1, 1, 1}}}}};
static const VkClearRect crect[1] = {{{{0, 0}, {16, 16}}, 0, 1}};
static const VkImageSubresourceRange ranges[2] = {{1, 0, 1, 0, 1}, {1, 1, 2, 0, 6}};
static const uint8_t push12[12] = {1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12};
static const VkMemoryBarrier2 mb[1] = {{0, NULL, 1, 2, 3, 4}};
static const VkBufferMemoryBarrier2 bb[2] = {{0, NULL, 1, 2, 3, 4, 0, 0, H(21), 0, 256}, {0, NULL, 5, 6, 7, 8, 0, 0, H(22), 0, 64}};
static VkImageMemoryBarrier2 ib[1] = {{0, NULL, 1, 2, 3, 4, 0, 5, 0, 0, H(31), {1, 0, 1, 0, 1}}};
static const VkDescriptorBufferInfo binfo[2] = {{H(21), 0, 256}, {H(22), 64, 128}};
static const VkDescriptorImageInfo iinfo[3] = {{H(41), H(42), 5}, {H(43), H(44), 5}, {H(45), H(46), 5}};

static VkRenderingAttachmentInfo colors[2], depth, stencil;
static VkRenderingInfo pass(void) {
    colors[0].imageView = H(51), colors[1].imageView = H(52), depth.imageView = H(53), stencil.imageView = H(54);
    return (VkRenderingInfo){0, NULL, 0, {{0, 0}, {1280, 720}}, 1, 0, 2, colors, &depth, &stencil};
}
static VkDependencyInfo barrier(void) { return (VkDependencyInfo){0, NULL, 0, 1, mb, 2, bb, 1, ib}; }
static VkWriteDescriptorSet writes[2];
static void push_writes(void) {
    writes[0] = (VkWriteDescriptorSet){0, NULL, H(1), 0, 0, 2, 6, NULL, binfo, NULL};
    writes[1] = (VkWriteDescriptorSet){0, NULL, H(1), 1, 0, 3, 1, iinfo, NULL, NULL};
}

int main(int argc, char **argv) {
    const char *t = argv[1];
    (void)argc;
    rec_cb = &cb0, rec_live = 1;
    VkCommandBuffer cb = &cb0;
    if (!strcmp(t, "arrays")) {
        rc_vkCmdSetViewportWithCount(cb, 2, vps);
        const A_SetViewportWithCount *v = (const void *)pk;
        done("viewport"), arr("v", v->v, vps, sizeof vps), printf("\n");

        rc_vkCmdSetScissorWithCount(cb, 3, rects);
        const A_SetScissorWithCount *s = (const void *)pk;
        done("scissor"), arr("r", s->r, rects, sizeof rects), printf("\n");

        rc_vkCmdBindDescriptorSets(cb, 0, H(9), 1, 3, dsets, 3, dyn);
        const A_BindDescriptorSets *d = (const void *)pk;
        done("sets"), arr("s", d->s, dsets, sizeof dsets), arr("d", d->d, dyn, sizeof dyn), printf("\n");

        rc_vkCmdBindVertexBuffers2(cb, 3, 2, bufs, offs, NULL, strides);
        const A_BindVertexBuffers2 *vb = (const void *)pk;
        done("vertex buffers"), arr("b", vb->b, bufs, sizeof bufs), arr("o", vb->o, offs, sizeof offs);
        arr("sz", vb->sz, NULL, 0), arr("st", vb->st, strides, sizeof strides), printf(" first %u\n", vb->first);

        VkImageBlit blit[2] = {{{1, 0, 0, 1}, {{0, 0, 0}, {8, 8, 1}}, {1, 0, 0, 1}, {{0, 0, 0}, {4, 4, 1}}}};
        rc_vkCmdBlitImage(cb, H(61), 6, H(62), 7, 2, blit, 1);
        const A_Img *im = (const void *)pk;
        done("blit"), arr("r", im->r, blit, sizeof blit), printf(" filter %d layouts %d %d\n", im->f, im->sl, im->dl);

        VkBufferImageCopy bic[1] = {{256, 0, 0, {1, 0, 0, 1}, {0, 0, 0}, {16, 16, 1}}};
        rc_vkCmdCopyBufferToImage(cb, H(21), H(62), 7, 1, bic);
        const A_Xfer *x = (const void *)pk;
        done("buffer to image"), arr("r", x->r, bic, sizeof bic);
        printf(" s %d d %d layout %d\n", x->s == (uint64_t)(intptr_t)H(21), x->d == (uint64_t)(intptr_t)H(62), x->l);

        rc_vkCmdClearAttachments(cb, 2, catt, 1, crect);
        const A_ClearAttachments *ca = (const void *)pk;
        done("clear attachments"), arr("a", ca->a, catt, sizeof catt), arr("r", ca->r, crect, sizeof crect), printf("\n");

        VkClearColorValue cc = {{0.25f, 0.5f, 0.75f, 1}};
        rc_vkCmdClearColorImage(cb, H(63), 7, &cc, 2, ranges);
        const A_ClearImage *ci = (const void *)pk;
        done("clear color"), arr("r", ci->r, ranges, sizeof ranges), printf(" value %g\n", ci->v.c.float32[2]);

        VkClearDepthStencilValue dsv = {0.5f, 3};
        rc_vkCmdClearDepthStencilImage(cb, H(64), 7, &dsv, 1, ranges);
        const A_ClearImage *cd = (const void *)pk;
        done("clear depth"), arr("r", cd->r, ranges, sizeof ranges[0]), printf(" value %g %u\n", cd->v.ds.depth, cd->v.ds.stencil);

        rc_vkCmdPushConstants(cb, H(9), 3, 16, 12, push12);
        const A_PushConstants *pc = (const void *)pk;
        done("push constants"), arr("v", pc->v, push12, sizeof push12), printf(" offset %u\n", pc->o);

        VkDependencyInfo di = barrier();
        rc_vkCmdPipelineBarrier2(cb, &di);
        const VkDependencyInfo *b = (const void *)pk;
        done("barrier"), arr("memory", b->pMemoryBarriers, mb, sizeof mb);
        arr("buffer", b->pBufferMemoryBarriers, bb, sizeof bb), arr("image", b->pImageMemoryBarriers, ib, sizeof ib);
        printf("\n");

        VkRenderingInfo ri = pass();
        rc_vkCmdBeginRendering(cb, &ri);
        const VkRenderingInfo *r = (const void *)pk;
        done("pass"), arr("colors", r->pColorAttachments, colors, sizeof colors);
        arr("depth", r->pDepthAttachment, &depth, sizeof depth), arr("stencil", r->pStencilAttachment, &stencil, sizeof stencil);
        printf("\n");
        ri.pStencilAttachment = NULL;
        rc_vkCmdBeginRendering(cb, &ri);
        r = (const void *)pk;
        done("pass without stencil"), arr("depth", r->pDepthAttachment, &depth, sizeof depth);
        arr("stencil", r->pStencilAttachment, NULL, 0), printf("\n");
        VkRenderingFragmentShadingRateAttachmentInfoKHR rate = {
            VK_STRUCTURE_TYPE_RENDERING_FRAGMENT_SHADING_RATE_ATTACHMENT_INFO_KHR, NULL, H(55), 1, {8, 8}};
        ri.pNext = &rate;   // MKW_VRS: the one chained struct the ring copies
        rc_vkCmdBeginRendering(cb, &ri);
        r = (const void *)pk;
        done("pass with a shading rate"), arr("colors", r->pColorAttachments, colors, sizeof colors);
        arr("depth", r->pDepthAttachment, &depth, sizeof depth), arr("rate", r->pNext, &rate, sizeof rate), printf("\n");

        push_writes();
        rec_push(f_push, cb, 0, H(9), 2, 2, writes);
        const A_Push *p = (const void *)pk;
        done("push"), arr("w", p->w, NULL, 0);
        arr("w0 buffers", p->w[0].pBufferInfo, binfo, sizeof binfo), arr("w0 images", p->w[0].pImageInfo, NULL, 0);
        arr("w1 images", p->w[1].pImageInfo, iinfo, sizeof iinfo), arr("w1 buffers", p->w[1].pBufferInfo, NULL, 0);
        printf(" set %u\n", p->set);

        uint64_t tpl[6] = {21, 0, 256, 41, 42, 5};
        rec_push_tpl(f_tpl, cb, H(7), H(9), 1, tpl, sizeof tpl);
        const A_PushTpl *pt = (const void *)pk;
        done("push template"), arr("data", pt->data, tpl, sizeof tpl), printf("\n");

        rec_update_tpl(f_upd, cb, H(5), H(6), H(7), tpl, 24);
        const A_UpdTpl *ut = (const void *)pk;
        done("update template"), arr("data", ut->data, tpl, 24), printf("\n");

        VkVertexInputBindingDescription2EXT vib[2] = {{0, NULL, 0, 12, 0, 1}, {0, NULL, 1, 16, 0, 1}};
        VkVertexInputAttributeDescription2EXT via[3] = {{0, NULL, 0, 0, 106, 0}, {0, NULL, 1, 1, 103, 0}, {0, NULL, 2, 1, 37, 8}};
        rec_vertex_input(f_vi, cb, 2, vib, 3, via);
        const A_VertexInput *vi = (const void *)pk;
        done("vertex input"), arr("b", vi->b, vib, sizeof vib), arr("v", vi->v, via, sizeof via), printf("\n");

        VkColorBlendEquationEXT eq[2] = {{1, 2, 0, 1, 2, 0}, {6, 7, 1, 6, 7, 1}};
        rec_blend_equation(f_eq, cb, 1, 2, eq);
        const A_Targets *ta = (const void *)pk;
        done("blend equation"), arr("v", ta->v, eq, sizeof eq), printf(" first %u n %u\n", ta->first, ta->n);

        rec_draw_mesh(f_mesh, cb, 4, 5, 6);
        const A_DrawMesh *dm = (const void *)pk;
        done("mesh"), printf(" %u %u %u\n", dm->x, dm->y, dm->z);
        printf("packets %d fallbacks %d\n", npk, nfallback);
    } else if (!strcmp(t, "direct")) {   // another command buffer: the driver at once
        VkCommandBuffer other = H(99);
        VkDependencyInfo di = barrier();
        VkRenderingInfo ri = pass();
        push_writes();
        rc_vkCmdSetViewportWithCount(other, 2, vps);
        rc_vkCmdPipelineBarrier2(other, &di);
        rc_vkCmdBeginRendering(other, &ri);
        rc_vkCmdPushConstants(other, H(9), 3, 0, 12, push12);
        rec_push(f_push, other, 0, H(9), 2, 2, writes);
        rec_update_tpl(f_upd, other, H(5), H(6), H(7), push12, 12);
        rec_bool(f_bool, other, 1);
        rec_live = 0;
        rc_vkCmdSetScissorWithCount(cb, 3, rects);   // the recorder stopped
        printf("packets %d fallbacks %d\n", npk, nfallback);
    } else if (!strcmp(t, "chained")) {   // a pNext chain the ring does not copy
        int next = 1;
        VkDependencyInfo di = barrier();
        ib[0].pNext = &next;
        rc_vkCmdPipelineBarrier2(cb, &di);
        ib[0].pNext = NULL;
        VkRenderingInfo ri = pass();
        stencil.pNext = &next;
        rc_vkCmdBeginRendering(cb, &ri);
        stencil.pNext = NULL;
        VkRenderingFragmentShadingRateAttachmentInfoKHR other = {1, NULL, H(55), 1, {8, 8}};
        ri.pNext = &other;   // a struct that is not the shading rate's
        rc_vkCmdBeginRendering(cb, &ri);
        push_writes();
        writes[1].pNext = &next;
        rec_push(f_push, cb, 0, H(9), 2, 2, writes);
        printf("packets %d fallbacks %d\n", npk, nfallback);
    } else if (!strcmp(t, "local-diff")) {
        struct Cb chunk;
        rec_diff_on = 1;
        rec_l.cb = &chunk;
        uint64_t tpl[6] = {21, 0, 256, 22, 64, 65536};
        rec_push_tpl(f_tpl, &chunk, H(7), H(9), 1, tpl, sizeof tpl);
        rc_vkCmdBindDescriptorSets(&chunk, 0, H(9), 0, 3, dsets, 3, dyn);
        printf("chunk %d offsets %d published\n", nlz, npk);
        rec_l.cb = NULL;
        rc_vkCmdBindDescriptorSets(cb, 0, H(9), 0, 3, dsets, 0, NULL);
        printf("ring %d offsets %d published\n", nlz, npk);
    } else if (!strcmp(t, "diff")) {   // MKW_REC_DIFF: words that may move
        rec_diff_on = 1;
        rc_vkCmdBindDescriptorSets(cb, 0, H(9), 0, 3, dsets, 3, dyn);
        const A_BindDescriptorSets *d = (const void *)pk;
        int at = (int)((const uint64_t *)d->d - pk);
        printf("sets: offsets at word %d, moving", at);
        for (int i = 0; i < nlz; i++) printf(" %u", lz[i]);
        printf("\n");
        nlz = 0;
        // a buffer (range 256), an image (layout 5), a buffer (range 64 KiB), a range past 64 KiB
        uint64_t tpl[12] = {21, 0, 256, 41, 42, 5, 22, 64, 65536, 23, 0, 65537};
        rec_push_tpl(f_tpl, cb, H(7), H(9), 1, tpl, sizeof tpl);
        const A_PushTpl *pt = (const void *)pk;
        at = (int)((const uint64_t *)pt->data - pk);
        printf("template: data at word %d, moving", at);
        for (int i = 0; i < nlz; i++) printf(" %u", lz[i]);
        printf("\n");
        nlz = 0;
        rec_diff_on = 0;
        rc_vkCmdBindDescriptorSets(cb, 0, H(9), 0, 3, dsets, 3, dyn);
        printf("off: %d\n", nlz);
    } else if (!strcmp(t, "guard")) {
        guard = 1;
        push_writes();
        rc_vkCmdBindDescriptorSets(cb, 1, H(9), 2, 1, dsets, 0, NULL);
        rc_vkCmdBindDescriptorSets(H(99), 0, H(9), 0, 3, dsets, 0, NULL);
        rec_push(f_push, cb, 0, H(9), 3, 2, writes);
        rec_push(f_push, H(99), 1, H(9), 0, 2, writes);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory, rec_types: str) -> Path:
    cut = SOURCE.read_text(encoding="utf-8").split('#include "vk_rec_int.h"\n', 1)[1]
    cuts = {"rec_types.inc": rec_types, "tail_copy.inc": srccut.function(RING, "void *rec_tail_copy("), "cmds.inc": cut}
    return srccut.build(tmp_path_factory.mktemp("rec_cmds"), HARNESS, cuts)


def run(exe: Path, what: str) -> list[str]:
    r = srccut.run(exe, what)
    assert r.returncode == 0, r.stdout + r.stderr
    return [re.sub(r": \d+ words", ":", line) for line in r.stdout.splitlines()]


def test_each_array_lies_whole_inside_its_packet(exe: Path) -> None:
    assert run(exe, "arrays") == [
        "viewport: v ok",
        "scissor: r ok",
        "sets: s ok d ok",
        "vertex buffers: b ok o ok sz null st ok first 3",
        "blit: r ok filter 1 layouts 6 7",
        "buffer to image: r ok s 1 d 1 layout 7",
        "clear attachments: a ok r ok",
        "clear color: r ok value 0.75",
        "clear depth: r ok value 0.5 3",
        "push constants: v ok offset 16",
        "barrier: memory ok buffer ok image ok",
        "pass: colors ok depth ok stencil ok",
        "pass without stencil: depth ok stencil null",
        "pass with a shading rate: colors ok depth ok rate ok",
        "push: w set w0 buffers ok w0 images null w1 images ok w1 buffers null set 2",
        "push template: data ok",
        "update template: data ok",
        "vertex input: b ok v ok",
        "blend equation: v ok first 1 n 2",
        "mesh: 4 5 6",
        "packets 20 fallbacks 0",
    ]


def test_another_command_buffer_gets_the_driver_call(exe: Path) -> None:
    assert run(exe, "direct") == [
        "direct SetViewportWithCount", "direct PipelineBarrier2", "direct BeginRendering", "direct PushConstants",
        "direct push", "direct update template", "direct bool", "direct SetScissorWithCount",
        "packets 0 fallbacks 0",
    ]  # fmt: skip


def test_a_pnext_chain_falls_back(exe: Path) -> None:
    assert run(exe, "chained") == [
        "fallback", "direct PipelineBarrier2", "fallback", "direct BeginRendering", "fallback", "direct BeginRendering",
        "fallback", "direct push", "packets 0 fallbacks 4",
    ]  # fmt: skip


def test_local_descriptors_leave_the_ring_diff_alone(exe: Path) -> None:
    assert run(exe, "local-diff") == ["chunk 0 offsets 0 published", "ring 0 offsets 1 published"]


def test_rec_diff_notes_the_words_that_move(exe: Path) -> None:
    assert run(exe, "diff") == [
        "sets: offsets at word 9, moving 9 10",  # three offsets: two words
        "template: data at word 5, moving 5 6 11 12",  # the 256 B and 64 KiB buffers; not the image, not past 64 KiB
        "off: 0",
    ]


def test_the_guard_hears_every_set(exe: Path) -> None:
    assert run(exe, "guard") == [
        "guard sets 1 2+1", "guard sets 0 0+3", "direct BindDescriptorSets",
        "guard pushed 0 3", "guard pushed 1 0", "direct push",
    ]  # fmt: skip
