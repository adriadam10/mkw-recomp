"""The depth twin's texels (runtime/gfx/vk/tex/vk_tex_twin.c tex_twin_copy), cut from the source with the upload
batch stood in:

- a colour texture sampled with a depth compare is bound through a D32_SFLOAT twin (a9835cab, #752: the minimap's
  R32_SFLOAT shadow slot, which only RADV compared); each upload copies the same regions into it, every texel clamped
  to [0, 1] and NaN to 0, since a D32_SFLOAT copy from a buffer is undefined outside it; the regions go in batches of
  64, each with the depth aspect.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_twin.py
"""

from __future__ import annotations

import math
from pathlib import Path
import struct

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_twin.c"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkBuffer, VkImage, VkCommandBuffer;
typedef uint64_t VkDeviceSize;
enum { VK_IMAGE_ASPECT_COLOR_BIT = 1, VK_IMAGE_ASPECT_DEPTH_BIT = 2, VK_IMAGE_LAYOUT_GENERAL = 1 };
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { VkDeviceSize bufferOffset; uint32_t bufferRowLength, bufferImageHeight; VkImageSubresourceLayers imageSubresource; } VkBufferImageCopy;
typedef struct { struct { uint64_t addr; } pub; struct { VkImage image; } dtwin; } Tex;
static float staging[4096];
static void *vk_staging(VkDeviceSize n, VkBuffer *b, void *x) { (void)n, (void)x, *b = 9; return staging; }
static void log_limited(volatile int32_t *n, const char *fmt, ...) { (void)n, (void)fmt; }
static int copies, regions, depth_regions;
static void vkCmdCopyBufferToImage(VkCommandBuffer cb, VkBuffer b, VkImage i, int layout, uint32_t n, const VkBufferImageCopy *r) {
    (void)cb, (void)b, (void)i, (void)layout;
    copies++, regions += (int)n;
    for (uint32_t k = 0; k < n; k++) depth_regions += r[k].imageSubresource.aspectMask == VK_IMAGE_ASPECT_DEPTH_BIT;
}

#include "twin.inc"

int main(int argc, char **argv) {   // NREGIONS VALUE...: the staging texels (float bits in hex)
    int nr = atoi(argv[1]), n = argc - 2;
    uint32_t src[64];
    for (int i = 0; i < n; i++) src[i] = (uint32_t)strtoul(argv[2 + i], NULL, 16);
    VkBufferImageCopy *rg = calloc((size_t)nr, sizeof *rg);
    for (int i = 0; i < nr; i++) rg[i].imageSubresource.aspectMask = VK_IMAGE_ASPECT_COLOR_BIT;
    Tex e = {{0x1000}, {7}};
    tex_twin_copy(&e, 1, (const uint8_t *)src, (VkDeviceSize)n * 4, rg, (uint32_t)nr);
    for (int i = 0; i < n; i++) printf("%g ", staging[i]);
    printf("| %d %d %d %d\n", copies, regions, depth_regions, rg[0].imageSubresource.aspectMask);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "void tex_twin_copy(")
    return srccut.build(tmp_path_factory.mktemp("twin"), HARNESS, {"twin.inc": cut})


def bits(v: float) -> str:
    return f"{struct.unpack('<I', struct.pack('<f', v))[0]:08x}"


@pytest.mark.parametrize("nregions", [1, 64, 130])
def test_the_twin_gets_the_texels_clamped(exe: Path, nregions: int) -> None:
    values = [0.25, -1.0, 2.0, math.nan, 1.0, 0.0, math.inf]
    texels, counts = srccut.output(exe, str(nregions), *map(bits, values)).split("|")
    assert texels.split() == ["0.25", "0", "1", "0", "1", "0", "1"]  # a9835cab, #752
    batches = (nregions + 63) // 64
    # copies of up to 64 regions, each region with the depth aspect, the caller's left as they were
    assert counts.split() == [str(batches), str(nregions), str(nregions), "1"]
