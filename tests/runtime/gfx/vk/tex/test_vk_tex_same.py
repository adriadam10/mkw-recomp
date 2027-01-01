"""A texture made from the bytes an image already was made from is copied from that image (runtime/gfx/vk/tex/vk_tex_same.c),
run through an upload (vk_tex_upload.c upload, make_fresh_snap) with the hashes images are filed under (vk_tex_keep.c), all
cut from the real source over the guest memory and write watch of test_vk_tex_keep.py. An image of the harness holds its
storage's bytes changed by its format, in one slice for each level and layer, so "right" is what the player sees:

- the same bytes at another address are copied, every level and layer with its size, between two barriers and under the
  texture lock; from an image in use or released, whatever the two swizzles; the image copied stays as it was.
- never from one the GPU wrote or a cache read still fills, of another descriptor, format or number of levels left out,
  destroyed, loaded over since, sparse, or whose storage changed while it was read; nor from itself.
- only ASTC, hashed at its first upload whatever its size; over 4 MiB with its creation's hash alone, which no later check
  compares.
- one made on the prefetch thread is filed when the cache has it, not before.
- none is copied on the texture queue, and one that queue made is waited for.
- MKW_TEX_SAME=0 and MKW_ASTC=check convert every texture.
- 200 000 random loads, changes, GPU writes, releases and draws leave no image other than its storage's.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_same.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut
from test_vk_tex_keep import KEEP, UPLOAD, WATCH

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_same.c"
INTERNAL = ROOT / "runtime/gfx/vk/tex/vk_tex_internal.h"
EVICT = ROOT / "runtime/gfx/vk/tex/vk_tex_evict.c"
HMAP = ROOT / "runtime/gfx/nvn/api/nvn_hmap.h"

HARNESS = (
    "#define MEM 0x1000000u\n"
    + WATCH
    + r"""
#include "nvn_hmap.h"
typedef struct { uint64_t addr; struct { int format, size, swizzle_r, swizzle_g, swizzle_b, swizzle_a; } d; } TexKey;
typedef struct { int gone; uint64_t size; uint8_t *texels; } Image, *VkImage;
typedef struct Tex {
    struct {
        uint64_t addr;
        VkImage image;
        int format, aspect, mirrored, gpu_owned;
        uint32_t width, height, depth, levels, layers, drop;
    } pub;
    TexKey key;
    struct { struct { uint64_t size; } L; const uint8_t *mem; } t;
    struct { int astc_bw; } f;
    uint32_t wgen, shash_epoch, n_up, keep_gen;
    int uploaded, released, last_ch, gpu_dirty, sparse;
    uint64_t shash, texpre_ticket, keep_edge, keep_all, same_hash, wr_fence;
    uint8_t keep_miss;
} Tex;
static void tex_pf_init_first(Tex *e) { (void)e; }
static int locked, tex_pf_thread, astc_mode = 1, copies, converted;
static void lock(void) { locked++; }
static void unlock(void) { locked--; }
enum { VK_ASTC_CHECK = 3 };
static int vk_astc_mode(void) { return astc_mode; }

