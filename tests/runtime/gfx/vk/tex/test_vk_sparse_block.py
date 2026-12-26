"""A new block of tile slots and its zero fill (runtime/gfx/vk/tex/vk_sparse.c new_block, slot_get, fills_drain,
vk_sparse_remap) and the capture's copy of the slots (vk_sparse_dump), cut from the real source with the locks and the
upload batch scripted:

- the fill is recorded with sp_lock let go: vk_upload_begin takes cmd_lock, and sp_lock -> cmd_lock closed a cycle with
  cmd_lock -> queue lock (vk_upload_flush) and queue lock -> sp_lock (vk_sparse_order). #968 (af9fecf0) took the reused
  slots' fills out of it and left the new block's, about 106 a session.
- a second thread that takes a slot of the new block before its fill is recorded, at either moment sp_lock is free, still
  has its texels recorded after the fill: the fill covers the whole block, its slots included.
- a capture copies the written slots out with sp_lock let go: fills_drain takes sp_lock under cmd_lock.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_sparse_block.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_sparse.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uint64_t VkBuffer, VkDeviceSize, VkDeviceMemory, VkImage;
typedef void *VmaAllocation, *VkCommandBuffer;
typedef uint32_t VkImageAspectFlags;
typedef int VkFormat, VkResult;
typedef struct { int device, vma; } VkCtx;
typedef struct { int none; } VkSparseImageMemoryRequirements, VkDependencyInfo;
typedef struct { int sType; VkDeviceSize size; int usage, sharingMode; } VkBufferCreateInfo;
typedef struct { VkDeviceSize size, alignment; uint32_t memoryTypeBits; } VkMemoryRequirements;
typedef struct { VkDeviceMemory deviceMemory; VkDeviceSize offset; } VmaAllocationInfo;
typedef struct { VkDeviceSize srcOffset, dstOffset, size; } VkBufferCopy;
enum { VK_SUCCESS, VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, VK_BUFFER_USAGE_TRANSFER_DST_BIT, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
       VK_SHARING_MODE_EXCLUSIVE };
#define VK_NULL_HANDLE 0
#define VK_WHOLE_SIZE (~0ull)
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
#include "types.c"

typedef struct { uint32_t klen, cap; int n; void **vals; } nvn_hmap;   // the few slots a script makes
static SlotKey hk[16];
static void *hv[16];
static nvn_hmap slots = {sizeof(SlotKey), 16, 0, hv}, cap_pending;
static int hn;
static void *nvn_hm_get(nvn_hmap *m, const void *k) {
    for (int i = 0; m == &slots && i < hn; i++) if (!memcmp(&hk[i], k, sizeof hk[i])) return hv[i];
    return NULL;
}
static void nvn_hm_put(nvn_hmap *m, const void *k, void *v) { (void)m; memcpy(&hk[hn], k, sizeof hk[hn]), hv[hn++] = v; }
static void nvn_hm_del(nvn_hmap *m, const void *k) { (void)m, (void)k; exit(4); }

static SlotBlock *blocks;
static SparseImg *images;
static int64_t n_slots, n_failed, n_blocks, n_over, n_written, n_free_vma, n_free_pool;
static int merge_on(void) { return 0; }
static uint64_t budget(void) { return 1ull << 30; }
static const char *cfg_get(const char *n) { (void)n; return NULL; }
static int rt_knob(const char *n, const char *d) { (void)n; return atoi(d); }
#define RT_KNOB_ON(v) (v)
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static size_t listed;   // bytes of the newest list
static void grow(void **a, int *c, size_t e) { *c = *c ? *c * 2 : 8, *a = realloc(*a, listed = (size_t)*c * e); }
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static VkResult vkCreateBuffer(int d, const VkBufferCreateInfo *i, void *a, VkBuffer *b) { (void)d, (void)i, (void)a; return *b = 1, VK_SUCCESS; }
static void vkDestroyBuffer(int d, VkBuffer b, void *a) { (void)d, (void)b, (void)a; }
static void vkGetBufferMemoryRequirements(int d, VkBuffer b, VkMemoryRequirements *r) { (void)d, (void)b; *r = (VkMemoryRequirements){0, 65536, 1}; }
static VkResult vmaBindBufferMemory(int v, VmaAllocation a, VkBuffer b) { (void)v, (void)a, (void)b; return VK_SUCCESS; }
static void vmaFreeMemory(int v, VmaAllocation a) { (void)v, (void)a; }
static void vk_mem_prio_hold(VkDeviceMemory m, int on) { (void)m, (void)on; }
static VkResult alloc_in_free_space(VkCtx *c, const VkMemoryRequirements *r, VmaAllocation *a, VmaAllocationInfo *i, VkDeviceMemory *h) {
    (void)c, (void)r, (void)h;
    return *a = &ctx, *i = (VmaAllocationInfo){1, 0}, VK_SUCCESS;
}
static VkResult alloc_local_or_any(VkCtx *c, const VkMemoryRequirements *r, VmaAllocation *a, VmaAllocationInfo *i) { return alloc_in_free_space(c, r, a, i, NULL); }

// The block's memory as the upload batch leaves it, in the order things were recorded: -1 as the driver gave it
static int texels[BLOCK_SLOTS], under_sp, block_fills;
static int batch_depth, second_waits;   // cmd_lock's depth; the second thread's write waits for it
static int second_at, unlocks;          // the second thread comes at this unlock of sp_lock (0: never)
static uint32_t second_slot;
static void second_thread(void);
static void plat_mutex_lock(PlatMutex *m) { if ((*m)++) printf("sp_lock taken twice\n"), exit(5); }
static void plat_mutex_unlock(PlatMutex *m) {
    --*m;
    if (++unlocks == second_at) second_thread();
}
static VkCommandBuffer vk_upload_begin(void) { under_sp += sp_lock, batch_depth++; return &ctx; }
static void vk_upload_end(void) {
    if (!--batch_depth && second_waits) texels[second_slot] = 7, second_waits = 0;
}
static const VkDependencyInfo fill_dep;
static void vkCmdPipelineBarrier2(VkCommandBuffer c, const VkDependencyInfo *d) { (void)c, (void)d; }
static void vkCmdCopyBuffer(VkCommandBuffer c, VkBuffer a, VkBuffer b, int n, const VkBufferCopy *r) { (void)c, (void)a, (void)b, (void)n, (void)r; }
static void *vk_staging(VkDeviceSize n, VkBuffer *b, VmaAllocation *a) { (void)n, (void)b, (void)a; return NULL; }
static uint64_t vk_sync_issued(void) { return 0; }
static int vk_sync_fence_wait(uint64_t v, uint64_t t) { (void)v, (void)t; return 1; }
static uint64_t vk_upload_flush(int wait) { under_sp += sp_lock; return (uint64_t)wait; }
static int vmaInvalidateAllocation(int v, VmaAllocation a, VkDeviceSize o, VkDeviceSize n) { (void)v, (void)a, (void)o, (void)n; return 0; }
static void vmaDestroyBuffer(int v, VkBuffer b, VmaAllocation a) { (void)v, (void)b, (void)a; }
static void vkCmdFillBuffer(VkCommandBuffer c, VkBuffer b, VkDeviceSize off, VkDeviceSize size, uint32_t v) {
    (void)c, (void)b;
    uint64_t whole = (uint64_t)BLOCK_SLOTS << 16;
    if (size == VK_WHOLE_SIZE) size = whole - off;
    block_fills += !off && size == whole;
    for (uint64_t i = off >> 16; i < (off + size) >> 16; i++) texels[i] = (int)v;
}

#include "slots.c"
static Slot *last;
static void bind_range(VkCtx *c, SparseImg *s, uint64_t lo, uint64_t hi) {
    for (uint64_t a = lo; a < hi; a += 65536) last = slot_get(c, s, a, 0, NULL, 0), last->refs++;
}
#include "remap.c"
#define malloc(n) (malloc)(listed = (n))
#include "dump.c"
#undef malloc
static void emit(const void *key, uint32_t klen, const void *p, uint64_t n, void *ctx) {
    (void)klen, (void)p, (void)ctx;
    if (n != 65536) exit(6);
    printf("%d ", (int)(((const SlotKey *)key)->pa >> 16));
}

static void second_thread(void) {   // the game maps a page of its own and writes texels there
    second_at = 0;
    vk_sparse_remap(5 << 16, 65536);
    second_slot = last->idx;
    if (batch_depth) second_waits = 1;   // the first thread holds cmd_lock
    else texels[second_slot] = 7;
}

int main(int argc, char **argv) {
    static SparseImg s = {.size = 16 << 16, .fmt = 70, .type_bits = 1, .slot_size = 65536};
    images = &s;
    for (int i = 0; i < BLOCK_SLOTS; i++) texels[i] = -1;
    second_at = atoi(argv[1]);
    if (argc > 2) {   // a capture: pages 1-12 mapped, all but the second written, then all but one let go and kept (park)
        vk_sparse_remap(1 << 16, 12 << 16);
        under_sp = 0;
        for (int i = 0; i < hn; i++) ((Slot *)hv[i])->written = hk[i].pa != 2 << 16;
        n_slots = 1;
        uint64_t n = vk_sparse_dump(emit, NULL);
        printf("of %d KiB, under sp_lock %d, list %s\n", (int)(n >> 10), under_sp, listed >= 11 * 40 ? "fits" : "too small");
        return 0;
    }
    vk_sparse_remap(1 << 16, 65536);
    uint32_t mine = 0;
    int zero = 0;
    for (int i = 0; i < hn; i++) if (hk[i].pa == 1 << 16) mine = ((Slot *)hv[i])->idx;
    for (int i = 0; i < BLOCK_SLOTS; i++) zero += !texels[i];
    printf("under sp_lock %d, block fills %d, zero %d, first %d", under_sp, block_fills, zero, texels[mine]);
    if (hn > 1) printf(", second %d", texels[second_slot]);
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "types.c": srccut.between(SOURCE, "#define BLOCK_SLOTS", "static SparseImg *images;"),
        "slots.c": srccut.between(SOURCE, "static void fill_queue(", "static void slot_unref("),
        "remap.c": srccut.function(SOURCE, "void vk_sparse_remap("),
        "dump.c": srccut.function(SOURCE, "uint64_t vk_sparse_dump("),
    }
    return srccut.build(tmp_path_factory.mktemp("sparse_block"), HARNESS, cuts)


def play(exe: Path, *args: object) -> str:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_a_new_block_is_zeroed_with_sp_lock_let_go(exe: Path) -> None:
    assert play(exe, 0) == "under sp_lock 0, block fills 1, zero 256, first 0"


@pytest.mark.parametrize("second_at", [1, 2])  # before the first thread takes the queued fills, and just after
def test_another_threads_texels_in_the_new_block_are_kept(exe: Path, second_at: int) -> None:
    assert play(exe, second_at) == "under sp_lock 0, block fills 1, zero 255, first 0, second 7"


def test_a_capture_copies_the_slots_with_sp_lock_let_go(exe: Path) -> None:
    assert play(exe, 0, "capture") == "1 3 4 5 6 7 8 9 10 11 12 of 704 KiB, under sp_lock 0, list fits"
