"""Texture copy regions of runtime/gfx/vk/exec/vk_exec_xfer.c, cut from the real source with the texture formats and
images scripted:

- sub_extent_blocks: a compressed buffer-to-image copy covers whole blocks, or reaches the level's edge (Vulkan VUIDs
  00207/00208): MKW copies 511x511 texels of BC7 into a 512x512 level (98e8b0a8); an uncompressed or ASTC-decoded
  region is kept as it is.
- sub_resolve: a copy of a level below the ones dropped from a huge image is skipped, and a kept level is moved down
  by the levels dropped (4a5fa6a1: Adreno / Turnip); a region outside its level, a texture expanded or decoded on
  upload, or depth-stencil, is skipped; a zero size defaults to the rest of the level where the caller asks.
- astc_from_dropped: with Texture quality Dynamic a re-encoded ASTC texture made while VRAM was full lacks its top level
  and one made before has it; a copy of that level between them is decoded from the source's storage into the
  destination, which otherwise kept its level unwritten (#1308).
- copy_t2t: a copy into a level its sparse array goes without does nothing; one out of a compressed texture no image was
  made of goes from the storage into the destination in runs of 8 MiB, in whole blocks, unless it is recorded in a chunk
  of a submission that writes that texture too; every other one is between images.
- counter_cb: a timestamp moved to its GPU end at the fence marks its page (MKW_PAGE_MARKS), and one a later submit
  wrote over is left alone, unmarked. A cut accounts for turbo and a following uncut report never steps back.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_xfer.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_xfer.c"
STAMPS = ROOT / "runtime/gfx/vk/exec/vk_exec_stamps.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t VkImageAspectFlags;
enum { VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_ASPECT_STENCIL_BIT = 4 };
enum { VK_IMAGE_TYPE_1D, VK_IMAGE_TYPE_2D, VK_IMAGE_TYPE_3D };
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint32_t aspect, drop, width, height, depth, levels, layers, type; } VkTexImage;
typedef struct { struct { int format; } d; } tex_t;
typedef struct { uint8_t set_levels, set_layers; uint32_t base_level, min_layer; } view_t;
typedef struct { int xoffset, yoffset, zoffset, width, height, depth; } NVNcopyRegion;
typedef struct { int vk, ideal, expand_rgb, astc_bw, astc_bh; } TexVkFormat;
enum { W_FORMAT, W_REGION };
#define warn_once(w, ...) (printf("skip: " __VA_ARGS__), printf("\n"))
static void rt_log(const char *f, ...) { printf("log: %.22s\n", f); }   // which line, not its numbers
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }

// formats: 1 RGBA8, 2 BC7 (4x4 blocks of 16 bytes), 3 ASTC 8x8 decoded on upload, 4 RGB expanded on upload
static int tex_vk_format(int f, TexVkFormat *o) {
    *o = (TexVkFormat){f, f, f == 4, f == 3 ? 8 : 0, f == 3 ? 8 : 0};
    return f >= 1 && f <= 4;
}
static int nvn_fmt_bpb(int f, int *bw, int *bh) {
    *bw = *bh = f == 2 ? 4 : f == 3 ? 8 : 1;
    return f == 2 || f == 3 ? 16 : 4;
}
static VkTexImage image = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 512, 512, 1, 10, 1, VK_IMAGE_TYPE_2D};
static const VkTexImage *vk_texture_get(const tex_t *t) { (void)t; return &image; }

#include "xfer.inc"

int main(int argc, char **argv) {
    // argv: format, drop, view level, x y w h, defaults_to_level
    tex_t t = {{atoi(argv[1])}};
    image.drop = (uint32_t)atoi(argv[2]);
    view_t v = {1, 0, (uint32_t)atoi(argv[3]), 0};
    NVNcopyRegion r = {atoi(argv[4]), atoi(argv[5]), 0, atoi(argv[6]), atoi(argv[7]), 1};
    Sub s;
    if (!sub_resolve(&t, &v, 1, &r, argc > 8, &s, 1)) return printf("none\n"), 0;
    VkExtent3D e = sub_extent(&s), b = sub_extent_blocks(&s);
    printf("level %u at %d,%d %ux%u blocks %ux%u\n", s.level, s.x, s.y, e.width, e.height, b.width, b.height);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.function(SOURCE, "static uint32_t max1(")
        + srccut.between(SOURCE, "typedef struct {\n    const VkTexImage *img;", "// Resolves tex, its view")
        + srccut.function(SOURCE, "static int sub_resolve(")
        + srccut.function(SOURCE, "static VkExtent3D sub_extent(")
        + srccut.function(SOURCE, "static VkExtent3D sub_extent_blocks(")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_xfer"), HARNESS, {"xfer.inc": cut}, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize(
    ("args", "line"),
    [
        (("2", "0", "0", "0", "0", "511", "511"), "level 0 at 0,0 511x511 blocks 512x512"),  # BC7 511 of 512
        (("2", "0", "0", "8", "0", "5", "4"), "level 0 at 8,0 5x4 blocks 8x4"),  # within the level
        (("2", "0", "7", "0", "0", "3", "3"), "level 7 at 0,0 3x3 blocks 4x4"),  # level 7 is 4x4
        (("2", "0", "9", "0", "0", "1", "1"), "level 9 at 0,0 1x1 blocks 1x1"),  # 1x1: the level's edge
        (("1", "0", "0", "0", "0", "511", "511"), "level 0 at 0,0 511x511 blocks 511x511"),  # uncompressed
        (("3", "0", "0", "0", "0", "511", "511"), "level 0 at 0,0 511x511 blocks 511x511"),  # ASTC decoded
    ],
)
def test_compressed_copies_cover_whole_blocks(exe: Path, args: tuple[str, ...], line: str) -> None:
    assert out(exe, *args) == [line]


def test_a_level_below_the_dropped_ones_is_skipped(exe: Path) -> None:
    assert out(exe, "1", "2", "1", "0", "0", "16", "16") == ["log: vk: copy touches level", "none"]


def test_a_kept_level_moves_down_by_the_dropped(exe: Path) -> None:
    # NVN level 3 of an image whose first 2 levels were dropped: image level 1 (256x256)
    assert out(exe, "1", "2", "3", "0", "0", "256", "256") == ["level 1 at 0,0 256x256 blocks 256x256"]


def test_regions_outside_the_level_or_formats_not_copied_are_skipped(exe: Path) -> None:
    assert out(exe, "1", "0", "1", "200", "0", "100", "10")[-1] == "none"  # past 256
    assert out(exe, "4", "0", "0", "0", "0", "8", "8") == [
        "skip: copy of format 0x4 texture (decoded or expanded on upload): skipped",
        "none",
    ]


def test_zero_size_defaults_to_the_rest_of_the_level(exe: Path) -> None:
    assert out(exe, "1", "0", "1", "56", "0", "0", "0", "rest") == ["level 1 at 56,0 200x256 blocks 200x256"]
    assert out(exe, "1", "0", "1", "56", "0", "0", "0")[-1] == "none"


COUNTER = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int PlatMutex;
#define plat_mutex_lock(m) ((void)0)
#define plat_mutex_unlock(m) ((void)0)
#define RT_KNOB_ON(m) ((m) == 1)
static int gpu_end_mode(void) { return 1; }
static int nvn_report_at_submit(void) { return 1; }
#define RT_TICK_NS 32u
static uint64_t rest_ns;   // MKW_FENCE_CUT: the GPU's work after the cut
static uint64_t vk_sync_cut_rest_ns(void) { return rest_ns; }
static uint64_t real = 150, rate = 1;
static uint64_t *rewrite;
static uint64_t rt_ticks_real(void) {
    if (rewrite) *rewrite = 555;   // another submit arrived during the clock read
    return real;
}
static uint64_t turbo_clock(uint64_t t) { return t * rate; }
static uint64_t rt_ticks(void) { return turbo_clock(rt_ticks_real()); }
static void write_counter(uint64_t addr, uint64_t counter) { (void)addr, (void)counter; }
static uint64_t marked, bytes;
static void mem_mark(uint64_t a, uint64_t n) { marked = a, bytes = n; }
static int64_t work_ns = -1;
static int64_t vk_ts_after(int mark, uint64_t fence) { (void)mark, (void)fence; return work_ns; }
#define PLAT_MUTEX_INIT 0
#include "stamps.inc"
#include "counter.inc"
static void report(uint64_t *rec, uint64_t ts) {   // the fence's only report, written at the submit as ts
    ReportGroup *g = malloc(sizeof *g);
    ReportCb *r = malloc(sizeof *r);
    *g = (ReportGroup){1, 100, 1}, *r = (ReportCb){(uint64_t)(uintptr_t)rec, ts, g};
    marked = bytes = 0;
    counter_cb(r);
    printf("%llu %d %llu\n", (unsigned long long)rec[1], marked == (uint64_t)(uintptr_t)(rec + 1),
           (unsigned long long)bytes);
}
int main(void) {
    uint64_t rec[2] = {0, 90};
    report(rec, 90);   // 50 ticks after the fence's last one
    report(rec, 90);   // now holds another value: a later submit's
    rest_ns = 3200, rec[1] = 90;   // at a cut, 100 ticks before the submission's end
    report(rec, 90);
    rest_ns = 0, real = 170, rec[1] = 90;   // uncut, earlier than predicted: no step backwards
    report(rec, 90);
    real = 280, rec[1] = 90;   // the clock has caught up
    report(rec, 90);
    rest_ns = 3200, rate = 4, rec[1] = 90;   // 100 host ticks give 400 guest ticks
    report(rec, 90);
    rec[1] = 90, rewrite = &rec[1];
    report(rec, 90);   // no write or page mark over a newer submit
    rewrite = NULL, rest_ns = 0, rate = 1, real = 2000, rec[1] = 90, work_ns = 3200;
    report(rec, 90);   // the GPU worked 100 ticks after it: not the submit's distance, 10
    return 0;
}
"""