static int on_queue;              // the texture queue records (vk_upq.c)
static int vk_upq_here(void) { return on_queue; }
static const Tex *waited_for;     // the source whose batch the next one follows
typedef int VkCommandBuffer;
typedef struct { int aspectMask; uint32_t mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { int x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct {
    VkImageSubresourceLayers srcSubresource;
    VkOffset3D srcOffset;
    VkImageSubresourceLayers dstSubresource;
    VkOffset3D dstOffset;
    VkExtent3D extent;
} VkImageCopy;
enum { VK_IMAGE_LAYOUT_GENERAL = 1, ALL = 2, VK_PIPELINE_STAGE_2_COPY_BIT = 4, RW = 8, VK_ACCESS_2_TRANSFER_READ_BIT = 16,
       VK_ACCESS_2_TRANSFER_WRITE_BIT = 32 };
#define ALL_RW ALL, RW
static int in_batch, copied;      // copied: 0 nothing recorded, 1 the barrier before, 2 the copy, 3 the barrier after
static VkCommandBuffer vk_upload_begin(void) { CHECK(!in_batch++); copied = 0; return 7; }
static void tex_after_queue(const Tex *e) { CHECK(locked && !in_batch); waited_for = e; }
static void vk_upload_end(void) { CHECK(in_batch-- == 1 && copied == 3); }
static void vk_upload_flush_over(uint64_t limit) { CHECK(limit && !in_batch); }
static void barrier(VkCommandBuffer cb, int src, int sa, int dst, int da) {
    CHECK(cb == 7 && in_batch);
    if (!copied) {
        CHECK(src == ALL && sa == RW && dst == VK_PIPELINE_STAGE_2_COPY_BIT);
        CHECK(da == (VK_ACCESS_2_TRANSFER_READ_BIT | VK_ACCESS_2_TRANSFER_WRITE_BIT));
        copied = 1;
    } else {
        CHECK(copied == 2 && src == VK_PIPELINE_STAGE_2_COPY_BIT && sa == VK_ACCESS_2_TRANSFER_WRITE_BIT && dst == ALL && da == RW);
        copied = 3;
    }
}
static Tex *into;                 // the texture whose upload runs
static void vkCmdCopyImage(VkCommandBuffer cb, VkImage src, int sl, VkImage dst, int dl, uint32_t n, const VkImageCopy *r) {
    CHECK(cb == 7 && copied == 1 && locked && src != dst && !src->gone && !dst->gone && dst == into->pub.image);
    CHECK(sl == VK_IMAGE_LAYOUT_GENERAL && dl == VK_IMAGE_LAYOUT_GENERAL && src->size == dst->size && n);
    uint64_t slice = dst->size / (into->pub.levels * into->pub.layers);
    CHECK(slice * into->pub.levels * into->pub.layers == dst->size);
    for (uint32_t i = 0; i < n; i++) {
        uint32_t lv = r[i].dstSubresource.mipLevel, ly = r[i].dstSubresource.baseArrayLayer, k = r[i].dstSubresource.layerCount;
        CHECK(!memcmp(&r[i].srcSubresource, &r[i].dstSubresource, sizeof r[i].srcSubresource));
        CHECK(r[i].dstSubresource.aspectMask == into->pub.aspect && lv < into->pub.levels && ly + k <= into->pub.layers);
        uint32_t w = into->pub.width >> lv, h = into->pub.height >> lv, d = into->pub.depth >> lv;
        CHECK(r[i].extent.width == (w ? w : 1) && r[i].extent.height == (h ? h : 1) && r[i].extent.depth == (d ? d : 1));
        memcpy(dst->texels + (lv * into->pub.layers + ly) * slice, src->texels + (lv * into->pub.layers + ly) * slice, k * slice);
    }
    copied = 2, copies++;
}
#include "same.inc"
#include "keep.inc"

static uint8_t texel(const Tex *e, uint64_t i) { return guest[e->pub.addr + i] ^ (uint8_t)(e->pub.format * 16 + (int)e->pub.drop); }
static int right(const Tex *e) {
    for (uint64_t i = 0; i < e->t.L.size; i++)
        if (e->pub.image->texels[i] != texel(e, i)) return 0;
    return 1;
}
static int torn;                  // the game clears the storage of the next upload and writes the same bytes back
static void upload_(Tex *e) {     // the real one's order: the note, then a copy or the storage read
    static uint8_t was[0x600000], none[0x600000];
    uint64_t a = e->pub.addr, n = e->t.L.size;
    into = e;
    tex_keep_note(e);
    memcpy(was, guest + a, torn ? n : 0);
    if (torn) write_at(a, none, n);
    if (!tex_same_copy(e)) {
        for (uint64_t i = 0; i < n; i++) e->pub.image->texels[i] = texel(e, i);
        converted++;
    }
    if (torn) write_at(a, was, n);
    torn = 0;
    e->uploaded = 1, e->n_up++, uploads++;
}
#include "upload.inc"
#include "fresh.inc"

// An ASTC texture with those bytes there, 3 levels of 2 layers; made: its creation looked for alpha (over 256x256)
static Tex *tex(uint64_t addr, uint64_t size, int made) {
    Tex *e = calloc(1, sizeof *e);
    e->pub.addr = e->key.addr = addr, e->t.mem = guest + addr, e->t.L.size = size, e->key.d.size = (int)size;
    e->pub.mirrored = 1, e->pub.aspect = 1, e->pub.format = e->key.d.format = 5, e->f.astc_bw = 6;
    e->pub.width = 1024, e->pub.height = 2, e->pub.depth = 1, e->pub.levels = 3, e->pub.layers = 2;
    e->pub.image = calloc(1, sizeof(Image));
    e->pub.image->size = size, e->pub.image->texels = malloc(size);
    memset(e->pub.image->texels, 0xA5, size);
    if (made) {
        submit_epoch++;
        uint32_t gen = tex_keep_gen(addr, size);
        tex_keep_made(e, gen, vk_texpre_hash(e->t.mem, size));
    }
    return e;
}
static void fill(uint64_t addr, uint64_t size, uint32_t what) {   // the game loads a content there
    static uint8_t buf[0x600000];
    for (uint64_t i = 0; i < size; i++) buf[i] = (uint8_t)((i * 7 + (i >> 8)) * (what * 2 + 1) + what);
    write_at(addr, buf, size);
}
static int draw(Tex *e) {         // in the next submission: -1 nothing went up, 1 copied, 0 converted
    int n = uploads, c = copies, v = converted, t = torn;
    submit_epoch++;
    lock();
    make_fresh_snap(e);
    unlock();
    CHECK(!locked && (t || e->pub.gpu_owned || right(e)));
    CHECK(copies - c + converted - v == uploads - n);
    return uploads == n ? -1 : copies - c;
}
static void destroy(Tex *e) {     // vk_tex_evict.c destroy_tex
    tex_same_forget(e);
    e->pub.image->gone = 1;
    free(e->pub.image->texels);
    memset(e, 0xDD, sizeof *e);
}
#define A 0x10C00u
#define B 0x40400u
#define C 0x80800u
#define SMALL 0xC000u
#define ARRAY 0x30000u
#define BIG 0x480000u

int main(int argc, char **argv) {
    const char *t = argv[1];
    (void)argc, (void)n_checks;
    if (!strcmp(t, "check")) astc_mode = VK_ASTC_CHECK;
    fill(A, SMALL, 1), fill(B, SMALL, 1), fill(C, SMALL, 1);
    Tex *a = tex(A, SMALL, 0), *b = tex(B, SMALL, 0), *c = tex(C, SMALL, 0);
    CHECK(draw(a) == 0 && draw(a) == -1);
    if (!strcmp(t, "copied")) {
        CHECK(draw(b) == 1 && draw(b) == -1 && right(a));
        a->released = 1, b->released = 1;
        CHECK(draw(c) == 1 && right(a) && right(b));
        CHECK(same_n == 2 && same_texels == 2 * 2 * (1024 * 2 + 512 + 256));
        fill(A, SMALL, 2);
        CHECK(draw(a) == 0 && right(b) && right(c));   // its own image changes, no other
        fill(B, SMALL, 2);
        CHECK(draw(b) == 1);
    } else if (!strcmp(t, "off") || !strcmp(t, "check")) {
        CHECK(draw(b) == 0 && draw(c) == 0 && !by_same.n);
    } else if (!strcmp(t, "swizzle")) {
        b->key.d.swizzle_r = 3, b->key.d.swizzle_a = 1;
        CHECK(draw(b) == 1 && draw(c) == 1);
    } else if (!strcmp(t, "gpu")) {
        Tex x = *a;
        a->pub.gpu_owned = 1;
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a), tex_same_note(a);
        a->gpu_dirty = 1;
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a), tex_same_note(a);
        a->wr_fence = 9;                   // a storage binding: written by a shader, not marked as the GPU's
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a), tex_same_note(a);
        a->texpre_ticket = 4;
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a), tex_same_note(a);
        tex_keep_drop(a);                  // vk_texture_host_rewrote: it is taken from its storage again, and not yet
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a);
        a->uploaded = 0, tex_same_note(a);   // made ahead (MKW_TEX_PREFETCH=create): hashed, nothing in its image
        CHECK(draw(b) == 0);
        destroy(b), b = tex(B, SMALL, 0), *a = x, tex_same_forget(a), tex_same_note(a);
        CHECK(draw(b) == 1);
    } else if (!strcmp(t, "other")) {
        b->key.d.format = 6;               // another descriptor, the same kind of image
        CHECK(draw(b) == 0);
        c->pub.format = 6;                 // the same descriptor made another way
        CHECK(draw(c) == 0);
        fill(0x100400, SMALL, 2), fill(0x140400, SMALL, 2);
        Tex *d = tex(0x100400, SMALL, 0), *e = tex(0x140400, SMALL, 0);
        e->pub.drop = 1;                   // without its top level
        CHECK(draw(d) == 0 && draw(e) == 0);
    } else if (!strcmp(t, "sparse")) {
        b->sparse = 1;
        CHECK(draw(b) == 0);
        destroy(a);
        CHECK(!by_same.n && draw(c) == 0);
    } else if (!strcmp(t, "gone")) {
        destroy(a);
        CHECK(!by_same.n && draw(b) == 0);
        CHECK(draw(c) == 1);               // the newest is remembered, and with it gone none is
        destroy(b);
        Tex *d = tex(0x100400, SMALL, 0);
        fill(0x100400, SMALL, 1);
        CHECK(draw(d) == 1);
        destroy(d);
        CHECK(!by_same.n && right(c));
    } else if (!strcmp(t, "loaded_over")) {
        fill(A, SMALL, 5);
        CHECK(draw(b) == 1);               // not drawn since: its image still has the old bytes
        CHECK(draw(a) == 0 && draw(c) == 1);
        fill(C, SMALL, 5);
        CHECK(draw(c) == 1 && right(b) && by_same.n == 1);
    } else if (!strcmp(t, "itself")) {
        upload(a);                         // asked again for the bytes it has (a depth twin's first fill, a failed read)
        CHECK(!copies && uploads == 2 && right(a));
        CHECK(draw(b) == 1);
    } else if (!strcmp(t, "plain")) {      // not ASTC: no hash for its sake, no copy
        fill(0x100400, ARRAY, 3), fill(0x140400, ARRAY, 3);
        Tex *d = tex(0x100400, ARRAY, 0), *e = tex(0x140400, ARRAY, 0);
        d->f.astc_bw = e->f.astc_bw = b->f.astc_bw = 0;
        uint64_t h0 = hashed;
        CHECK(draw(d) == 0 && draw(e) == 0 && hashed - h0 < 4 * PG);
        CHECK(draw(b) == 0 && !b->same_hash && draw(c) == 1);
        d = tex(0x100400, ARRAY, 0), e = tex(0x140400, ARRAY, 0);   // an array of small ASTC images: its first upload hashes it
        CHECK(draw(d) == 0 && draw(e) == 1);
    } else if (!strcmp(t, "big")) {
        fill(0x200800, BIG, 3), fill(0x700800, BIG, 3);
        Tex *d = tex(0x200800, BIG, 1), *e = tex(0x700800, BIG, 1), *f = tex(0x700800, BIG, 0);
        uint64_t h0 = hashed;
        CHECK(draw(d) == 0 && draw(e) == 1 && hashed - h0 < 8 * PG);   // its creation's hash; its edges at each upload
        CHECK(draw(f) == 0 && hashed - h0 < 12 * PG);                  // none: not hashed for this
        fill(0x700800, BIG, 3);                                        // the same bytes again: it goes up, as always
        CHECK(draw(e) == 0 && hashed - h0 < 20 * PG);
        fill(0x700800, BIG, 4);
        CHECK(draw(e) == 0 && right(d));
        Tex *g = tex(0x700800, BIG, 1);                                // written between its creation and its upload
        poke(0x800000);
        CHECK(draw(g) == 0);
    } else if (!strcmp(t, "torn")) {
        destroy(a), a = tex(A, SMALL, 0);
        torn = 1, draw(a);                 // its image has the zeros
        CHECK(!by_same.n && draw(b) == 0);
        CHECK(draw(a) == 1);
        Tex *d = tex(C, SMALL, 0);
        torn = 1, draw(d);                 // copied from bytes that were gone meanwhile and came back
        CHECK(draw(d) >= 0 && draw(d) == -1);
    } else if (!strcmp(t, "queue")) {
        on_queue = 1;                      // the source may be the graphics queue's alone
        CHECK(draw(b) == 0 && !waited_for);
        on_queue = 0;
        CHECK(draw(c) == 1 && waited_for == b);   // the newest, made on that queue: its batch first
    } else if (!strcmp(t, "ahead")) {
        tex_pf_thread = 1;                 // vk_tex_prefetch.c: no lock held, nobody else knows the entry
        CHECK(vk_mem_changed(B, SMALL, 0, &b->wgen) >= 0);
        upload(b);
        CHECK(copies == 1 && right(b) && !b->same_hash && !locked);
        destroy(a);
        CHECK(!by_same.n);
        tex_same_note(b);                  // into the cache
        tex_pf_thread = 0;
        CHECK(draw(b) == -1 && draw(c) == 1);
    } else if (!strcmp(t, "random")) {
        enum { N = 20 };
        Tex *v[N] = {0};
        int fresh[N] = {0}, drawn = 0, conv = 0;
        uint32_t r = 4242;
        for (int i = 0; i < 200000; i++) {
            r = r * 1664525 + 1013904223;
            int s = (int)((r >> 8) % N), op = (int)((r >> 24) % 16);
            uint64_t at = 0x200400 + (uint64_t)s * 0x2800, n = s % 4 ? 0x2400 : 0x1E00;   // neighbours share pages
            if (!v[s] || op < 3) {         // the game loads a texture there: a new object, or into the one it had
                if (v[s] && op != 1) destroy(v[s]), v[s] = NULL;
                fill(at, n, (r >> 16) % 6);
                if (!v[s]) v[s] = tex(at, n, (r >> 20) & 1), v[s]->pub.format = v[s]->key.d.format = 5 + s % 2;
                fresh[s] = 0;
            } else if (op == 3) {
                poke(at + (r >> 16) % n), fresh[s] = 0;
            } else if (op == 4) {
                v[s]->wr_fence = 1, v[s]->pub.gpu_owned = 1, v[s]->pub.image->texels[(r >> 16) % n] ^= 0x33, fresh[s] = 0;
            } else if (op == 5) {
                v[s]->released ^= 1;
            } else if (!v[s]->pub.gpu_owned) {
                torn = op == 6;
                int how = draw(v[s]);
                fresh[s] = op != 6, torn = 0;
                drawn += how >= 0, conv += how == 0;
            }
            if (i % 64 == 0)
                for (int k = 0; k < N; k++) CHECK(!fresh[k] || right(v[k]));
        }
        CHECK(copies > drawn / 5 && conv > drawn / 5);
    } else {
        printf("no test %s\n", t);
        return 2;
    }
    printf("ok\n");
    return 0;
}
"""
)


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    def body(source: Path) -> str:
        return "\n".join(
            line for line in source.read_text(encoding="utf-8").splitlines() if not line.startswith("#include")
        )

    helpers = srccut.function(INTERNAL, "static inline uint32_t umax(") + srccut.function(
        INTERNAL, "static inline uint32_t mip("
    )
    cuts = {
        "nvn_hmap.h": HMAP.read_text(encoding="utf-8"),
        "same.inc": helpers
        + srccut.function(EVICT, "int tex_recreatable(")
        + "void tex_same_forget(Tex *e);\n"
        + body(SOURCE),
        "keep.inc": body(KEEP),
        "upload.inc": srccut.function(UPLOAD, "static void upload(Tex *e) {"),
        "fresh.inc": srccut.between(
            UPLOAD, "static int hash_untracked(void)", "// A mirrored texture is uploaded on first use"
        )
        + srccut.function(UPLOAD, "void make_fresh_snap("),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_tex_same"), HARNESS, cuts,
                        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"))  # fmt: skip


CASES = ("copied", "swizzle", "gpu", "other", "sparse", "gone", "loaded_over", "itself", "plain", "big", "torn", "ahead",
         "queue", "check", "random")  # fmt: skip


def run(exe: Path, case: str, **env: str) -> None:
    clean = {k: v for k, v in os.environ.items() if not k.startswith("MKW_")}
    r = subprocess.run([str(exe), case], capture_output=True, text=True, timeout=120, env={**clean, **env})
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stdout + r.stderr


@pytest.mark.parametrize("case", CASES)
def test_same(exe: Path, case: str) -> None:
    run(exe, case)


def test_off_converts_every_texture(exe: Path) -> None:
    run(exe, "off", MKW_TEX_SAME="0")
