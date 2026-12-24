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
- counter_cb: a timestamp moved to its GPU end at the fence marks its page (MKW_PAGE_MARKS), and one a later submit
  wrote over is left alone, unmarked.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_xfer.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_xfer.c"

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
static uint64_t rt_ticks(void) { return 150; }
static void write_counter(uint64_t addr, uint64_t counter) { (void)addr, (void)counter; }
static uint64_t marked, bytes;
static void mem_mark(uint64_t a, uint64_t n) { marked = a, bytes = n; }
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
    return 0;
}
"""


def test_a_timestamp_moved_at_the_fence_marks_its_page(tmp_path: Path) -> None:
    cut = (
        srccut.between(SOURCE, "typedef struct { uint64_t fence, last;", "static int gpu_end_mode(")
        + srccut.function(SOURCE, "static void counter_cb(")
    )  # fmt: skip
    r = srccut.run(srccut.build(tmp_path, COUNTER, {"counter.inc": cut}))
    assert r.stdout.splitlines() == ["140 1 8", "140 0 0"], r.stderr


DROPPED = r"""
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
} VkTexImage;
typedef struct { int format, target, width, height, levels; } nvn_desc;
typedef struct { nvn_desc d; int id; } tex_t;
typedef struct { uint8_t set_levels, set_layers; uint32_t base_level, min_layer; } view_t;
typedef struct { int xoffset, yoffset, zoffset, width, height, depth; } NVNcopyRegion;
typedef struct { const tex_t *src, *dst; view_t sv, dv; uint8_t has_sv, has_dv; NVNcopyRegion sr, dr; } p_copy_t2t;
typedef struct { int vk, ideal, expand_rgb, astc_bw, astc_bh, astc_bc7; } TexVkFormat;
enum { W_FORMAT, W_REGION };
#define warn_once(w, ...) (printf("skip: " __VA_ARGS__), printf("\n"))
static void rt_log(const char *f, ...) { printf("log: %.22s\n", f); }
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }

// formats: 1 RGBA8, 2 ASTC 8x8 re-encoded as BC7
static int tex_vk_format(int f, TexVkFormat *o) {
    *o = (TexVkFormat){f, f, 0, f == 2 ? 8 : 0, f == 2 ? 8 : 0, f == 2};
    return f == 1 || f == 2;
}
static int nvn_fmt_bpb(int f, int *bw, int *bh) {
    *bw = *bh = f == 2 ? 8 : 1;
    return f == 2 ? 16 : 4;
}
static VkTexImage images[2];
static const VkTexImage *vk_texture_get(const tex_t *t) { return &images[t->id]; }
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


@pytest.fixture(scope="module")
def dropped(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.function(SOURCE, "static uint32_t max1(")
        + srccut.between(SOURCE, "typedef struct {\n    const VkTexImage *img;", "// Resolves tex, its view")
        + srccut.function(SOURCE, "static int sub_resolve(")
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