def test_a_timestamp_moved_at_the_fence_marks_its_page(tmp_path: Path) -> None:
    cut = (
        srccut.function(SOURCE, "static uint64_t report_ticks(")
        + srccut.between(SOURCE, "typedef struct { uint64_t fence, last;", "static int gpu_end_mode(")
        + srccut.function(SOURCE, "static void counter_cb(")
    )  # fmt: skip
    stamps = srccut.between(STAMPS, "#define REPS", "// The game goes on with submissions")
    r = srccut.run(srccut.build(tmp_path, COUNTER, {"counter.inc": cut, "stamps.inc": stamps}))
    assert r.stdout.splitlines() == ["140 1 8", "140 0 0", "240 1 8", "240 1 8", "270 1 8", "1510 1 8", "555 0 0", "1900 1 8"], r.stderr


COPIES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t VkImageAspectFlags;
typedef int VkFormat;
typedef void *VkImage;
enum { VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_ASPECT_DEPTH_BIT = 2 };
enum { VK_IMAGE_TYPE_1D, VK_IMAGE_TYPE_2D, VK_IMAGE_TYPE_3D };
enum { VK_FORMAT_R8G8B8A8_UNORM = 37, VK_FORMAT_BC7_UNORM_BLOCK = 145, VK_FORMAT_BC7_SRGB_BLOCK = 146 };
enum { NVN_TEXTURE_TARGET_2D = 1, NVN_TEXTURE_TARGET_3D = 3 };
typedef struct {
    uint32_t aspect, drop, width, height, depth, levels, layers, type;
    VkFormat format;
    VkImage image;
    uint32_t samples, sparse;
} VkTexImage;
static uint32_t bare_levels;
static uint32_t vk_sparse_drop(uint32_t w, uint32_t h, uint32_t levels) { return (void)levels, w == 8192 && h == 8192 ? bare_levels : 0; }
typedef struct { int format, target, width, height, levels, depth, flags; } nvn_desc;
typedef struct { nvn_desc d; int id; void *mem; } tex_t;
typedef struct { uint8_t set_levels, set_layers; uint32_t base_level, min_layer; } view_t;
typedef struct { int xoffset, yoffset, zoffset, width, height, depth; } NVNcopyRegion;
typedef struct { const tex_t *src, *dst; view_t sv, dv; uint8_t has_sv, has_dv; NVNcopyRegion sr, dr; int flags; } p_copy_t2t;
typedef struct { int vk, ideal, expand_rgb, astc_bw, astc_bh, astc_bc7; } TexVkFormat;
enum { W_FORMAT, W_REGION };
#define warn_once(w, ...) (printf("skip: " __VA_ARGS__), printf("\n"))
static void rt_log(const char *f, ...) { printf("log: %.22s\n", f); }
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }

