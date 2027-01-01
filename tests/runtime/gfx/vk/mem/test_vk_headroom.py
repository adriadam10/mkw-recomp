"""The VRAM headroom's sizing and top-up of runtime/gfx/vk/mem/vk_headroom.c (block_size, on_allocate, room, top_up),
cut from the real source over a scripted device (heaps, types, budgets) and VMA:

- a block is 64 MiB, or a heap eighth on a heap of 1 GiB or less, and the anchor half a block, for every memory type:
  the whole game stood still when a 256 MiB block of system memory was asked for. VMA is given the same size.
- the block size is VMA's, from the heap sizes MKW_GPU_MEM_LIMIT caps (vmaGetMemoryProperties), not the device's: past
  half of VMA's block every request got dedicated memory, 16 MiB made and freed twice a second.
- a memory type is looked after from the first device memory of half a block or more another thread makes of it: the
  small blocks a few fixed buffers live in bring no spare (two of 64 MiB of VRAM the CPU sees, made in a race, had a
  frame of 46 and 49 ms beside them).
- a top-up that lands in an existing block frees it at once; one that brings a new block keeps it as the type's
  anchor, freeing the previous one; dedicated memory is no headroom: freed, and the type is not checked again.
- a new block needs two blocks under 85 % of the budget; the anchor held stays until the use itself passes it (the
  spare block pushed its own heap past the limit, went, and was made again), or until no block has room beside it.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_headroom.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_headroom.c"
DEVICE = ROOT / "runtime/gfx/vk/device"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint64_t VkDeviceSize;
typedef struct Alloc *VmaAllocation;
typedef void *VmaAllocator;
#define VK_MAX_MEMORY_HEAPS 16
enum { VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 2,
       VK_SUCCESS = 0, VMA_MEMORY_USAGE_UNKNOWN = 0, VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT = 2 };
typedef struct { VkDeviceSize size; uint32_t flags; } Heap;
typedef struct { uint32_t propertyFlags, heapIndex; } Type;
typedef struct { Type memoryTypes[8]; Heap memoryHeaps[4]; uint32_t memoryHeapCount; } VkPhysicalDeviceMemoryProperties;
typedef struct {
    VkPhysicalDeviceMemoryProperties mem_props;
    VmaAllocator vma;
} VkCtx;
typedef struct { VkDeviceSize usage, budget; } VmaBudget;
typedef struct { VkDeviceSize size, alignment; uint32_t memoryTypeBits; } VkMemoryRequirements;
typedef struct { int usage, flags; } VmaAllocationCreateInfo;
typedef struct { VkDeviceSize blockSize; int dedicatedMemory; } VmaAllocationInfo2;
typedef int PlatMutex, PlatEvent, VkDeviceMemory;
#define VKAPI_PTR
typedef struct {
    void (*pfnAllocate)(VmaAllocator, uint32_t, VkDeviceMemory, VkDeviceSize, void *);
} VmaDeviceMemoryCallbacks;
static uint32_t me = 1;   // the thread that asks
static int woken;
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static int cfg_bool(const char *k) { (void)k; return 1; }
static uint32_t plat_thread_id(void) { return me; }
static void plat_inc64(volatile int64_t *p) { ++*p; }
static void plat_or64(volatile int64_t *p, int64_t v) { *p |= v; }
static void plat_event_set(PlatEvent *e) { (void)e; woken++; }
static struct {
    int on, stop; volatile int32_t drop; PlatMutex lock; int started; PlatEvent ev; volatile uint32_t tid;
    volatile int64_t types, made, other; VmaAllocation anchor[64];
} H;
static VmaBudget budget[VK_MAX_MEMORY_HEAPS];
static VkPhysicalDeviceMemoryProperties vma_props;   // VMA's view: the heaps capped
static int dedicated;            // VMA gives new memory as dedicated
static int has_room_in_block;   // the next allocation lands in an existing block
static int freed, allocs;
struct Alloc { int id; VkDeviceSize size; };
static void vmaGetMemoryProperties(VmaAllocator a, const VkPhysicalDeviceMemoryProperties **p) { (void)a; *p = &vma_props; }
static void vmaGetHeapBudgets(VmaAllocator a, VmaBudget *b) { (void)a; memcpy(b, budget, sizeof budget); }
static int vmaAllocateMemory(VmaAllocator v, const VkMemoryRequirements *r, const VmaAllocationCreateInfo *ai,
                             VmaAllocation *out, void *info) {
    (void)v, (void)info;
    if (!has_room_in_block && ai->flags & VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT) return -2;
    *out = malloc(sizeof **out);
    (*out)->id = ++allocs, (*out)->size = r->size;
    if (!has_room_in_block) H.made++;   // on_allocate on this thread: a new block
    return VK_SUCCESS;
}
static void vmaFreeMemory(VmaAllocator v, VmaAllocation a) { (void)v; printf("free %d\n", a->id); freed++; free(a); }
static void vmaGetAllocationInfo2(VmaAllocator v, VmaAllocation a, VmaAllocationInfo2 *i) {
    (void)v, (void)a; i->blockSize = 64ull << 20, i->dedicatedMemory = dedicated;
}
static int plat_inc32(volatile int32_t *p) { return ++*p; }
static void rt_log(const char *f, ...) { (void)f; }

#include "headroom.inc"

#define MIB (1ull << 20)
int main(void) {
    VkCtx c = {0};
    c.mem_props.memoryHeapCount = 3;
    c.mem_props.memoryHeaps[0] = (Heap){8192 * MIB, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT};   // VRAM
    c.mem_props.memoryHeaps[1] = (Heap){256 * MIB, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT};    // the BAR
    c.mem_props.memoryHeaps[2] = (Heap){16384 * MIB, 0};                                // system memory
    c.mem_props.memoryTypes[0] = (Type){VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, 0};
    c.mem_props.memoryTypes[1] = (Type){VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, 1};
    c.mem_props.memoryTypes[2] = (Type){VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, 2};
    c.mem_props.memoryTypes[3] = (Type){0, 2};   // NVIDIA type 0: textures VRAM had no room for
    vma_props = c.mem_props;
    budget[0] = (VmaBudget){1000 * MIB, 8000 * MIB};
    budget[1] = (VmaBudget){0, 256 * MIB};
    budget[2] = (VmaBudget){2000 * MIB, 16000 * MIB};
    printf("block");
    for (uint32_t t = 0; t < 3; t++) printf(" %llu", block_size(c.vma, t) / MIB);
    puts("");
    for (uint32_t t = 0; t < 4; t++) top_up(&c, t);
    printf("anchors %llu %llu %llu %llu\n", H.anchor[0]->size / MIB, H.anchor[1]->size / MIB, H.anchor[2]->size / MIB,
           H.anchor[3]->size / MIB);
    for (uint32_t t = 0; t < 4; t++) free(H.anchor[t]), H.anchor[t] = NULL;
    allocs = 0;

    has_room_in_block = 1;
    top_up(&c, 0);
    printf("room anchor %d\n", H.anchor[0] ? H.anchor[0]->id : 0);
    has_room_in_block = 0;
    top_up(&c, 0);
    printf("new anchor %d size %llu\n", H.anchor[0]->id, H.anchor[0]->size / MIB);
    top_up(&c, 0);
    printf("next anchor %d\n", H.anchor[0]->id);
    budget[0].usage = 6700 * MIB;   // no room for two blocks more: the spare block is already counted in this use
    has_room_in_block = 1;
    top_up(&c, 0);
    printf("held anchor %d\n", H.anchor[0] ? H.anchor[0]->id : 0);
    has_room_in_block = 0;          // the rest of its block was taken and no block may come: its room goes to them
    top_up(&c, 0);
    printf("used anchor %d allocs %d\n", H.anchor[0] ? H.anchor[0]->id : 0, allocs);
    top_up(&c, 0);
    printf("tight allocs %d\n", allocs);
    budget[0].usage = 1000 * MIB;
    top_up(&c, 0);
    budget[0].usage = 6900 * MIB;   // past 85 % itself
    top_up(&c, 0);
    printf("full anchor %d allocs %d\n", H.anchor[0] ? H.anchor[0]->id : 0, allocs);
    vma_props.memoryHeaps[1].size = 233 * MIB;   // the BAR heap of an AMD integrated GPU under MKW_GPU_MEM_LIMIT
    printf("capped %d\n", block_size(c.vma, 1) >= 233 * MIB / 8 && block_size(c.vma, 1) < 233 * MIB / 8 + 32);
    dedicated = 1;
    budget[1].usage = 0;
    int again = top_up(&c, 1);
    printf("dedicated again %d anchor %d\n", again, H.anchor[1] ? H.anchor[1]->id : 0);

    vma_props.memoryHeaps[1].size = 256 * MIB;
    H.made = 0, H.tid = 7;
    void (*made)(VmaAllocator, uint32_t, VkDeviceMemory, VkDeviceSize, void *) = vk_headroom_callbacks()->pfnAllocate;
    made(c.vma, 0, 0, 16 * MIB, NULL), made(c.vma, 1, 0, 8 * MIB, NULL), made(c.vma, 2, 0, 4 * MIB, NULL);
    printf("small watched %#llx other %lld woken %d\n", (long long)H.types, (long long)H.other, woken);
    made(c.vma, 0, 0, 32 * MIB, NULL), made(c.vma, 1, 0, 16 * MIB, NULL);
    printf("half watched %#llx other %lld woken %d\n", (long long)H.types, (long long)H.other, woken);
    me = 7, made(c.vma, 3, 0, 64 * MIB, NULL);
    printf("own watched %#llx made %lld woken %d\n", (long long)H.types, (long long)H.made, woken);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    cut = srccut.between(DEVICE / "vk.h", "#define VK_MEM_BLOCK", "\n") + "\n"
    cut += srccut.between(SOURCE, "#define HR_SMALL_HEAP", "static struct {")
    cut += srccut.between(SOURCE, "static VkDeviceSize block_size(", "static void headroom_main(")
    exe = srccut.build(tmp_path_factory.mktemp("hr"), HARNESS, {"headroom.inc": cut})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


def test_block_and_anchor_sizes(out: list[str]) -> None:
    assert out[0] == "block 64 32 64"  # 256: a race frame over 40 ms after 20 of 23 new ones of system memory
    assert out[1] == "anchors 32 16 32 32"  # VRAM, its BAR, RAM the CPU sees, RAM for what VRAM had no room for
    # past half of VMA's own block a request gets dedicated memory: the two sizes are one
    assert ".preferredLargeHeapBlockSize = VK_MEM_BLOCK," in (DEVICE / "vk_device.c").read_text(encoding="utf-8")


def test_top_up_keeps_one_anchor_per_type(out: list[str]) -> None:
    assert out[2:4] == ["free 1", "room anchor 0"]
    assert out[4] == "new anchor 2 size 32"
    assert out[5:7] == ["free 2", "next anchor 3"]


def test_the_spare_block_does_not_evict_itself(out: list[str]) -> None:
    assert out[7:9] == ["free 4", "held anchor 3"]  # the check's own request, not the anchor
    assert out[9:11] == ["free 3", "used anchor 0 allocs 4"]
    assert out[11] == "tight allocs 4"
    assert out[12:14] == ["free 5", "full anchor 0 allocs 5"]


def test_capped_heap_and_dedicated_memory(out: list[str]) -> None:
    assert out[14:17] == ["capped 1", "free 6", "dedicated again 0 anchor 0"]


def test_a_type_is_looked_after_from_half_a_block(out: list[str]) -> None:
    assert out[17] == "small watched 0 other 0 woken 0"
    assert out[18] == "half watched 0x3 other 2 woken 2"  # 32 MiB of VRAM, 16 of a heap whose blocks are 32
    assert out[19:] == ["own watched 0x3 made 1 woken 2"]  # the spare block itself
