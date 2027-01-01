"""ReadTexels, WriteTexels and the decoded ASTC images of runtime/gfx/vk/tex/vk_tex_texel.c, cut from the real source
with the texture table, the storage's texel walk and the upload batch scripted (each copy printed):

- a region is refused when empty, negative or off its format's blocks; rows and images default to its tight size.
- a mirrored texture the GPU has not written reads and writes its storage (a write marks the guest's memory); one the
  GPU owns also gets the write in its image, and every other texture lives in its image alone.
- a compressed copy into the image covers whole blocks, cut at the level's edge (MKW writes 1019x1023 texels of BC7
  into a 1024x1024 level; Vulkan VUID 00207/00208).
- an image with levels dropped at the top (Adreno, huge textures) takes NVN level n as image level n - drop: a write
  to a dropped level is done, a read of it gives zeros, and a level past the image is no copy.
- an ASTC texture decoded into RGBA8, BC7 or BC1 gives a capture its image's own bytes per level and layer and takes
  them back in the replay, where the image then counts as newer than its storage; another format or size copies
  nothing.
- each copy from or into the image follows the batch of the texture queue that made it (tex_after_queue).

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_texel.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_texel.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// Vulkan and VMA, as far as the cut uses them (no Vulkan headers in the CI)
typedef struct Img *VkImage;
typedef void *VkCommandBuffer, *VkBuffer, *VmaAllocation;
typedef uint64_t VkDeviceSize, VkPipelineStageFlags2, VkAccessFlags2;
typedef uint32_t VkImageAspectFlags, VkImageUsageFlags;
typedef enum { VK_FORMAT_R8G8B8A8_UNORM = 37, VK_FORMAT_R8G8B8A8_SRGB = 43, VK_FORMAT_BC1_RGB_UNORM_BLOCK = 131,
               VK_FORMAT_BC1_RGB_SRGB_BLOCK = 132, VK_FORMAT_BC7_UNORM_BLOCK = 145, VK_FORMAT_BC7_SRGB_BLOCK = 146 } VkFormat;
enum { VK_IMAGE_TYPE_2D = 1, VK_IMAGE_TYPE_3D = 2, VK_IMAGE_LAYOUT_GENERAL = 1, VK_IMAGE_ASPECT_COLOR_BIT = 1,
       VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_ASPECT_STENCIL_BIT = 4, VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 16 };
#define VK_WHOLE_SIZE (~0ull)
#define VK_NULL_HANDLE NULL
#define VK_PIPELINE_STAGE_2_COPY_BIT 1ull
#define VK_PIPELINE_STAGE_2_HOST_BIT 2ull
#define VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT 128ull
#define VK_ACCESS_2_TRANSFER_READ_BIT 4ull
#define VK_ACCESS_2_TRANSFER_WRITE_BIT 8ull
#define VK_ACCESS_2_HOST_READ_BIT 16ull
#define ALL_RW 32ull, 64ull
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct {
    VkDeviceSize bufferOffset;
    uint32_t bufferRowLength, bufferImageHeight;
    VkImageSubresourceLayers imageSubresource;
    VkOffset3D imageOffset;
    VkExtent3D imageExtent;
} VkBufferImageCopy;
typedef struct { VkDeviceSize src; uint32_t w, h, slices, level, layer; VkOffset3D offset; uint32_t lw, lh; } VkAstcRegion;
typedef struct { void *vma; } VkCtx;

// NVN's records, with the fields the cut reads
enum { NVN_TEXTURE_TARGET_3D = 5 };
typedef struct { uint32_t format, target, width, height, depth; } nvn_texdesc;
typedef struct { nvn_texdesc d; struct { uint64_t size; } L; uint8_t *mem; } tex_t;
typedef struct { uint8_t set_levels : 1, set_layers : 1, set_format : 1; uint8_t base_level; uint16_t min_layer, format; } view_t;
typedef struct { int xoffset, yoffset, zoffset, width, height, depth; } NVNcopyRegion;
typedef struct { uint64_t addr; } TexKey;
typedef struct {
    VkImage image;
    VkFormat format;
    int type;
    VkImageUsageFlags usage;
    uint32_t width, height, depth, levels, layers;
    uint64_t addr;
    uint8_t mirrored, gpu_owned, drop;
} VkTexImage;
typedef struct { uint8_t depth, stencil, expand_rgb, astc_bw, astc_bh, astc_srgb, astc_bc7; } TexVkFormat;
typedef struct Tex {
    VkTexImage pub;
    tex_t t;
    TexVkFormat f;
    uint32_t wgen, wt_n;
    int uploaded, released;
    uint8_t st_bound;
    uint64_t wr_fence;
    struct { uint64_t addr; } key;
    uint8_t outrun;
    int upq;
} Tex;
static inline void tex_gen_bump(uint64_t a) { (void)a; }
typedef struct { unsigned level, layer0; int nz, is3d, bw, bh, bpb; size_t wb, hb, row, img, x0, y0; } Region;
typedef struct {
    VkBuffer sb;
    VmaAllocation sa;
    uint8_t *stg;
    size_t slice, ib;
    uint32_t w, h, level;
    VkImageAspectFlags aspect;
    int rgb, fmt;
} TexRead;
typedef struct { VkFormat format; uint32_t levels, layers; uint64_t bytes[16]; } VkTexDecoded;

// formats: 1 RGBA8 (4 bytes), 2 BC7 (16 bytes 4x4)
static int nvn_fmt_bpb(uint32_t f, int *bw, int *bh) {
    *bw = *bh = f == 2 ? 4 : 1;
    return f == 2 ? 16 : f == 1 ? 4 : 0;
}
static int nvn_texels_box(const nvn_texdesc *d, unsigned level, unsigned layer, uint32_t x, uint32_t y, uint32_t z,
                          uint32_t wb, uint32_t h, void *storage, void *rows, size_t pitch, int to_linear) {
    (void)d, (void)storage, (void)rows;
    printf("storage %s level %u layer %u at %u,%u,%u %u bytes x %u rows pitch %zu\n", to_linear ? "read" : "write", level,
           layer, x, y, z, wb, h, pitch);
    return 0;
}
static void mem_mark(uint64_t a, uint64_t n) { (void)a; printf("marked %llu\n", (unsigned long long)n); }
static void vk_guest_written(uintptr_t a, uint64_t n) { (void)a, (void)n; printf("guest written\n"); }
static void log_limited(volatile int32_t *n, const char *f, ...) { (void)n, (void)f; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f) { fprintf(stderr, "%s\n", f); exit(1); }
static int tracing(uintptr_t a) { (void)a; return 0; }
static void lock(void) {}
static void unlock(void) {}

// the upload batch: staging buffers hold 0x5a, copies are printed
static int after;   // the texture queue's batch asked for
static uint8_t staging[1 << 20];
static VkCtx *vk_ctx(void) { static VkCtx c; return &c; }
static uint8_t *vk_staging(VkDeviceSize n, VkBuffer *b, VmaAllocation *a) {
    printf("staging %llu\n", (unsigned long long)n);
    memset(staging, 0x5a, sizeof staging);
    *b = (VkBuffer)1, *a = (VmaAllocation)1;
    return staging;
}
static int fail_try;
static uint8_t *vk_staging_try(VkDeviceSize n, VkBuffer *b, VmaAllocation *a) {
    printf("try %llu\n", (unsigned long long)n);
    if (fail_try) return NULL;
    *b = (VkBuffer)1, *a = (VmaAllocation)1;
    return staging;
}
static VkCommandBuffer vk_upload_begin_staging(VkDeviceSize n, VkBuffer *b, void **p) {
    printf("staging %llu\n", (unsigned long long)n);
    if (after) printf("begun after %d\n", after);
    *b = (VkBuffer)1, *p = staging;
    return (VkCommandBuffer)1;
}
static VkCommandBuffer vk_upload_begin(void) { if (after) printf("begun after %d\n", after); return (VkCommandBuffer)1; }
static void tex_after_queue(const Tex *e) { after = e->upq; }
static void vk_upload_end(void) {}
static void vk_upload_flush(int wait) { (void)wait; }
static void vk_upload_flush_over(uint64_t n) { (void)n; }
static void vmaInvalidateAllocation(void *v, VmaAllocation a, VkDeviceSize o, VkDeviceSize n) { (void)v, (void)a, (void)o, (void)n; }
static void vmaDestroyBuffer(void *v, VkBuffer b, VmaAllocation a) { (void)v, (void)b, (void)a; }
static VkPipelineStageFlags2 last_dst;
static void barrier(VkCommandBuffer cb, VkPipelineStageFlags2 a, VkAccessFlags2 b, VkPipelineStageFlags2 c, VkAccessFlags2 d) {
    (void)cb, (void)a, (void)b, (void)d;
    last_dst = c;
}
static void copies(const char *dir, uint32_t n, const VkBufferImageCopy *rg) {
    for (uint32_t k = 0; k < n; k++)
        printf("image %s level %u layer %u+%u at %d,%d,%d %ux%ux%u from %llu\n", dir, rg[k].imageSubresource.mipLevel,
               rg[k].imageSubresource.baseArrayLayer, rg[k].imageSubresource.layerCount, rg[k].imageOffset.x,
               rg[k].imageOffset.y, rg[k].imageOffset.z, rg[k].imageExtent.width, rg[k].imageExtent.height,
               rg[k].imageExtent.depth, (unsigned long long)rg[k].bufferOffset);
}
static void vkCmdCopyImageToBuffer(VkCommandBuffer cb, VkImage i, int l, VkBuffer b, uint32_t n, const VkBufferImageCopy *rg) {
    (void)cb, (void)i, (void)l, (void)b;
    copies("read", n, rg);
}
static void vkCmdCopyBufferToImage(VkCommandBuffer cb, VkBuffer b, VkImage i, int l, uint32_t n, const VkBufferImageCopy *rg) {
    (void)cb, (void)i, (void)l, (void)b;
    copies("write", n, rg);
}
static void shrink_rgb(int f, const uint8_t *s, uint8_t *d, uint32_t w) { (void)f, (void)s, (void)d, (void)w; }
static void expand_rgb(int f, const uint8_t *s, uint8_t *d, uint32_t w) { (void)f, (void)s, (void)d, (void)w; }
static int vk_astc_gpu(void) { return 0; }
enum { PERF_ASTC };
static uint64_t perf_begin(void) { return 0; }
static void perf_end(int c, uint64_t t) { (void)c, (void)t; }
static void astc_decode_ldr_mt(const uint8_t *b, uint32_t w, uint32_t h, int bw, int bh, int srgb, uint8_t *out) {
    (void)b, (void)bw, (void)bh, (void)srgb, (void)out;
    printf("astc decoded %ux%u\n", w, h);
}
static int vk_astc_record(VkCommandBuffer cb, VkBuffer b, VkDeviceSize n, const VkAstcRegion *r, int nr, uint32_t bw,
                          uint32_t bh, int srgb, VkImage img, VkImageAspectFlags a, int bc7, VkBuffer rb) {
    (void)cb, (void)b, (void)n, (void)r, (void)nr, (void)bw, (void)bh, (void)srgb, (void)img, (void)a, (void)bc7, (void)rb;
    return 0;
}
static uint64_t vk_exec_recording_fence(void) { return 0; }

// the texture table: one entry, found by its storage address unless released
static Tex the;
static int by_key;
static Tex *entry_of(const tex_t *t) { (void)t; return &the; }
static void make_key(const tex_t *t, TexKey *k) { k->addr = (uintptr_t)t->mem; }
static Tex *nvn_hm_get(void *m, const TexKey *k) { (void)m, (void)k; return &the; }
static void make_fresh(Tex *e) { (void)e; }
static int vk_mem_changed(uint64_t a, uint64_t n, uint32_t since, uint32_t *now) { (void)a, (void)n, (void)since; *now = 3; return 0; }

#include "texel.inc"

static uint8_t rows[1 << 20];
static tex_t tex(uint32_t fmt, uint32_t w, uint32_t h) {
    static uint8_t storage[16];
    tex_t t = {{fmt, 1, w, h, 1}, {(uint64_t)w * h * 4}, storage};
    return t;
}
// the entry: an image of the texture's size and 11 levels, mirrored or not, GPU-written or not
static void image(const tex_t *t, int mirrored, int gpu) {
    memset(&the, 0, sizeof the);
    the.t = *t, the.pub.image = (VkImage)1, the.pub.width = t->d.width, the.pub.height = t->d.height, the.pub.depth = 1;
    the.pub.levels = 11, the.pub.layers = 1, the.pub.mirrored = (uint8_t)mirrored, the.pub.gpu_owned = (uint8_t)gpu;
    the.pub.type = VK_IMAGE_TYPE_2D;
}

int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "pre")) {
        tex_t t = tex(1, 64, 64);
        image(&t, 1, 1);
        NVNcopyRegion r = {8, 4, 0, 16, 2, 1};
        Region g;
        TexRead rd;
        if (!region_of(&t, NULL, &r, 0, 0, &g)) abort();
        fail_try = 1;
        if (image_read_prepare(&the, &g, &r, &rd, 1)) abort();
        fail_try = 0;
        if (!image_read_prepare(&the, &g, &r, &rd, 1)) abort();
        image_read_record_in((VkCommandBuffer)1, &the, &g, &r, &rd);
        printf("then wait:%s%s\n", last_dst & VK_PIPELINE_STAGE_2_HOST_BIT ? " cpu" : "",
               last_dst & VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT ? " gpu" : "");
        image_read_rows(&g, &rd, NULL);
    }
    if (!strcmp(s, "region")) {   // BC7 (16-byte 4x4 blocks): x,y,z w,h,d, view level and layer, row, img
        tex_t t = tex(2, 1024, 1024);
        struct { NVNcopyRegion r; int level, layer; uint64_t row, img; } c[] = {
            {{0, 0, 0, 1019, 1023, 1}, 0, 0, 0, 0}, {{4, 8, 2, 8, 4, 0}, 2, 3, 512, 8192}, {{2, 0, 0, 4, 4, 1}, 0, 0, 0, 0},
            {{0, 0, 0, 0, 4, 1}, 0, 0, 0, 0},       {{0, -4, 0, 4, 4, 1}, 0, 0, 0, 0},        {{0, 0, 0, 4, 4, -1}, 0, 0, 0, 0},
        };
        for (unsigned i = 0; i < sizeof c / sizeof *c; i++) {
            view_t v = {.set_levels = 1, .set_layers = 1, .base_level = (uint8_t)c[i].level, .min_layer = (uint16_t)c[i].layer};
            Region g;
            if (!region_of(&t, &v, &c[i].r, c[i].row, c[i].img, &g)) { printf("refused\n"); continue; }
            printf("level %u layer %u nz %d wb %zu hb %zu row %zu img %zu x0 %zu y0 %zu\n", g.level, g.layer0, g.nz, g.wb, g.hb,
                   g.row, g.img, g.x0, g.y0);
        }
    }
    if (!strcmp(s, "rw")) {   // argv[2]: read or write; argv[3]: storage, gpu (mirrored and GPU-written) or image
        int write = !strcmp(argv[2], "write");
        tex_t t = tex(1, 64, 64);
        image(&t, strcmp(argv[3], "image") != 0, !strcmp(argv[3], "gpu"));
        the.uploaded = 1, the.upq = argc > 4 ? atoi(argv[4]) : 0;
        NVNcopyRegion r = {8, 4, 0, 16, 2, 1};
        if (write) vk_write_texels(&t, NULL, &r, rows, 0, 0);
        else vk_read_texels(&t, NULL, &r, rows, 0, 0);
        printf("wt_n %u first byte %#x\n", the.wt_n, rows[0]);
    }
    if (!strcmp(s, "view-format")) {   // a view of another format: no write at all
        tex_t t = tex(1, 64, 64);
        image(&t, 1, 0);
        view_t v = {.set_format = 1, .format = 2};
        NVNcopyRegion r = {0, 0, 0, 4, 4, 1};
        vk_write_texels(&t, &v, &r, rows, 0, 0);
        printf("done\n");
    }
    if (!strcmp(s, "edge")) {   // BC7 1024x1024 in its image; argv[2..7] x y w h level, argv[8] drop, argv[9] read
        tex_t t = tex(2, 1024, 1024);
        image(&t, 0, 1);
        the.pub.drop = (uint8_t)atoi(argv[7]), the.pub.levels = 11u - the.pub.drop;
        the.pub.width >>= the.pub.drop, the.pub.height >>= the.pub.drop;
        NVNcopyRegion r = {atoi(argv[2]), atoi(argv[3]), 0, atoi(argv[4]), atoi(argv[5]), 1};
        view_t v = {.set_levels = 1, .base_level = (uint8_t)atoi(argv[6])};
        memset(rows, 0x11, 64);
        if (argc > 8) {
            vk_read_texels(&t, &v, &r, rows, 0, 0);
            printf("first byte %#x\n", rows[0]);
        } else {
            Region g;
            region_of(&t, &v, &r, 0, 0, &g);
            printf("result %d\n", image_texels(&the, &g, &r, rows, 1));
        }
    }
    if (!strcmp(s, "decoded")) {   // ASTC decoded into argv[2] (a VkFormat number), 100x60, argv[3] levels, 6 layers
        tex_t t = tex(1, 100, 60);
        image(&t, 0, 0);
        the.f.astc_bw = argc > 5 ? 0 : 6, the.pub.format = (VkFormat)atoi(argv[2]), the.pub.levels = (uint32_t)atoi(argv[3]);
        the.pub.layers = 6;
        if (argc > 4 && !strcmp(argv[4], "3d")) the.pub.type = VK_IMAGE_TYPE_3D, the.pub.depth = 8;
        if (argc > 4 && !strcmp(argv[4], "released")) the.released = 1;
        VkTexDecoded d;
        if (!vk_texture_decoded(&t, &d)) { printf("none\n"); return 0; }
        printf("format %d levels %u layers %u bytes", d.format, d.levels, d.layers);
        for (uint32_t l = 0; l < d.levels; l++) printf(" %llu", (unsigned long long)d.bytes[l]);
        printf("\n");
    }
    if (!strcmp(s, "decoded-copy")) {   // BC7 100x60 3 levels 6 layers; argv[2] read or write, then format level layer n bytes
        tex_t t = tex(1, 100, 60);
        image(&t, 1, 0);
        the.f.astc_bw = 6, the.pub.format = VK_FORMAT_BC7_UNORM_BLOCK, the.pub.levels = 3, the.pub.layers = 6;
        int write = !strcmp(argv[2], "write");
        the.upq = argc > 8 ? atoi(argv[8]) : 0;
        memset(rows, 0x33, 16);
        int ok = vk_texture_decoded_copy(&t, (VkFormat)atoi(argv[3]), (uint32_t)atoi(argv[4]), (uint32_t)atoi(argv[5]),
                                         (uint32_t)atoi(argv[6]), rows, (uint64_t)atoll(argv[7]), write);
        printf("result %d gpu_owned %d uploaded %d wgen %u first byte %#x\n", ok, the.pub.gpu_owned, the.uploaded, the.wgen,
               write ? staging[0] : rows[0]);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"texel.inc": srccut.between(SOURCE, "int region_of(", "// A storage image may be written")}
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("vk_tex_texel"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_preparation_never_calls_the_trimming_allocator(exe: Path) -> None:
    # the CPU, and a later submission that renders into the texture, both wait for the copy
    assert out(exe, "pre") == [
        "try 128",
        "try 128",
        "image read level 0 layer 0+1 at 8,4,0 16x2x1 from 0",
        "then wait: cpu gpu",
    ]


def test_region_of_sizes_rows_in_whole_blocks_and_refuses_bad_ones(exe: Path) -> None:
    # 1019x1023 of BC7: 255 blocks of 16 bytes by 256 rows of blocks; a depth of 0 is one slice; the view picks level
    # and layer, row and image pitches are the caller's; an x off the 4-texel blocks, an empty width, a negative offset
    # or depth are refused
    assert out(exe, "region") == [
        "level 0 layer 0 nz 1 wb 4080 hb 256 row 4080 img 1044480 x0 0 y0 0",
        "level 2 layer 3 nz 1 wb 32 hb 1 row 512 img 8192 x0 16 y0 2",
        "refused",
        "refused",
        "refused",
        "refused",
    ]


@pytest.mark.parametrize(
    ("mode", "kind", "lines"),
    [
        # a mirrored texture the GPU has not written: its storage; the game's rows read into are marked as written
        (
            "read",
            "storage",
            ["storage read level 0 layer 0 at 32,4,0 64 bytes x 2 rows pitch 64", "marked 128", "wt_n 0 first byte 0"],
        ),
        # the GPU's render is in the image: read back from it through staging
        (
            "read",
            "gpu",
            [
                "staging 128",
                "image read level 0 layer 0+1 at 8,4,0 16x2x1 from 0",
                "marked 128",
                "wt_n 0 first byte 0x5a",
            ],
        ),
        (
            "read",
            "image",
            [
                "staging 128",
                "image read level 0 layer 0+1 at 8,4,0 16x2x1 from 0",
                "marked 128",
                "wt_n 0 first byte 0x5a",
            ],
        ),
        # written to the storage (marked), and counted against the last upload
        (
            "write",
            "storage",
            [
                "storage write level 0 layer 0 at 32,4,0 64 bytes x 2 rows pitch 64",
                "marked 16384",
                "guest written",
                "wt_n 1 first byte 0",
            ],
        ),
        # GPU-owned: the storage and the image
        (
            "write",
            "gpu",
            [
                "storage write level 0 layer 0 at 32,4,0 64 bytes x 2 rows pitch 64",
                "marked 16384",
                "guest written",
                "staging 128",
                "image write level 0 layer 0+1 at 8,4,0 16x2x1 from 0",
                "wt_n 0 first byte 0",
            ],
        ),
        (
            "write",
            "image",
            ["staging 128", "image write level 0 layer 0+1 at 8,4,0 16x2x1 from 0", "wt_n 0 first byte 0"],
        ),
    ],
)
def test_texels_go_to_the_storage_or_the_image(exe: Path, mode: str, kind: str, lines: list[str]) -> None:
    assert out(exe, "rw", mode, kind) == lines


def test_a_write_through_a_view_of_another_format_is_refused(exe: Path) -> None:
    assert out(exe, "view-format") == ["done"]


@pytest.mark.parametrize(
    ("region", "copy"),
    [
        # MKW's 1019x1023 BC7 write: whole blocks, 1020x1024
        (("0", "0", "1019", "1023", "0"), "image write level 0 layer 0+1 at 0,0,0 1020x1024x1 from 0"),
        # 10 texels at x 1016 are 3 blocks, cut at the level's edge: 8
        (("1016", "0", "10", "4", "0"), "image write level 0 layer 0+1 at 1016,0,0 8x4x1 from 0"),
        # level 9 is 2x2: one block, cut to the level
        (("0", "0", "2", "2", "9"), "image write level 9 layer 0+1 at 0,0,0 2x2x1 from 0"),
    ],
)
def test_compressed_writes_cover_whole_blocks_within_the_level(exe: Path, region: tuple[str, ...], copy: str) -> None:
    assert out(exe, "edge", *region, "0")[1:] == [copy, "result 1"]


def test_dropped_levels_shift_the_image_level(exe: Path) -> None:
    # 2 levels dropped: NVN level 3 (128x128) is image level 1; a write to level 1 is done without a copy; a read of
    # it gives zeros; NVN level 11 is past the image
    assert out(exe, "edge", "0", "0", "128", "128", "3", "2")[1:] == [
        "image write level 1 layer 0+1 at 0,0,0 128x128x1 from 0",
        "result 1",
    ]
    assert out(exe, "edge", "0", "0", "4", "4", "1", "2") == ["result 1"]
    assert out(exe, "edge", "0", "0", "4", "4", "1", "2", "read") == ["marked 16", "first byte 0"]
    assert out(exe, "edge", "0", "0", "4", "4", "11", "2") == ["result 0"]


@pytest.mark.parametrize(
    ("args", "line"),
    [
        # BC7: 25x15 blocks of 16 bytes, then 50x30 (13x8) and 25x15 (7x4)
        (("145", "3"), "format 145 levels 3 layers 6 bytes 6000 1664 448"),
        # BC1: 8 bytes a block
        (("131", "2"), "format 131 levels 2 layers 6 bytes 3000 832"),
        # RGBA8: 4 bytes a texel; past 16 levels, 16, the last 1x1
        (("37", "20"), "format 37 levels 16 layers 6 bytes 24000 6000 1500 336 72 12 4 4 4 4 4 4 4 4 4 4"),
        # a 3D image: one layer of all its slices
        (("145", "2", "3d"), "format 145 levels 2 layers 1 bytes 48000 6656"),
        (("145", "3", "released"), "none"),
        (("44", "3"), "none"),
        (("145", "3", "-", "not-astc"), "none"),
    ],
)
def test_decoded_astc_image_sizes(exe: Path, args: tuple[str, ...], line: str) -> None:
    assert out(exe, "decoded", *args) == [line]


def test_decoded_copy_reads_and_writes_the_image(exe: Path) -> None:
    # level 1 of BC7 100x60 is 1664 bytes a layer: two layers from layer 4
    assert out(exe, "decoded-copy", "read", "145", "1", "4", "2", "3328") == [
        "staging 3328",
        "image read level 1 layer 4+2 at 0,0,0 50x30x1 from 0",
        "result 1 gpu_owned 0 uploaded 0 wgen 0 first byte 0x5a",
    ]
    # the replay writes them back; the mirrored image is now newer than its storage
    assert out(exe, "decoded-copy", "write", "145", "1", "4", "2", "3328") == [
        "staging 3328",
        "image write level 1 layer 4+2 at 0,0,0 50x30x1 from 0",
        "result 1 gpu_owned 1 uploaded 1 wgen 3 first byte 0x33",
    ]


@pytest.mark.parametrize(
    "args",
    [
        ("131", "1", "4", "2", "3328"),  # another format: another ASTC setting or GPU made the capture
        ("145", "1", "4", "2", "3000"),  # another size
        ("145", "1", "5", "2", "3328"),  # past the image's layers
        ("145", "3", "0", "1", "100"),  # no such level
    ],
)
def test_decoded_copy_of_another_image_copies_nothing(exe: Path, args: tuple[str, ...]) -> None:
    assert out(exe, "decoded-copy", "write", *args) == ["result 0 gpu_owned 0 uploaded 0 wgen 0 first byte 0"]


@pytest.mark.parametrize(
    "args",
    [
        ("rw", "read", "image", "6"),
        ("rw", "write", "image", "6"),
        ("decoded-copy", "read", "145", "1", "4", "2", "3328", "6"),
        ("decoded-copy", "write", "145", "1", "4", "2", "3328", "6"),
    ],
)
def test_a_copy_follows_the_batch_that_made_the_image(exe: Path, args: tuple[str, ...]) -> None:
    lines = out(exe, *args)
    assert lines.index("begun after 6") == next(i for i, x in enumerate(lines) if x.startswith("image ")) - 1