// formats: 1 RGBA8, 2 ASTC 8x8 re-encoded as BC7, 3 BC6H (4x4 blocks)
static int tex_vk_format(int f, TexVkFormat *o) {
    *o = (TexVkFormat){f, f, 0, f == 2 ? 8 : 0, f == 2 ? 8 : 0, f == 2};
    return f >= 1 && f <= 3;
}
static int nvn_fmt_bpb(int f, int *bw, int *bh) {
    *bw = *bh = f == 2 ? 8 : f == 3 ? 4 : 1;
    return f == 1 ? 4 : 16;
}
static VkTexImage images[2];
static int asked[2];
static const VkTexImage *vk_texture_get(const tex_t *t) { asked[t->id]++; return &images[t->id]; }
static int vk_texture_astc_copy(const tex_t *src, uint32_t level, uint32_t layer, uint32_t layers, uint32_t x,
                                uint32_t y, uint32_t w, uint32_t h, const VkTexImage *dst, VkImageAspectFlags aspect,
                                uint32_t dlevel, uint32_t dlayer, int32_t dx, int32_t dy, int bc7) {
    (void)aspect, (void)bc7;
    printf("astc tex %d level %u layer %u x%u %u,%u %ux%u -> image %d level %u layer %u at %d,%d\n", src->id, level,
           layer, layers, x, y, w, h, (int)(dst - images), dlevel, dlayer, dx, dy);
    return 1;
}
static void vk_texture_gpu_written(const tex_t *t) { printf("written %d\n", t->id); }
static void vk_sparse_written(VkImage i, uint32_t l, uint32_t l0, uint32_t n, int32_t x, int32_t y, uint32_t w,
                              uint32_t h) {
    (void)i, (void)l, (void)l0, (void)n, (void)x, (void)y, (void)w, (void)h;
}
"""

DROPPED = (
    COPIES
    + r"""
