"""The pieces of the texture image maker (runtime/gfx/vk/tex/vk_tex_image.c) that decide without a GPU, cut from the
real source and built against a stand-in Vulkan (the names the cuts use, no headers, so the CI runs it too):

- tex_drop: Adreno / Turnip cuts 2D images of 8192 texels or more to 1024 (MKW_TEX_MAX), the Odin 2's 5.5 GiB of
  sparse terrain at the first race (4a5fa6a1); other GPUs keep them whole, 3D and multisampled images always.
- tex_quality_drop: re-encoded ASTC textures of 1024-4095 texels lose MKW_TEX_DROP top levels (auto: from the GPU's
  type and VRAM), the menu's Texture quality 1 or 2 from any size, never below a 32-texel level (4cc60a2e).
- vram_over: Texture quality Dynamic drops one top level from 1024-4095 texels once the allocations in the largest
  device-local heap pass 85% of its budget, and stops below 80%; blocks and the driver's usage, which stay high after
  textures are freed, do not count (#1308).
- usage_ok: an image the driver refuses with its usages together is refused (#174, R8G8_UNORM with STORAGE and an
  sRGB twin in its view list on ANV), and one past the query's maxExtent / mips / layers / samples is refused before
  vkCreateImage fails (319006e2: the old check took the VkResult alone); the driver is asked once per kind of image,
  not once per shape.
- vk_format_numeric: compute images with an integer format are read as integer images (4d8830fb).
- vk_srgb_twin and vk_texture_view_format: a listed render target is viewed in its own format or its twin only.
- lists_formats: an image viewed in a format outside its list (block views, the ASTC decoder's R32_UINT) has no list.
- format_list_default: the list is for RADV and integrated GPUs, not for AMD's own driver (#1213, waves with no push).
- image_format: folded sRGB / UNORM twins create their VkImage in the key's UNORM format (RGBA8_SRGB -> R8G8B8A8_UNORM,
  RGBX8_SRGB -> RGBX8), while compressed sRGB formats (BC7_SRGB) keep their own format.
- image_never_fits: an image larger than every heap fails without the out-of-memory relief (#1244: an RX 580's 22.9 GB
  terrain array with sparse images off trimmed every texture and waited for the GPU each frame, 3 fps).
- vma_image: with VRAM nearly full a texture made ahead of its first draw (MKW_TEX_PREFETCH=bind) takes only room the
  blocks already have; new blocks doubled a simulated 4 GB card's late race frames (13 -> 27, p4-1..4, 27/12/2026).
  The replay's own images, and the other prefetch modes', go on as before.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_image.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_image.c"
TEXTURE = ROOT / "runtime/gfx/vk/tex/vk_texture.c"

HARNESS = r"""
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef enum {
    VK_FORMAT_UNDEFINED = 0, VK_FORMAT_R8_UNORM = 9, VK_FORMAT_R8_SRGB = 15, VK_FORMAT_R8G8_UNORM = 16,
    VK_FORMAT_R8G8_SRGB = 22, VK_FORMAT_R8G8B8A8_UNORM = 37, VK_FORMAT_R8G8B8A8_SRGB = 43,
    VK_FORMAT_B8G8R8A8_UNORM = 44, VK_FORMAT_B8G8R8A8_SRGB = 50, VK_FORMAT_A8B8G8R8_UNORM_PACK32 = 51,
    VK_FORMAT_A8B8G8R8_SRGB_PACK32 = 57, VK_FORMAT_R16_UNORM = 70, VK_FORMAT_R32_SFLOAT = 100,
    VK_FORMAT_R8_UINT = 13, VK_FORMAT_R8G8_UINT = 20, VK_FORMAT_R8G8B8A8_UINT = 41, VK_FORMAT_R16_UINT = 74,
    VK_FORMAT_R16G16_UINT = 81, VK_FORMAT_R16G16B16A16_UINT = 95, VK_FORMAT_R32_UINT = 98, VK_FORMAT_R32G32_UINT = 101,
    VK_FORMAT_R32G32B32A32_UINT = 107, VK_FORMAT_A2B10G10R10_UINT_PACK32 = 62, VK_FORMAT_R8_SINT = 14,
    VK_FORMAT_R8G8_SINT = 21, VK_FORMAT_R8G8B8A8_SINT = 42, VK_FORMAT_R16_SINT = 75, VK_FORMAT_R16G16_SINT = 82,
    VK_FORMAT_R16G16B16A16_SINT = 96, VK_FORMAT_R32_SINT = 99, VK_FORMAT_R32G32_SINT = 102,
    VK_FORMAT_R32G32B32A32_SINT = 108, VK_FORMAT_BC7_UNORM_BLOCK = 145, VK_FORMAT_BC7_SRGB_BLOCK = 146,
} VkFormat;
typedef enum { VK_IMAGE_TYPE_1D, VK_IMAGE_TYPE_2D, VK_IMAGE_TYPE_3D } VkImageType;
typedef enum { VK_IMAGE_TILING_OPTIMAL, VK_IMAGE_TILING_LINEAR } VkImageTiling;
typedef enum { VK_SUCCESS = 0, VK_ERROR_FORMAT_NOT_SUPPORTED = -11 } VkResult;
typedef enum { VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1, VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2 } VkPhysicalDeviceType;
typedef enum {
    VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_FORMAT_INFO_2 = 1, VK_STRUCTURE_TYPE_IMAGE_FORMAT_PROPERTIES_2 = 2,
} VkStructureType;
typedef uint32_t VkImageUsageFlags, VkImageCreateFlags, VkSampleCountFlags, VkMemoryHeapFlags;
enum { VK_IMAGE_USAGE_SAMPLED_BIT = 4, VK_IMAGE_USAGE_STORAGE_BIT = 8, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1 };
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct {
    VkStructureType sType; const void *pNext; VkImageCreateFlags flags; VkImageType imageType; VkFormat format;
    VkExtent3D extent; uint32_t mipLevels, arrayLayers; uint32_t samples; VkImageTiling tiling; VkImageUsageFlags usage;
} VkImageCreateInfo;
typedef struct {
    VkStructureType sType; const void *pNext; VkFormat format; VkImageType type; VkImageTiling tiling;
    VkImageUsageFlags usage; VkImageCreateFlags flags;
} VkPhysicalDeviceImageFormatInfo2;
typedef struct { VkExtent3D maxExtent; uint32_t maxMipLevels, maxArrayLayers; VkSampleCountFlags sampleCounts; }
    VkImageFormatProperties;
