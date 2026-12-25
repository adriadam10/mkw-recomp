"""runtime/gfx/vk/diag/vk_kart_shadow.c, compiled whole with stubs: the log says whether the draw of the player's kart
shadow came out empty, whether a race load finds it empty, and whether it was drawn into another image (#1165).

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_kart_shadow.py
"""

from __future__ import annotations

import re
from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_kart_shadow.c"
HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
// what the file uses of Vulkan: the CI has no headers
typedef struct VkImage_T *VkImage;
typedef struct VkBuffer_T *VkBuffer;
typedef struct VkCommandBuffer_T *VkCommandBuffer;
typedef uint64_t VkDeviceSize;
typedef enum { VK_SUCCESS } VkResult;
typedef enum { VK_FORMAT_UNDEFINED, VK_FORMAT_R8_UNORM = 9 } VkFormat;
enum { VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, VK_STRUCTURE_TYPE_MEMORY_BARRIER_2, VK_STRUCTURE_TYPE_DEPENDENCY_INFO };
enum { VK_BUFFER_USAGE_TRANSFER_DST_BIT, VK_IMAGE_ASPECT_COLOR_BIT, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
       VK_PIPELINE_STAGE_2_COPY_BIT, VK_PIPELINE_STAGE_2_HOST_BIT, VK_ACCESS_2_MEMORY_WRITE_BIT,
       VK_ACCESS_2_TRANSFER_READ_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_ACCESS_2_HOST_READ_BIT };
#define VK_WHOLE_SIZE (~0ull)
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { VkDeviceSize bufferOffset; VkImageSubresourceLayers imageSubresource; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef struct { int sType; VkDeviceSize size; uint32_t usage; } VkBufferCreateInfo;
typedef struct { int sType; uint64_t srcStageMask, srcAccessMask, dstStageMask, dstAccessMask; } VkMemoryBarrier2;
typedef struct { int sType; uint32_t memoryBarrierCount; const VkMemoryBarrier2 *pMemoryBarriers; } VkDependencyInfo;
typedef struct { int unused; } view_t;
typedef struct { VkImage image; VkFormat format; uint32_t width, height, layers, levels; uint64_t addr; } VkTexImage;
typedef struct { VkImage image; VkFormat format; uint32_t level, base_layer, width, height; const VkTexImage *img; } VkExecTarget;
typedef struct { VkCommandBuffer cb; VkExecTarget color[8]; uint64_t tex[6][128], fence, recorded; } VkExec;
typedef void *VmaAllocator, *VmaAllocation;
typedef struct { int usage, flags; } VmaAllocationCreateInfo;
typedef struct { void *pMappedData; } VmaAllocationInfo;
enum { VMA_MEMORY_USAGE_AUTO, VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT, VMA_ALLOCATION_CREATE_MAPPED_BIT };
#define NVN_SHADER_STAGE_FRAGMENT 1
#define NVN_HANDLE_TEX(h) ((int)(h))
static struct { uint64_t frames; } gfx_counters;
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }
static VmaAllocator dvma(void) { return NULL; }
static void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f), vprintf(f, a), va_end(a);
    putchar('\n');
}
static VkResult vmaCreateBuffer(VmaAllocator v, const VkBufferCreateInfo *b, const VmaAllocationCreateInfo *c,
                                VkBuffer *buf, VmaAllocation *a, VmaAllocationInfo *i) {
    (void)v, (void)c;
    i->pMappedData = calloc(1, b->size);
    *buf = (VkBuffer)i->pMappedData, *a = NULL;
    return VK_SUCCESS;
}
static void vmaDestroyBuffer(VmaAllocator v, VkBuffer b, VmaAllocation a) { (void)v, (void)a, free((void *)b); }
static void vmaInvalidateAllocation(VmaAllocator v, VmaAllocation a, uint64_t o, uint64_t n) {
    (void)v, (void)a, (void)o, (void)n;
}
static int content;   // what every texel of the copied image holds
#define vkCmdPipelineBarrier2(cb, di) ((void)(di))
static void copy_out(VkBuffer b, uint32_t n, const VkBufferImageCopy *r) {
    for (uint32_t i = 0; i < n; i++)
        memset((uint8_t *)b + r[i].bufferOffset, content, r[i].imageExtent.width * r[i].imageExtent.height);
}
#define vkCmdCopyImageToBuffer(cb, img, lay, b, n, r) copy_out(b, n, r)
static void vk_completion_add(uint64_t f, void (*fn)(void *), void *arg) { (void)f, fn(arg); }
static VkTexImage src = {(VkImage)9, VK_FORMAT_R8_UNORM, 256, 256, 1, 1, 0};
static int vk_texture_by_id_shared(int id, view_t *v, int *hv, const VkTexImage **out) {
    (void)v, (void)hv;
    return id == 7 ? (*out = &src, 1) : 0;
}
#include "kart_shadow.inc"
static VkExec ex;
static void pass(VkTexImage *t, uint64_t frame, uint32_t layer, int value) {
    gfx_counters.frames = frame - 1, content = value;
    ex.color[0] = (VkExecTarget){t->image, t->format, 0, layer, t->width, t->height, t};
    vk_kart_shadow_pass(&ex);
}
int main(void) {
    VkTexImage a = {(VkImage)1, VK_FORMAT_R8_UNORM, 128, 128, 64, 4, 0x1000}, b = a, other = a;
    b.image = (VkImage)2, other.layers = 1;
    vk_kart_shadow_image(&a, 1), vk_kart_shadow_image(&other, 1);
    pass(&other, 100, 0, 5);
    pass(&a, 200, 0, 200);   // no source bound
    ex.tex[1][3] = 7;
    pass(&a, 201, 0, 0);
    pass(&a, 900, 1, 200), pass(&a, 901, 2, 200);   // one load
    pass(&a, 2000, 1, 0);
    pass(&b, 4000, 1, 0);
    for (int i = 0; i < 100; i++) pass(&a, 5000 + 100 * i, 1, 9);
    return 0;
}
"""


def test_the_log_tells_an_empty_draw_from_a_picture_lost_later(tmp_path: Path) -> None:
    body = re.sub(r'^#include "(host|nvn_api|vk|vk_dump_internal|vk_exec)\.h"$', "", SOURCE.read_text(encoding="utf-8"),
                  flags=re.M)  # fmt: skip
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"kart_shadow.inc": body})).stdout.splitlines()
    assert "its image made (addr 0x1000" in out[0]
    assert out[1].endswith("the player's layer drawn: mean per level 200.0 of 255, 0 of 16384 texels at zero")
    assert out[2].endswith("frame 200: no 256x256 R8 texture bound")
    assert "frame 201: the player's layer drawn" in out[3] and out[3].endswith("EMPTY")
    assert "frame 201: the picture it is drawn from" in out[4] and out[4].endswith("of 65536 texels at zero: EMPTY")
    assert "frame 900: the player's layer at a load: mean per level 200.0 200.0 200.0 200.0" in out[5]
    assert "frame 2000: the player's layer at a load" in out[6] and out[6].endswith("EMPTY")
    assert "frame 4000: the player's layer at a load (drawn into ANOTHER image)" in out[7]
    assert len(out) == 48