#include "xfer.inc"

int main(int argc, char **argv) {
    // argv: source format, source drop, destination drop, source level, destination level, destination VkFormat
    (void)argc;
    tex_t src = {{atoi(argv[1]), NVN_TEXTURE_TARGET_2D, 2048, 2048, 12}, 0};
    tex_t dst = {{2, NVN_TEXTURE_TARGET_2D, 2048, 2048, 12}, 1};
    for (int i = 0; i < 2; i++) {
        uint32_t drop = (uint32_t)atoi(argv[2 + i]);
        images[i] = (VkTexImage){VK_IMAGE_ASPECT_COLOR_BIT, drop, 2048 >> drop, 2048 >> drop, 1, 12 - drop, 1,
                                 VK_IMAGE_TYPE_2D, i ? atoi(argv[6]) : VK_FORMAT_BC7_UNORM_BLOCK, &images[i]};
    }
    p_copy_t2t p = {&src, &dst, {1, 0, (uint32_t)atoi(argv[4]), 0}, {1, 0, (uint32_t)atoi(argv[5]), 0}, 1, 1,
                    {0, 0, 0, 0, 0, 1}, {0, 0, 0, 0, 0, 1}};
    printf("%d\n", astc_from_dropped(&p));
    return 0;
}
"""
)


@pytest.fixture(scope="module")
def dropped(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.function(SOURCE, "static uint32_t max1(")
        + srccut.between(SOURCE, "typedef struct {\n    const VkTexImage *img;", "// Resolves tex, its view")
        + srccut.function(SOURCE, "static int sub_resolve(")
        + srccut.between(
            SOURCE, "typedef struct { uint32_t level, layer, x, y, w, h, n; } SrcBox;", "// A copy into a top"
        )
        + srccut.function(SOURCE, "static int astc_from_dropped(")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_xfer_dropped"), DROPPED, {"xfer.inc": cut}, flags=flags)


BC7, RGBA8 = "145", "37"


def test_a_level_the_source_lacks_is_decoded_into_the_whole_destination(dropped: Path) -> None:
    # Dynamic: the source was made while VRAM was full (one level dropped), the destination before (whole)
    assert out(dropped, "2", "1", "0", "0", "0", BC7) == [
        "astc tex 0 level 0 layer 0 x1 0,0 2048x2048 -> image 1 level 0 layer 0 at 0,0",
        "log: vk: copy of level %u, ",
        "written 1",
        "1",
    ]


@pytest.mark.parametrize("args", [
    ("2", "0", "0", "0", "0", BC7),     # both whole: the copy as before
    ("2", "1", "1", "0", "0", BC7),     # neither has level 0: skipped as before
    ("2", "1", "0", "1", "1", BC7),     # the source has level 1 (its image's level 0)
    ("2", "0", "1", "0", "0", BC7),     # only the destination lacks it: skipped as before
    ("1", "1", "0", "0", "0", BC7),     # not ASTC: nothing in storage to decode
    ("2", "1", "0", "0", "0", RGBA8),   # a destination not re-encoded as BC7
])  # fmt: skip
def test_other_copies_go_on_as_before(dropped: Path, args: tuple[str, ...]) -> None:
    assert out(dropped, *args) == ["0"]


T2T = (
    COPIES
    + r"""
