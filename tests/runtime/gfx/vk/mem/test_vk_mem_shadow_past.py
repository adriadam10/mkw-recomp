"""A pool's shadow past the memory cap (runtime/gfx/vk/mem/vk_mem_shadow_past.c), with Vulkan stubbed and every object
counted: where VMA refused the shadow, import_pool (vk_mem_back.c) takes this one before it imports the pool, whose
kernel userptr can lose the GPU on Mesa; it stops at 256 MiB in all, gives its bytes back when the pool goes, and a
driver that refuses any step leaves no object and no bytes behind.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_shadow_past.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

MEM = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/mem"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef int VkResult;
typedef void *VkBuffer, *VkDeviceMemory;
typedef uint64_t VkDeviceSize;
typedef uint32_t VkMemoryPropertyFlags;
enum { VK_SUCCESS = 0, VK_ERROR_FEATURE_NOT_PRESENT = -8, VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, VK_SHARING_MODE_EXCLUSIVE,
       VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO };
#define VK_NULL_HANDLE NULL
#define VK_WHOLE_SIZE (~0ull)
#define VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT 2u
#define VK_MEMORY_PROPERTY_HOST_COHERENT_BIT 4u
#define VK_MEMORY_PROPERTY_HOST_CACHED_BIT 8u
typedef struct { int sType; const void *pNext; VkDeviceSize size; uint32_t usage; int sharingMode; } VkBufferCreateInfo;
typedef struct { VkDeviceSize size; uint32_t memoryTypeBits; } VkMemoryRequirements;
typedef struct { int sType; const void *pNext; VkBuffer buffer; } VkMemoryDedicatedAllocateInfo;
typedef struct { int sType; } VkMemoryAllocateFlagsInfo;
typedef struct { int sType; const void *pNext; VkDeviceSize allocationSize; uint32_t memoryTypeIndex; } VkMemoryAllocateInfo;
typedef struct { uint32_t propertyFlags; } MemType;
typedef struct { int device; struct { uint32_t memoryTypeCount; MemType memoryTypes[4]; } mem_props; } VkCtx;
typedef struct { uint64_t import_lo, import_hi; VkBuffer buf; VkDeviceMemory smem; uint8_t *smap; uint8_t snc; } PoolRec;

static int step, fail_at, bufs, mems, filled, imported, fits, needs_write = 1;
static uint32_t used_type;
static int fails(void) { return ++step == fail_at; }
static VkResult vkCreateBuffer(int d, const VkBufferCreateInfo *b, void *a, VkBuffer *o) {
    (void)d, (void)b, (void)a;
    if (fails()) return -1;
    bufs++, *o = (VkBuffer)1;
    return VK_SUCCESS;
}
static void vkGetBufferMemoryRequirements(int d, VkBuffer b, VkMemoryRequirements *r) {
    (void)d, (void)b;
    r->size = 4096, r->memoryTypeBits = 0xe;
}
static VkResult vkAllocateMemory(int d, const VkMemoryAllocateInfo *i, void *a, VkDeviceMemory *o) {
    (void)d, (void)a;
    if (fails()) return -1;
    used_type = i->memoryTypeIndex, mems++, *o = (VkDeviceMemory)1;
    return VK_SUCCESS;
}
static VkResult vkBindBufferMemory(int d, VkBuffer b, VkDeviceMemory m, VkDeviceSize o) {
    (void)d, (void)b, (void)m, (void)o;
    return fails() ? -1 : 0;
}
static VkResult vkMapMemory(int d, VkDeviceMemory m, VkDeviceSize o, VkDeviceSize s, int f, void **p) {
    static uint8_t map[16];
    (void)d, (void)m, (void)o, (void)s, (void)f, *p = map;
    return fails() ? -1 : 0;
}
static void vkDestroyBuffer(int d, VkBuffer b, void *a) { (void)d, (void)b, (void)a; bufs--; }
static void vkFreeMemory(int d, VkDeviceMemory m, void *a) { (void)d, (void)m, (void)a; mems--; }
static uint32_t pool_usage(const VkCtx *c) { (void)c; return 0; }
static const void *vk_bda_chain(const void *n, VkMemoryAllocateFlagsInfo *f) { (void)f; return n; }
static int32_t plat_inc32(int32_t *v) { return ++*v; }
static void rt_log(const char *f, ...) { (void)f; }
static void shadow_fill(PoolRec *r) { filled = r->buf && r->smap; }

#include "past.inc"

// import_pool's other ways, and what it asks first
static int shadow_on = 1, shadow_live;
static int zc_pool(VkCtx *c, PoolRec *r, uint64_t a, uint64_t s) { (void)c, (void)r, (void)a, (void)s; return 0; }
static int placed_pool(VkCtx *c, PoolRec *r, uint64_t a, uint64_t s) { return zc_pool(c, r, a, s); }
static int shadow_pool(VkCtx *c, PoolRec *r, uint64_t a, uint64_t s) { return zc_pool(c, r, a, s) || fits; }
static int import_host(VkCtx *c, PoolRec *r, uint64_t a, uint64_t s) { return zc_pool(c, r, a, s) || ++imported; }
static int import_needs_write(void) { return needs_write; }
static int shadow_fail;
static int refused(int *t) { return *t; }
#include "import.inc"

#define MIB (1ull << 20)
#define CHECK(c, m) do { if (!(c)) { printf("%s\n", m); return 1; } } while (0)

int main(void) {
    VkCtx c = {.mem_props = {4, {{1}, {2 | 4}, {2 | 4 | 8}, {2 | 8}}}};
    PoolRec a = {0}, b = {0}, d = {0};
    CHECK(import_pool(&c, &a, 0x10100, 200 * MIB) && !imported && a.smem && filled, "a small pool: a shadow, no import");
    CHECK(used_type == 2, "in the cached coherent type");
    CHECK(a.import_lo == 0x10000 && a.import_hi == 0x10000 + 200 * MIB + 0x1000, "over the pool's whole pages");
    CHECK(import_pool(&c, &b, 0, 2400 * MIB) && imported == 1 && !b.smem, "one of 2.4 GB is imported");
    CHECK(import_pool(&c, &b, 0, 60 * MIB) && imported == 2, "over 256 MiB in all: imported");
    CHECK(import_pool(&c, &b, 0, 50 * MIB) && imported == 2 && b.smem, "up to 256 MiB: a shadow");
    vkDestroyBuffer(0, a.buf, NULL), shadow_past_release(&c, &a);
    CHECK(!a.smem && import_pool(&c, &d, 0, 200 * MIB) && imported == 2, "a pool gone gives its bytes back");
    vkDestroyBuffer(0, d.buf, NULL), shadow_past_release(&c, &d);
    vkDestroyBuffer(0, b.buf, NULL), shadow_past_release(&c, &b);
    CHECK(!bufs && !mems && !past_bytes, "nothing left");

    for (fail_at = 1; fail_at <= 4; fail_at++) {
        PoolRec f = {0};
        step = 0;
        CHECK(import_pool(&c, &f, 0, MIB) && imported == 2 + fail_at, "a step the driver refuses: imported");
        CHECK(!bufs && !mems && !past_bytes && !f.smem && !f.smap, "and nothing left of the shadow");
    }
    fail_at = 0, imported = 0, needs_write = 0;
    CHECK(import_pool(&c, &d, 0, MIB) && imported == 1, "NVIDIA and Windows import as before");
    needs_write = 1, c.mem_props.memoryTypes[2].propertyFlags = 0, imported = 0;
    CHECK(import_pool(&c, &d, 0, MIB) && imported == 1 && !bufs, "no cached coherent type: imported");
    return 0;
}
"""


def test_a_pool_over_the_cap_gets_its_shadow_before_an_import(tmp_path: Path) -> None:
    text = (MEM / "vk_mem_shadow_past.c").read_text(encoding="utf-8")
    cuts = {
        "past.inc": text[text.index("#define PAST_CAP_MIB") :],
        "import.inc": srccut.function(MEM / "vk_mem_back.c", "int import_pool(").replace("c->has_placed", "0"),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stdout + r.stderr