typedef struct { VkStructureType sType; void *pNext; VkImageFormatProperties imageFormatProperties; }
    VkImageFormatProperties2;
#define VK_MAX_MEMORY_HEAPS 2
typedef void *VmaAllocator;
typedef struct { struct { uint64_t blockBytes, allocationBytes; } statistics; uint64_t usage, budget; } VmaBudget;
typedef struct {
    void *phys;
    VmaAllocator vma;
    struct { uint32_t vendorID; VkPhysicalDeviceType deviceType; } props;
    struct { uint32_t memoryHeapCount; struct { uint64_t size; VkMemoryHeapFlags flags; } memoryHeaps[2]; } mem_props;
} VkCtx;
typedef struct { int astc_bc7, alpha_one; VkFormat vk; } TexVkFormat;
typedef struct { int listed; VkFormat format, twin; } VkTexImage;
enum {
    NVN_TEXTURE_FLAGS_COMPRESSIBLE = 1 << 1,
    NVN_TEXTURE_FLAGS_IMAGE = 1 << 7,
    NVN_TEXTURE_FLAGS_ADAPTIVE_ZCULL = 1 << 8,
    NVN_TEXTURE_FLAGS_ZCULL_SUPPORT_STENCIL = 1 << 9,
};
typedef struct { int target, format, flags; } nvn_texdesc;
typedef struct { void *mem; nvn_texdesc d; uint8_t has_layout, layout[8]; } tex_t;
typedef struct { uint64_t addr; nvn_texdesc d; uint8_t has_layout, layout[8]; } TexKey;

static int tex_vk_format(int nvn_format, TexVkFormat *o) {
    memset(o, 0, sizeof *o);
    switch (nvn_format) {
    case 0x25: o->vk = VK_FORMAT_R8G8B8A8_UNORM; return 1;
    case 0x38: o->vk = VK_FORMAT_R8G8B8A8_SRGB; return 1;
    case 0x6D: o->vk = VK_FORMAT_R8G8B8A8_UNORM; o->alpha_one = 1; return 1;
    case 0x37: o->vk = VK_FORMAT_R8G8B8A8_SRGB; o->alpha_one = 1; return 1;
    case 0x4D: o->vk = VK_FORMAT_BC7_UNORM_BLOCK; return 1;
    case 0x4E: o->vk = VK_FORMAT_BC7_SRGB_BLOCK; return 1;
    default: return 0;
    }
}
enum { GFX_TYPE_FLOAT, GFX_TYPE_SINT, GFX_TYPE_UINT };
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }

static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static const char *cfg_get(const char *k) { return getenv(k); }
static const char *cfg_value(const char *k) { const char *v = getenv(k); return v ? v : "full"; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static int auto_discrete = -1;
static unsigned long long auto_mib;
static uint32_t vk_default_tex_drop(int discrete, uint64_t vram_mib) {   // vk_defaults.c, tested on its own
    auto_discrete = discrete, auto_mib = (unsigned long long)vram_mib;
    return 1;
}
static uint64_t heap_allocs, heap_budget;   // the device-local heap's, as VMA reports them
static void vmaGetHeapBudgets(VmaAllocator a, VmaBudget *b) {
    (void)a;
    b[0] = (VmaBudget){{64ull << 20, 64ull << 20}, 64ull << 20, 256ull << 20};
    uint64_t kept = heap_budget / 100 * 98;   // what the freed textures leave behind: never falls (#1308)
    b[1] = (VmaBudget){{kept, heap_allocs}, kept, heap_budget};
}
static int32_t plat_inc32(volatile int32_t *p) { return __atomic_add_fetch(p, 1, __ATOMIC_SEQ_CST); }
static int queries;
static VkResult vkGetPhysicalDeviceImageFormatProperties2(void *phys, const VkPhysicalDeviceImageFormatInfo2 *fi,
                                                          VkImageFormatProperties2 *p) {
    (void)phys;
    queries++;
    if (fi->format == VK_FORMAT_R8G8_UNORM && (fi->usage & VK_IMAGE_USAGE_STORAGE_BIT) && fi->pNext)
        return VK_ERROR_FORMAT_NOT_SUPPORTED;   // ANV, #174
    p->imageFormatProperties = (VkImageFormatProperties){{16384, 16384, 2048}, 15, 2048, 1 | 2 | 4};
    return VK_SUCCESS;
}

#include "tex_drop.inc"
#include "vram_over.inc"
#include "tex_quality_drop.inc"
#include "usage_ok.inc"
#include "numeric.inc"
#include "twin.inc"
#include "view_format.inc"
#include "make_key.inc"
#include "image_format.inc"

static VkImageCreateInfo image(VkFormat f, uint32_t w, uint32_t h, uint32_t mips) {
    return (VkImageCreateInfo){.imageType = VK_IMAGE_TYPE_2D, .format = f, .extent = {w, h, 1}, .mipLevels = mips,
                               .arrayLayers = 1, .samples = 1, .tiling = VK_IMAGE_TILING_OPTIMAL,
                               .usage = VK_IMAGE_USAGE_SAMPLED_BIT};
}

static void usage(void) {
    int list = 1;
    VkImageCreateInfo ci = image(VK_FORMAT_R8G8_UNORM, 256, 256, 1);
    ci.usage |= VK_IMAGE_USAGE_STORAGE_BIT;
    ci.pNext = &list;
    assert(!usage_ok(&ci));                          // refused together (#174)
    ci.pNext = NULL;
    assert(usage_ok(&ci));                           // without the view list, taken
    ci = image(VK_FORMAT_R8G8B8A8_UNORM, 256, 256, 9);
    assert(usage_ok(&ci));
    int asked = queries;
    ci.extent = (VkExtent3D){512, 512, 1}, ci.mipLevels = 10;
    assert(usage_ok(&ci) && queries == asked);       // another shape of the same kind: no new query
    ci.extent.width = 32768;
    assert(!usage_ok(&ci) && queries == asked);      // past maxExtent: refused from the kept limits
    ci.extent.width = 512, ci.mipLevels = 16;
    assert(!usage_ok(&ci));
    ci.mipLevels = 10, ci.arrayLayers = 4096;
    assert(!usage_ok(&ci));
    ci.arrayLayers = 1, ci.samples = 8;
    assert(!usage_ok(&ci));
    ci.samples = 4;
    assert(usage_ok(&ci) && queries == asked);
    ci.tiling = VK_IMAGE_TILING_LINEAR;
    assert(usage_ok(&ci) && queries == asked + 1);   // the tiling is part of the kind
}

static void formats(void) {
    assert(vk_format_numeric(VK_FORMAT_R32_UINT) == GFX_TYPE_UINT);
    assert(vk_format_numeric(VK_FORMAT_A2B10G10R10_UINT_PACK32) == GFX_TYPE_UINT);
    assert(vk_format_numeric(VK_FORMAT_R16G16_SINT) == GFX_TYPE_SINT);
    assert(vk_format_numeric(VK_FORMAT_R8G8B8A8_UNORM) == GFX_TYPE_FLOAT);
    assert(vk_format_numeric(VK_FORMAT_R32_SFLOAT) == GFX_TYPE_FLOAT);
    assert(vk_srgb_twin(VK_FORMAT_R8G8B8A8_UNORM) == VK_FORMAT_R8G8B8A8_SRGB);
    assert(vk_srgb_twin(VK_FORMAT_B8G8R8A8_SRGB) == VK_FORMAT_B8G8R8A8_UNORM);
    assert(vk_srgb_twin(VK_FORMAT_R16_UNORM) == VK_FORMAT_UNDEFINED);
    VkTexImage img = {0, VK_FORMAT_R8G8B8A8_UNORM, VK_FORMAT_R8G8B8A8_SRGB};
    assert(vk_texture_view_format(&img, VK_FORMAT_R32_UINT) == VK_FORMAT_R32_UINT);   // not listed: any view
    img.listed = 1;
    assert(vk_texture_view_format(&img, VK_FORMAT_R8G8B8A8_SRGB) == VK_FORMAT_R8G8B8A8_SRGB);
    assert(vk_texture_view_format(&img, VK_FORMAT_R32_UINT) == VK_FORMAT_R8G8B8A8_UNORM);
}

static void imgfmt(void) {
    const struct { int nvn; VkFormat vk; int alpha_one; } cases[] = {
        {0x38, VK_FORMAT_R8G8B8A8_UNORM, 0},   // RGBA8_SRGB -> R8G8B8A8_UNORM (37)
        {0x25, VK_FORMAT_R8G8B8A8_UNORM, 0},   // RGBA8 -> R8G8B8A8_UNORM (37)
        {0x4E, VK_FORMAT_BC7_SRGB_BLOCK, 0},   // BC7_SRGB stays BC7_SRGB (compressed not folded)
        {0x37, VK_FORMAT_R8G8B8A8_UNORM, 1},   // RGBX8_SRGB -> RGBX8 (UNORM + alpha_one)
    };
    for (size_t i = 0; i < sizeof cases / sizeof *cases; i++) {
        tex_t t = {.mem = (void *)(uintptr_t)0x80001000ull, .d = {.target = 1, .format = cases[i].nvn}};
        TexKey k;
        make_key(&t, &k);
        TexVkFormat f;
        assert(image_format(&t, &k, &f));
        assert(f.vk == cases[i].vk && f.alpha_one == cases[i].alpha_one);
    }
}

int main(int argc, char **argv) {
    const char *e = getenv("TEST_VENDOR"), *d = getenv("TEST_DISCRETE"), *v = getenv("TEST_VRAM_MIB");
    ctx.props.vendorID = e ? (uint32_t)strtoul(e, 0, 0) : 0x1002;
    ctx.props.deviceType = d && atoi(d) ? VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU : VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU;
    ctx.vma = &ctx;
    ctx.mem_props.memoryHeapCount = 2;
    ctx.mem_props.memoryHeaps[0].size = 256ull << 20, ctx.mem_props.memoryHeaps[0].flags = 0;
    ctx.mem_props.memoryHeaps[1].size = (v ? strtoull(v, 0, 10) : 2048) << 20;
    ctx.mem_props.memoryHeaps[1].flags = VK_MEMORY_HEAP_DEVICE_LOCAL_BIT;
    for (int i = 2; i + 4 < argc + 1 && !strcmp(argv[1], "drop"); i += 5)   // W H LEVELS TYPE SAMPLES ...
        printf("%u\n", tex_drop((VkImageType)atoi(argv[i + 3]), (uint32_t)atoi(argv[i]), (uint32_t)atoi(argv[i + 1]),
                                (uint32_t)atoi(argv[i + 2]), (uint32_t)atoi(argv[i + 4])));
    for (int i = 2; i + 3 < argc + 1 && !strcmp(argv[1], "qdrop"); i += 4) {   // W H LEVELS ASTC ...
        TexVkFormat f = {atoi(argv[i + 3])};
        printf("%u\n", tex_quality_drop(&f, (uint32_t)atoi(argv[i]), (uint32_t)atoi(argv[i + 1]), (uint32_t)atoi(argv[i + 2])));
    }
    if (!strcmp(argv[1], "qdrop")) printf("auto %d %llu\n", auto_discrete, auto_mib);
    // dyn BUDGET_MIB, then ALLOCATIONS_MIB W H LEVELS ASTC ...
    for (int i = 3; i + 4 < argc + 1 && !strcmp(argv[1], "dyn"); i += 5) {
        TexVkFormat f = {atoi(argv[i + 4])};
        heap_budget = strtoull(argv[2], 0, 10) << 20, heap_allocs = strtoull(argv[i], 0, 10) << 20;
        uint32_t w = (uint32_t)atoi(argv[i + 1]), h = (uint32_t)atoi(argv[i + 2]), levels = (uint32_t)atoi(argv[i + 3]);
        printf("%u\n", tex_quality_drop(&f, w, h, levels));
    }
    if (!strcmp(argv[1], "usage")) usage(), puts("ok");
    if (!strcmp(argv[1], "formats")) formats(), puts("ok");
    if (!strcmp(argv[1], "imgfmt")) imgfmt(), puts("ok");
    return 0;
}
"""

CUTS = {
    "tex_drop.inc": "static uint32_t tex_drop(",
    "vram_over.inc": "static int vram_over(",
    "tex_quality_drop.inc": "static uint32_t tex_quality_drop(",
    "usage_ok.inc": "static int usage_ok(",
    "numeric.inc": "int vk_format_numeric(",
    "twin.inc": "VkFormat vk_srgb_twin(",
    "view_format.inc": "VkFormat vk_texture_view_format(",
    "image_format.inc": "static int image_format(",
}


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("vk_tex_image")
    cuts = {name: srccut.function(SOURCE, head) for name, head in CUTS.items()}
    cuts["make_key.inc"] = srccut.between(TEXTURE, "#define KEY_FREE_FLAGS", "int same_but_swizzle(")
    return srccut.build(tmp, HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def run(exe: Path, args: list[str], **env: str) -> list[str]:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "TEST_"))}
    r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=30, env={**clean, **env})
    assert r.returncode == 0, r.stderr
    return r.stdout.split("\n")[:-1]


# (w, h, levels, type, samples): VK_IMAGE_TYPE_2D is 1, 3D 2
SHAPES = [
    (8192, 8192, 14, 1, 1),
    (8192, 8192, 3, 1, 1),
    (4096, 4096, 13, 1, 1),
    (8192, 8192, 14, 2, 1),
    (8192, 8192, 14, 1, 4),
    (16384, 8192, 15, 1, 1),
]


@pytest.mark.parametrize(("env", "expected"), [
    ({"TEST_VENDOR": "0x5143"}, ["3", "2", "0", "0", "0", "4"]),          # Adreno: 1024 by default, levels kept >= 1
    ({}, ["0"] * 6),                                                        # elsewhere whole
    ({"MKW_TEX_MAX": "2048"}, ["2", "2", "0", "0", "0", "3"]),
    ({"TEST_VENDOR": "0x5143", "MKW_TEX_MAX": "0"}, ["0"] * 6),
])  # fmt: skip
def test_tex_drop(exe: Path, env: dict[str, str], expected: list[str]) -> None:
    assert run(exe, ["drop", *(str(x) for s in SHAPES for x in s)], **env) == expected


# (w, h, levels, astc_bc7)
TEXTURES = [
    (2048, 2048, 12, 1),
    (4096, 4096, 13, 1),
    (2048, 2048, 12, 0),
    (512, 512, 10, 1),
    (1024, 32, 11, 1),
    (2048, 2048, 1, 1),
    (256, 256, 9, 1),
    (64, 64, 7, 1),
]


@pytest.mark.parametrize(("env", "expected"), [
    ({"MKW_TEX_DROP": "1"}, ["1", "0", "0", "0", "0", "0", "0", "0"]),
    ({"MKW_TEX_DROP": "5"}, ["2", "0", "0", "0", "0", "0", "0", "0"]),      # at most 2
    ({"MKW_TEX_DROP": "0", "MKW_TEX_QUALITY": "quarter"}, ["2", "0", "0", "2", "0", "0", "2", "1"]),
    ({"MKW_TEX_DROP": "1", "MKW_TEX_QUALITY": "half"}, ["1", "0", "0", "1", "0", "0", "1", "1"]),
    ({"MKW_TEX_DROP": "0"}, ["0"] * 8),
])  # fmt: skip
def test_tex_quality_drop(exe: Path, env: dict[str, str], expected: list[str]) -> None:
    assert run(exe, ["qdrop", *(str(x) for t in TEXTURES for x in t)], **env)[:-1] == expected


def test_tex_quality_drop_auto_asks_the_gpu(exe: Path) -> None:
    """auto takes vk_default_tex_drop's answer for the GPU's type and its largest device-local heap."""
    out = run(exe, ["qdrop", "2048", "2048", "12", "1"], TEST_DISCRETE="1", TEST_VRAM_MIB="4096")
    assert out == ["1", "auto 1 4096"]
    out = run(exe, ["qdrop", "2048", "2048", "12", "1"], MKW_TEX_DROP="auto", TEST_VRAM_MIB="512")
    assert out == ["1", "auto 0 512"]


# (allocations in MiB, w, h, levels, astc_bc7), in order: one level less past 85%, whole again below 80%
PRESSURE = [
    (500, 2048, 2048, 12, 1),
    (851, 2048, 2048, 12, 1),   # past 85%: one level less
    (950, 512, 512, 10, 1),     # under 1024 texels: whole
    (950, 4096, 4096, 13, 1),   # 4096 and up: whole (sparse copy sources)
    (950, 2048, 2048, 12, 0),   # not re-encoded ASTC: whole
    (820, 2048, 2048, 12, 1),   # between 80% and 85%: still one less
    (799, 2048, 2048, 12, 1),   # below 80%: whole again
    (849, 2048, 2048, 12, 1),   # and stays whole up to 85%
    (950, 1024, 32, 11, 1),     # past 85% again, but a level of 32 texels stays
    (950, 2048, 2048, 12, 1),
]


@pytest.mark.parametrize(("env", "budget", "expected"), [
    ({"MKW_TEX_DROP": "0", "MKW_TEX_QUALITY": "dynamic"}, 1000, ["0", "1", "0", "0", "0", "1", "0", "0", "0", "1"]),
    ({"MKW_TEX_DROP": "0"}, 1000, ["0"] * 10),                                  # Full: the budget is not followed
    ({"MKW_TEX_DROP": "0", "MKW_TEX_QUALITY": "dynamic"}, 0, ["0"] * 10),       # no budget reported: whole
    ({"MKW_TEX_DROP": "2", "MKW_TEX_QUALITY": "dynamic"}, 1000, ["2", "2", "0", "0", "0", "2", "2", "2", "0", "2"]),
])  # fmt: skip
def test_tex_quality_dynamic(exe: Path, env: dict[str, str], budget: int, expected: list[str]) -> None:
    """Dynamic follows the largest device-local heap's budget (#1308): one top level less from 1024-4095 texels past
    85% of it, whole again below 80%, never fewer than MKW_TEX_DROP already takes."""
    assert run(exe, ["dyn", str(budget), *(str(x) for p in PRESSURE for x in p)], **env) == expected


def test_usage_ok(exe: Path) -> None:
    assert run(exe, ["usage"]) == ["ok"]


def test_formats(exe: Path) -> None:
    assert run(exe, ["formats"]) == ["ok"]


def test_image_format(exe: Path) -> None:
    assert run(exe, ["imgfmt"]) == ["ok"]


NEVER_FITS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef uint64_t VkDeviceSize;
typedef struct { VkDeviceSize size; uint32_t flags; } VkMemoryHeap;
typedef struct { uint32_t memoryHeapCount; VkMemoryHeap memoryHeaps[16]; } VkPhysicalDeviceMemoryProperties;

#include "never_fits.inc"

int main(int argc, char **argv) {
    // argv: need in MiB, then each heap's size in MiB
    VkPhysicalDeviceMemoryProperties mp = {0};
    for (int i = 2; i < argc; i++) mp.memoryHeaps[mp.memoryHeapCount++].size = strtoull(argv[i], NULL, 0) << 20;
    printf("%d\n", image_never_fits(strtoull(argv[1], NULL, 0) << 20, &mp));
    return 0;
}
"""


@pytest.mark.parametrize(("need", "heaps", "expected"), [
    (21862, [7936, 7946, 256], "1"),   # #1244: the RX 580's 22.9 GB terrain array with sparse images off
    (5700, [7936, 7946, 256], "0"),    # fits once memory is freed: the release, eviction and relief path stays
    (21862, [8192, 32768], "0"),       # a host heap big enough for it
    (0, [7936], "0"),                  # size unknown (the probe image failed): may fit
])  # fmt: skip
def test_image_never_fits(tmp_path: Path, need: int, heaps: list[int], expected: str) -> None:
    """An image larger than every heap skips the out-of-memory relief, which trimmed every texture and waited for the
    GPU each frame for it (#1244, 3 fps in races on an RX 580)."""
    cut = {"never_fits.inc": srccut.function(SOURCE, "static int image_never_fits(")}
    exe = srccut.build(tmp_path, NEVER_FITS, cut, flags=("-std=gnu11", "-Wall", "-Werror"))
    assert srccut.run(exe, str(need), *(str(h) for h in heaps)).stdout.strip() == expected


LISTS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef uint32_t VkImageUsageFlags, VkImageCreateFlags;
enum { VK_IMAGE_USAGE_STORAGE_BIT = 8, VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 0x10,
       VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT = 8 };
static int list_storage(void) { return 1; }
static int format_list_on(void) { return 1; }
#include "lists.inc"
int main(int argc, char **argv) {
    (void)argc;
    VkImageUsageFlags usage = (VkImageUsageFlags)strtoul(argv[1], NULL, 0);
    struct { VkImageCreateFlags flags; } ci = {(VkImageCreateFlags)strtoul(argv[2], NULL, 0)};
    int block_views = atoi(argv[3]), astc_store = atoi(argv[4]);
    (void)astc_store;
#include "call.inc"
    printf("%d\n", list);
    return 0;
}
"""


@pytest.mark.parametrize(("usage", "flags", "block_views", "astc_store", "expected"), [
    (0x10, 8, 0, 0, "1"),   # a render target
    (0x18, 8, 0, 0, "1"),   # with storage too
    (0x18, 8, 0, 1, "0"),   # RGBA8 the ASTC decoder writes through an R32_UINT view: not in the list
    (0x18, 8, 1, 0, "0"),   # views of its blocks
    (0x10, 0, 0, 0, "0"),   # one format only
    (0x08, 8, 0, 0, "0"),   # not a render target
])  # fmt: skip
def test_only_images_viewed_in_their_own_formats_list_them(
    tmp_path: Path, usage: int, flags: int, block_views: int, astc_store: int, expected: str
) -> None:
    """A view in a format the image does not list is invalid (VUID-VkImageViewCreateInfo-pNext-01585): 40 of them in 70
    frames of a four-player race, on the small ASTC textures kept as RGBA8."""
    call = next(ln for ln in SOURCE.read_text().splitlines(keepends=True) if ln.startswith("    int list = "))
    cuts = {"lists.inc": srccut.function(SOURCE, "static int lists_formats("), "call.inc": call}
    exe = srccut.build(tmp_path, LISTS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))
    args = (hex(usage), hex(flags), str(block_views), str(astc_store))
    assert srccut.run(exe, *args).stdout.strip() == expected


LIST_DEFAULT = r"""
#include <stdio.h>
#include <stdlib.h>
enum { VK_DRIVER_ID_AMD_PROPRIETARY = 1, VK_DRIVER_ID_MESA_RADV = 3, VK_DRIVER_ID_NVIDIA_PROPRIETARY = 4,
       VK_DRIVER_ID_INTEL_OPEN_SOURCE_MESA = 6 };
enum { VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU = 1, VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU = 2 };
static struct { int driver_id; } vk_caps;
static struct { struct { int deviceType; unsigned vendorID; } props; } ctx;
#define vk_ctx() (&ctx)
#include "list_default.inc"
int main(int argc, char **argv) {
    (void)argc;
    vk_caps.driver_id = atoi(argv[1]), ctx.props.deviceType = atoi(argv[2]);
    printf("%d\n", format_list_default());
    return 0;
}
"""


@pytest.mark.parametrize(("driver", "device", "expected"), [
    (3, 2, "1"),   # RADV, discrete: DCC on RX 5000/6000
    (3, 1, "1"),   # RADV, integrated
    (1, 2, "0"),   # AMD's Windows driver, discrete: #1213
    (1, 1, "0"),   # and integrated
    (4, 2, "0"),   # NVIDIA
    (6, 1, "1"),   # Intel's ANV, integrated
])  # fmt: skip
def test_format_list_by_driver(tmp_path: Path, driver: int, device: int, expected: str) -> None:
    """v0.1.24 listed the formats on every AMD GPU for a reason read in RADV's source, and on AMD's Windows driver the
    waves stopped pushing the karts (#1213)."""
    cut = {"list_default.inc": srccut.function(SOURCE, "static int format_list_default(")}
    exe = srccut.build(tmp_path, LIST_DEFAULT, cut, flags=("-std=gnu11", "-Wall", "-Werror"))
    assert srccut.run(exe, str(driver), str(device)).stdout.strip() == expected


AHEAD = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int VkResult, VkFormat;
typedef void *VkImage, *VmaAllocation, *VmaAllocator, *VmaPool;
enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT = 1,
       VMA_ALLOCATION_CREATE_DEDICATED_MEMORY_BIT = 2, VK_IMAGE_CREATE_SPARSE_BINDING_BIT = 1 };
enum { TEX_PLACE_DEFAULT, TEX_PLACE_POOL, TEX_PLACE_RT, TEX_PLACE_YIELD };
enum { PF_OFF, PF_REGISTERED, PF_CREATE, PF_AHEAD };
#define TEX_POOL_BLOCK (64ull << 20)
typedef struct { VkFormat format; int flags; } VkImageCreateInfo;
enum { VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1 };
typedef struct { VmaPool pool; int flags, requiredFlags; float priority; } VmaAllocationCreateInfo;
typedef struct { VmaAllocator vma; int tex_prefetch; } VkCtx;
static VmaPool tex_pool;
static uint32_t tex_pool_type, rt_block;
static int tl_rt, tl_remake, tl_place, tl_yblock, tight;
static _Thread_local int tex_pf_thread, tex_pf_gaps;
static int tex_pf_tight(void) { return tight; }
static VkResult image_in_gaps(VkCtx *c, VmaPool p, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *a, VkImage *i, VmaAllocation *al) { (void)c, (void)p, (void)ci, (void)a, (void)i, (void)al; return -3; }
static int vmaFindMemoryTypeIndexForImageInfo(VmaAllocator v, const VkImageCreateInfo *c, const VmaAllocationCreateInfo *a, uint32_t *t) { (void)v, (void)c, (void)a; *t = 0; return VK_SUCCESS; }
static VmaPool rt_pool(VkCtx *c, uint32_t t) { (void)c, (void)t; return NULL; }
static uint64_t image_bytes(VkCtx *c, const VkImageCreateInfo *ci) { (void)c, (void)ci; return 0; }
static float rt_priority(void) { return 1; }
static int tex_yield_on(void) { return 0; }
static int tex_yield_room(uint64_t n) { (void)n; return 1; }
static int tex_yield_image(VkCtx *c, const VkImageCreateInfo *ci, VkImage *i, VmaAllocation *a) { (void)c, (void)ci, (void)i, (void)a; return 0; }
static int format_compressed(VkFormat f) { (void)f; return 1; }
static VkResult image_past_budget(VkCtx *c, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *a, VkImage *i, VmaAllocation *al) { (void)c, (void)ci, (void)a, (void)i, (void)al; return -2; }
static int room;   // in the blocks there are
static VkResult vmaCreateImage(VmaAllocator v, const VkImageCreateInfo *ci, const VmaAllocationCreateInfo *a, VkImage *i, VmaAllocation *al, void *inf) {
    (void)v, (void)ci, (void)i, (void)al, (void)inf;
    int held = a->flags & VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT;
    printf(held ? "held " : "new ");
    if (held && !a->pool && !(a->requiredFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) printf("in system memory ");   // VMA goes on there
    return held && !room ? VK_ERROR_OUT_OF_DEVICE_MEMORY : VK_SUCCESS;
}
#include "vma_image.inc"
int main(int argc, char **argv) {   // THREAD MODE TIGHT ROOM
    (void)argc;
    tex_pf_thread = atoi(argv[1]), tight = atoi(argv[3]), room = atoi(argv[4]);
    VkCtx c = {0, atoi(argv[2])};
    VmaAllocationCreateInfo a = {0};
    VkImageCreateInfo ci = {0};
    VkImage i;
    VmaAllocation al;
    printf("%d\n", vma_image(&c, &ci, &a, &i, &al));
    return 0;
}
"""


@pytest.mark.parametrize(
    ("thread", "mode", "tight", "room", "expected"),
    [
        (1, 3, 1, 1, "held 0"),
        (1, 3, 1, 0, "held -2"),  # left to the replay, which may ask for a block
        (1, 3, 0, 0, "new 0"),  # VRAM to spare
        (1, 1, 1, 0, "new 0"),  # MKW_TEX_PREFETCH=1 has its own threshold
        (0, 3, 1, 0, "new 0"),  # the replay thread
    ],
)
def test_made_ahead_takes_no_new_block_near_the_budget(
    tmp_path: Path, thread: int, mode: int, tight: int, room: int, expected: str
) -> None:
    cut = {"vma_image.inc": srccut.function(SOURCE, "VkResult vma_image(")}
    exe = srccut.build(tmp_path, AHEAD, cut)
    assert srccut.run(exe, *(str(a) for a in (thread, mode, tight, room))).stdout.strip() == expected