#define VK_WHOLE_SIZE (~0ull)
typedef uint64_t VkDeviceSize;
typedef int VkBuffer, VmaAllocation;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct {
    uint64_t bufferOffset;
    uint32_t bufferRowLength, bufferImageHeight;
    VkImageSubresourceLayers imageSubresource;
    VkOffset3D imageOffset;
    VkExtent3D imageExtent;
} VkBufferImageCopy;
typedef struct {
    VkImageSubresourceLayers srcSubresource;
    VkOffset3D srcOffset;
    VkImageSubresourceLayers dstSubresource;
    VkOffset3D dstOffset;
    VkExtent3D extent;
} VkImageCopy, VkImageResolve;
typedef struct {
    VkImageSubresourceLayers srcSubresource;
    VkOffset3D srcOffsets[2];
    VkImageSubresourceLayers dstSubresource;
    VkOffset3D dstOffsets[2];
} VkImageBlit;
typedef struct { int cb, recorded, barrier_at; } VkExec;
enum { W_COPY = W_REGION + 1, VK_CRUMB_OP, NVN_COPY_FLAGS_LINEAR_FILTER_BIT = 1, NVN_TEXTURE_FLAGS_SPARSE = 0x20 };
enum { VK_IMAGE_LAYOUT_GENERAL, VK_FILTER_LINEAR, VK_FILTER_NEAREST };
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static struct { int vma; } ctx;
#define vk_ctx() (&ctx)
#define vmaFlushAllocation(vma, a, o, n) ((void)(vma), (void)(a))
#define vk_exec_pass_end(ex) puts("pass end")
static void vk_exec_barrier(VkExec *ex) {   // as the real one: none when nothing was recorded since the last
    if (ex->barrier_at == ex->recorded) return;
    puts("barrier"), ex->barrier_at = ++ex->recorded;
}
#define vk_crumb_op(cb, what, w, h) (uint32_t)((void)(w), (void)(h), 0)
#define vk_crumb_end(cb, kind, crumb) ((void)(crumb))
static int linear;
static int nvn_tex_is_linear(const nvn_desc *d) { (void)d; return linear; }
static int vk_sparse_is(VkImage i) { (void)i; return 1; }
static int stored, room, staged;   // the storage may be read; staging buffers to be had; held now
static _Thread_local int again;
static int chunk;
#define vk_exec_in_chunk() chunk
static int vk_texture_stored(const tex_t *t, uint32_t level, int again) { (void)t, (void)level, (void)again; return stored; }
static void *vk_staging_try(VkDeviceSize n, VkBuffer *b, VmaAllocation *a) {
    static char mem[1];
    if (n > 8u << 20 || !room) return NULL;
    room--, staged++, *b = *a = 1;
    return mem;
}
static void vk_defer_buffer(VkBuffer b, VmaAllocation a) { (void)b, (void)a; staged--; }
#define vmaDestroyBuffer(vma, b, a) ((void)(vma), (void)(b), (void)(a), staged--, printf("given back\n"))
static int vk_texture_stored_rows(const tex_t *t, uint32_t level, uint32_t layer, uint32_t xb, uint32_t y, uint32_t rb,
                                  uint32_t rows, uint8_t *dst) {
    (void)t, (void)dst;
    printf("level %u layer %u: %u rows of %u bytes from %u,%u\n", level, layer, rows, rb, xb, y);
    return 1;
}
static void vkCmdCopyBufferToImage(int cb, VkBuffer b, VkImage i, int lay, uint32_t n, const VkBufferImageCopy *c) {
    (void)cb, (void)b, (void)i, (void)lay, (void)n;
    printf("to level %u layer %u: %ux%u at %d,%d\n", c->imageSubresource.mipLevel, c->imageSubresource.baseArrayLayer,
           c->imageExtent.width, c->imageExtent.height, c->imageOffset.x, c->imageOffset.y);
}
#define vkCmdCopyImage(cb, s, sl, d, dl, n, c) printf("between images %ux%u\n", (c)->extent.width, (c)->extent.height)
#define vkCmdResolveImage(cb, s, sl, d, dl, n, c) ((void)(c))
#define vkCmdBlitImage(cb, s, sl, d, dl, n, c, f) ((void)(c), (void)(f), printf("scaled between images\n"))

#include "xfer.inc"

int main(int argc, char **argv) {
    // argv: source format, its width and height, level, x of the box, its width (0: the rest), levels the destination
    // goes without, whether the storage may be read, staging buffers to be had; and one thing more: 1 two layers,
    // 2 into a box of half the size, 3 out of a 3D texture, 4 out of a linear one, 5 into a texture of its own format;
    // in a chunk of a submission: 6 that writes the source, 7 that does not, 8 with more writes than are kept; 9 as 6,
    // but in order
    int a[10] = {0};
    for (int i = 0; i < 10 && i + 1 < argc; i++) a[i] = atoi(argv[i + 1]);
    int astc = a[0] == 2, n = a[9] == 1 ? 2 : 1, part = a[9] == 2 ? 2 : 1, vol = a[9] == 3;
    linear = a[9] == 4;
    static char mem[128];
    int fmt = astc ? 2 : a[9] == 5 ? a[0] : 3;
    tex_t src = {{a[0], vol ? NVN_TEXTURE_TARGET_3D : NVN_TEXTURE_TARGET_2D, a[1], a[2], 13}, 0, mem};
    tex_t dst = {{fmt, NVN_TEXTURE_TARGET_2D, 8192, 8192, 12, 68, NVN_TEXTURE_FLAGS_SPARSE}, 1, mem + 64};
    chunk = a[9] >= 6 && a[9] <= 8;
    vk_exec_xfer_plan(&src), vk_exec_xfer_plan(NULL), vk_exec_xfer_plan(&dst);   // NULL: src was the last one's
    if (a[9] == 6 || a[9] == 9) vk_exec_xfer_plan(&src);
    for (int i = 0; a[9] == 8 && i < 256; i++) vk_exec_xfer_plan(&dst);
    images[0] = (VkTexImage){VK_IMAGE_ASPECT_COLOR_BIT, 0, (uint32_t)a[1], (uint32_t)a[2], 1, 13, 2,
                             vol ? VK_IMAGE_TYPE_3D : VK_IMAGE_TYPE_2D, astc ? VK_FORMAT_BC7_UNORM_BLOCK : a[0],
                             &images[0], 1, 0};
    images[1] = (VkTexImage){VK_IMAGE_ASPECT_COLOR_BIT, 0, 8192, 8192, 1, 12, 68, VK_IMAGE_TYPE_2D,
                             astc ? VK_FORMAT_BC7_UNORM_BLOCK : fmt, &images[1], 1, 1};
    bare_levels = (uint32_t)a[6];
    stored = a[7], room = a[8];
    view_t v = {1, 0, (uint32_t)a[3], 0};
    int w = a[5] ? a[5] : (int)max1((uint32_t)a[1] >> a[3]) - a[4], h = (int)max1((uint32_t)a[2] >> a[3]);
    p_copy_t2t p = {&src, &dst, v, v, 1, 1, {a[4], 0, 0, a[5], 0, n}, {0, 0, 16, w / part, h / part, n}, 0};
    VkExec ex = {0, 1, 0};   // something was recorded before it
    copy_t2t(&ex, &p);
    printf("source image %s, %d recorded, %d staging left\n", asked[0] ? "made" : "not made", ex.recorded - 1, staged);
    return 0;
}
"""
)


@pytest.fixture(scope="module")
def t2t(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static uint32_t max1(") + srccut.between(
        SOURCE, "typedef struct {\n    const VkTexImage *img;", "// Buffer side of a texture"
    )
    cut += srccut.between(SOURCE, "// The source box of a texture copy", "static void copy_t2t(")
    cut += srccut.function(SOURCE, "static void copy_t2t(")
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_xfer_t2t"), T2T, {"xfer.inc": cut}, flags=flags)


def test_a_texture_without_an_image_is_copied_from_its_storage(t2t: Path) -> None:
    # 8 MiB of staging at a time: 256 rows of 2047 blocks
    assert out(t2t, "3", "8188", "4940", "0", "0", "0", "0", "1", "9") == [
        "level 0 layer 0: 256 rows of 32752 bytes from 0,0",
        "level 0 layer 0: 256 rows of 32752 bytes from 0,256",
        "level 0 layer 0: 256 rows of 32752 bytes from 0,512",
        "level 0 layer 0: 256 rows of 32752 bytes from 0,768",
        "level 0 layer 0: 211 rows of 32752 bytes from 0,1024",
        "pass end",
        "barrier",
        "to level 0 layer 16: 8188x1024 at 0,0",
        "to level 0 layer 16: 8188x1024 at 0,1024",
        "to level 0 layer 16: 8188x1024 at 0,2048",
        "to level 0 layer 16: 8188x1024 at 0,3072",
        "to level 0 layer 16: 8188x844 at 0,4096",
        "written 1",
        "source image not made, 2 recorded, 0 staging left",
    ]


def test_its_smaller_levels_are_copied_in_whole_blocks(t2t: Path) -> None:
    # 4094x2470 texels into a 4096x4096 level: 1024x618 blocks (VUID 00207 / 00208)
    got = out(t2t, "3", "8188", "4940", "1", "0", "0", "1", "1", "9")
    assert got[1] == "level 1 layer 0: 106 rows of 16384 bytes from 0,512"
    assert got[4:6] == ["to level 1 layer 16: 4096x2048 at 0,0", "to level 1 layer 16: 4096x424 at 0,2048"]


def test_nothing_is_recorded_without_room_for_all_of_it(t2t: Path) -> None:
    # the copy between images begins with its own barrier: it writes the same texels
    assert out(t2t, "3", "8188", "4940", "0", "0", "0", "0", "1", "2") == [
        "level 0 layer 0: 256 rows of 32752 bytes from 0,0",
        "level 0 layer 0: 256 rows of 32752 bytes from 0,256",
        "given back",
        "given back",
        "pass end",
        "barrier",
        "between images 8188x4940",
        "written 1",
        "source image made, 2 recorded, 0 staging left",
    ]


def test_a_chunk_reads_no_storage_its_submission_writes(t2t: Path) -> None:
    # the chunk with that write may not be recorded yet: the storage lacks it
    args = ("3", "4096", "4096", "0", "0", "0", "0", "1", "9")
    for case in ("6", "8"):
        assert out(t2t, *args, case)[-3] == "between images 4096x4096"
    for case in ("7", "9"):  # not written; recorded in order, when vk_texture_stored knows
        assert out(t2t, *args, case)[-1].startswith("source image not made")


def test_an_astc_texture_is_decoded_into_the_array(t2t: Path) -> None:
    assert out(t2t, "2", "8192", "8192", "0", "0", "0", "0", "1", "9") == [
        "astc tex 0 level 0 layer 0 x1 0,0 8192x8192 -> image 1 level 0 layer 16 at 0,0",
        "written 1",
        "source image not made, 0 recorded, 0 staging left",
    ]


def test_a_level_the_array_goes_without_is_not_copied(t2t: Path) -> None:
    for fmt in ("2", "3"):  # nor decoded from ASTC
        assert out(t2t, fmt, "8184", "8168", "0", "0", "0", "1", "1", "9") == [
            "source image not made, 0 recorded, 0 staging left"
        ]


@pytest.mark.parametrize(
    ("args", "line"),
    [
        (("3", "4096", "4096", "0", "0", "0", "0", "0", "9"), "between images 4096x4096"),  # has an image
        (("3", "4096", "4096", "0", "2", "0", "0", "1", "9"), "between images 4094x4096"),  # not on whole blocks
        (("1", "4096", "4096", "0", "0", "0", "0", "1", "9"), "scaled between images"),  # another format
        (("3", "4096", "4096", "0", "0", "0", "0", "1", "1"), "between images 4096x4096"),  # staging for a part of it
        (("3", "4096", "4096", "0", "0", "0", "0", "1", "9", "1"), "between images 4096x4096"),  # two layers
        (("3", "4096", "4096", "0", "0", "0", "0", "1", "9", "2"), "scaled between images"),  # into half the size
        (("3", "4096", "4096", "0", "0", "0", "0", "1", "9", "3"), "between images 4096x4096"),  # out of a 3D texture
        (("3", "4096", "4096", "0", "0", "0", "0", "1", "9", "4"), "between images 4096x4096"),  # out of a linear one
        (("1", "4096", "4096", "0", "0", "0", "0", "1", "9", "5"), "between images 4096x4096"),  # not compressed
    ],
)
def test_other_copies_are_between_images(t2t: Path, args: tuple[str, ...], line: str) -> None:
    got = out(t2t, *args)
    assert got[-3:] == [line, "written 1", "source image made, 2 recorded, 0 staging left"]
