"""Pieces of the ASTC decoder's recording (runtime/gfx/vk/tex/vk_astc.c), cut from the source with Vulkan stubbed:

- the copy of a region re-encoded as BC7 covers whole 4x4 blocks, or reaches the level's edge, as Vulkan wants of a
  compressed copy (98e8b0a8, VUID-vkCmdCopyBufferToImage-dstImage-00207/00208: MKW writes 1017x107 texels of its ASTC
  terrain arrays into 1024-wide levels); a region without its level's size keeps its own extent.
- vk_astc_release drops the scratch allocator and its once, so a second device (the probes, a restart) gets one of its
  own, not the first device's (6801eb1b, from MKW-THWOMP c4abd89c).
- vk_astc_release destroys every pipeline and layout it made, once: the direct store's were left (the validation layer at
  vkDestroyDevice, VUID-vkDestroyDevice-device-05137).
- the table that gives a block's colour quantization from its value count and the bits left holds what the specification's
  search from the finest level down finds, where the shader (astc_decode.comp) reads it.
- on the texture queue (vk_upq.c) the chunks are smaller on a card with little memory, chosen once per device (its scratch
  is made for them); the graphics queue's never change. Each queue's first batch writes a copy of the tables of its own.
- a request for the BC blocks (vk_astc_bc_readback) stays with the thread that made it: the replay's own decode on the
  other queue took it.

Which images take the direct store is checked at start on the player's driver: test_vk_astc_check.py.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_astc.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_astc.c"

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-variable"

// Vulkan, VMA and the platform, as far as the cuts reach: an allocator remembers the device it was made for
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { uint64_t bufferOffset; uint32_t bufferRowLength, bufferImageHeight; VkOffset3D imageOffset; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef struct { uint64_t src; uint32_t w, h, slices, level, layer; VkOffset3D offset; uint32_t lw, lh; } VkAstcRegion;
typedef uintptr_t VkDevice, VkDescriptorSetLayout, VkPipelineLayout, VkPipeline, VkBuffer, VkQueryPool;
typedef struct VmaAlloc *VmaAllocation;
typedef uintptr_t VkPhysicalDevice, VkInstance, VkCommandBuffer;
typedef uint64_t VkDeviceSize;
typedef struct { VkDeviceSize srcOffset, dstOffset, size; } VkBufferCopy;
typedef void (*PFN_vkCmdPushDescriptorSetKHR)(void);
typedef struct Vma { VkDevice dev; } *VmaAllocator;
typedef struct { VkPhysicalDevice physicalDevice; VkDevice device; VkInstance instance; uint32_t vulkanApiVersion; } VmaAllocatorCreateInfo;
typedef struct { VkPhysicalDevice phys; VkDevice device; VkInstance instance; VmaAllocator vma; } VkCtx;
#define VK_API_VERSION_1_3 0
#define VK_SUCCESS 0
#define VK_NULL_HANDLE 0
static VkCtx ctx;
static int n_gone[64];   // how often each of the handles 100... was destroyed
static void gone(uintptr_t h) { if (h >= 100 && h < 164) n_gone[h - 100]++; }
static VkCtx *vk_ctx(void) { return &ctx; }
static int vmaCreateAllocator(const VmaAllocatorCreateInfo *ai, VmaAllocator *out) {
    *out = malloc(sizeof **out), (*out)->dev = ai->device;
    return VK_SUCCESS;
}
static void vmaDestroyAllocator(VmaAllocator v) { free(v); }
static void vmaDestroyBuffer(VmaAllocator v, VkBuffer b, VmaAllocation a) { (void)v, (void)b, (void)a; }
static void vkDestroyQueryPool(VkDevice d, VkQueryPool p, const void *a) { (void)d, (void)p, (void)a; }
static void vkDestroyPipeline(VkDevice d, VkPipeline p, const void *a) { (void)d, (void)a, gone(p); }
static void vkDestroyPipelineLayout(VkDevice d, VkPipelineLayout p, const void *a) { (void)d, (void)a, gone(p); }
static void vkDestroyDescriptorSetLayout(VkDevice d, VkDescriptorSetLayout p, const void *a) { (void)d, (void)a, gone(p); }
static void vk_astc_time_summary(void) {}
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
typedef struct { volatile int32_t state; } PlatOnce;
#define PLAT_ONCE_INIT {0}
static void plat_once(PlatOnce *o, void (*fn)(void *), void *arg) {
    if (!o->state) o->state = 1, fn(arg);
}

static int upq;                // on the texture queue
static uint64_t live_budget;   // 0: the driver does not say
static int vk_upq_here(void) { return upq; }
static int vk_vram_live(uint64_t *usage, uint64_t *budget) {
    *usage = 0, *budget = live_budget;
    return live_budget != 0;
}
static int refuse;   // no memory for the texture queue's staging
static uint8_t staging_mem[1 << 16];
static uint8_t *vk_staging(VkDeviceSize n, VkBuffer *buf, VmaAllocation *a) {
    (void)n, *buf = 7, printf(a ? "waits " : "in the graphics batch ");
    return staging_mem;
}
static uint8_t *vk_staging_try(VkDeviceSize n, VkBuffer *buf, VmaAllocation *a) {
    (void)n, (void)a, *buf = 8;
    return refuse ? NULL : staging_mem;
}
static void vk_defer_buffer(VkBuffer b, VmaAllocation a) { (void)a, printf("let go%d ", (int)b); }
#define VK_WHOLE_SIZE (~0ull)
static void vmaFlushAllocation(VmaAllocator v, VmaAllocation a, VkDeviceSize o, VkDeviceSize n) { (void)v, (void)a, (void)o, (void)n; }
static void vkCmdCopyBuffer(VkCommandBuffer cb, VkBuffer from, VkBuffer to, uint32_t n, const VkBufferCopy *c) {
    (void)cb, (void)from, (void)n, (void)c;
    printf("%d ", (int)to);
}

#include "state.inc"

static void tables(void) { printf("%d,", (int)tables_for(0)); }   // a recording: the copy it writes, the one it reads

static int seen = -1;   // the request another thread's decode finds
#ifdef _WIN32
static DWORD WINAPI decodes(void *arg) { return (void)arg, seen = (int)bc_back, 0; }
static void on_a_thread(void) {
    HANDLE t = CreateThread(NULL, 0, decodes, NULL, 0, NULL);
    WaitForSingleObject(t, INFINITE);
}
#else
static void *decodes(void *arg) { return seen = (int)bc_back, arg; }
static void on_a_thread(void) {
    pthread_t t;
    pthread_create(&t, NULL, decodes, NULL);
    pthread_join(t, NULL);
}
#endif

static void extent(const VkAstcRegion *r, VkBufferImageCopy *out) {
    VkBufferImageCopy copies[1] = {{.imageOffset = r->offset, .imageExtent = {r->w, r->h, r->slices}}};
    int i = 0, i0 = 0;
    uint32_t ex = (r->w + 3) / 4, ey = (r->h + 3) / 4;
#include "extent.inc"
    *out = copies[0];
}

int main(int argc, char **argv) {
    if (argv[1][0] == 'e') {   // e W H OX OY LW LH: the BC7 copy's extent
        VkAstcRegion r = {0, (uint32_t)atoi(argv[2]), (uint32_t)atoi(argv[3]), 1, 0, 0, {atoi(argv[4]), atoi(argv[5]), 0},
                          (uint32_t)atoi(argv[6]), (uint32_t)atoi(argv[7])};
        VkBufferImageCopy c;
        extent(&r, &c);
        printf("%ux%u\n", c.imageExtent.width, c.imageExtent.height);
    } else if (argv[1][0] == 'r') {   // every handle of the decoder set, then released: those not destroyed exactly once
        ctx.device = 1, G.dev = 1;
        uintptr_t *h = (uintptr_t *)&G.dsl;
        int n = (int)((offsetof(__typeof__(G), bc7) - offsetof(__typeof__(G), dsl)) / sizeof *h), bad = 0;
        for (int i = 0; i < n; i++) h[i] = 100 + (uintptr_t)i;
        vk_astc_release();
        for (int i = 0; i < n; i++) bad += n_gone[i] != 1;
        printf("%d of %d\n", bad, n);
    } else if (argv[1][0] == 'c') {   // c UPQ MIB...: the chunk in MiB at each budget; "r": another device
        upq = atoi(argv[2]);
        for (int i = 3; i < argc; i++) {
            if (argv[i][0] == 'r') { vk_astc_release(); continue; }
            live_budget = strtoull(argv[i], NULL, 10) << 20;
            printf("%d ", (int)(chunk_out() >> 20));
        }
    } else if (argv[1][0] == 't') {   // t UPQ...: recordings on these queues
        G.tab[0].buf = 1, G.tab[1].buf = 2;
        for (int i = 2; i < argc; i++) {   // "f": no memory for this one
            refuse = argv[i][0] == 'f';
            upq = refuse ? 1 : atoi(argv[i]), tables();
        }
    } else if (argv[1][0] == 'b') {   // one thread asks for the BC blocks, another decodes, the first takes its count
        vk_astc_bc_readback(9), bc_back_bytes = 5;
        on_a_thread();
        printf("%d ", seen);
        printf("%d\n", (int)vk_astc_bc_readback_take());
    } else if (argv[1][0] == 'q') {   // the colour quantization table: where it is, then its bytes
        static uint8_t t[TAB_SIZE];
        fill_tables(t);
        printf("%d %d\n", TAB_CQ, CQ_BITS);
        for (int i = TAB_CQ; i < TAB_SIZE; i++) printf("%d ", t[i]);
    } else {   // the scratch allocator's device, on a first device and on a second one after the release
        ctx.device = 1;
        VmaAllocator a = svma();
        printf("%d ", (int)a->dev);
        vk_astc_release();
        ctx.device = 2;
        a = svma();
        printf("%d\n", (int)a->dev);
    }
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = (
        srccut.between(SOURCE, "static const uint8_t wunq_data[] = {", "typedef struct {\n    uint32_t in_base")
        + srccut.function(SOURCE, "static int ise_bits(")
        + srccut.function(SOURCE, "static void fill_tables(")
        + srccut.between(SOURCE, "static PlatMutex g_lock", "static uint64_t n_dispatch")
        + srccut.between(SOURCE, "static PlatMutex t_lock", "static double t_ns_per_tick")
        + srccut.between(SOURCE, "static VmaAllocator svma_;", "// One scratch buffer")
        + srccut.between(SOURCE, "typedef struct { VkBuffer buf;", "// vk_texpre.c write-back")
        + srccut.between(SOURCE, "static _Thread_local VkBuffer bc_back;", "// Direct store: an image")
        + srccut.between(SOURCE, "void vk_astc_bc_readback(VkBuffer buf)", "// ")
        + srccut.function(SOURCE, "void vk_astc_release(void)")
        + srccut.function(SOURCE, "static VkBuffer tables_for(")
    )
    # the region's lines between the dispatch's buffer layout and the next region
    cut = srccut.between(
        SOURCE, "                // The extent in whole blocks too", "                ob2 += region_out"
    )
    return srccut.build(tmp_path_factory.mktemp("astc"), HARNESS, {"state.inc": state, "extent.inc": cut})


@pytest.mark.parametrize(
    ("region", "says"),
    [
        ((1017, 107, 0, 0, 1024, 1024), "1020x108"),  # 98e8b0a8: whole blocks inside the level
        ((3, 2, 1020, 1020, 1024, 1024), "4x4"),
        ((6, 5, 1016, 0, 1022, 1023), "6x8"),  # up to the edge of a level that is not whole blocks
        ((1017, 107, 0, 0, 0, 0), "1017x107"),  # no level size: the region's own
    ],
)
def test_the_bc7_copy_covers_whole_blocks(exe: Path, region: tuple[int, ...], says: str) -> None:
    r = srccut.run(exe, "e", *(str(v) for v in region))
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr


def test_a_second_device_gets_its_own_scratch_allocator(exe: Path) -> None:
    r = srccut.run(exe, "s")
    assert r.returncode == 0 and r.stdout.strip() == "1 2", r.stderr  # 6801eb1b


def test_the_release_destroys_every_object_once(exe: Path) -> None:
    r = srccut.run(exe, "r")
    assert r.returncode == 0 and r.stdout.split()[0] == "0", r.stdout + r.stderr


def ise_bits(values: int, level: int) -> int:
    """The bits an ASTC integer sequence takes (the specification's table 11): a level's plain bits, trits or quints."""
    n = (2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96, 128, 160, 192, 256)[level]
    trit, quint = n % 3 == 0, n % 5 == 0
    bits = (n // (3 if trit else 5 if quint else 1)).bit_length() - 1
    return values * bits + (-(-8 * values // 5) if trit else -(-7 * values // 3) if quint else 0)


def test_the_colour_quantization_table_is_the_search_it_replaces(exe: Path) -> None:
    out = srccut.run(exe, "q").stdout.splitlines()
    at, per = map(int, out[0].split())
    shader = (ROOT / "runtime/shaders/texture/astc_decode.comp").read_text(encoding="utf-8")
    m = re.search(r"TAB_CQ = (\d+)u, CQ_BITS = (\d+)u", shader)
    assert m and (int(m[1]), int(m[2])) == (at, per)
    want = [
        next((q for q in range(20, -1, -1) if ise_bits(n, q) <= bits), 255)
        for n in range(2, 19, 2)
        for bits in range(per)
    ]
    assert list(map(int, out[1].split())) == want


@pytest.mark.parametrize(
    ("queue", "budgets", "says"),
    [
        (0, ["3328", "11264"], "32 32"),  # the graphics queue: the same on every card
        (1, ["3328"], "8"),  # the simulated 4 GB card's budget
        (1, ["6143"], "8"),
        (1, ["6144"], "32"),
        (1, ["11264", "3328"], "32 32"),  # the scratch is made: a budget that falls later changes nothing
        (1, ["0"], "32"),  # the driver does not say
        (1, ["11264", "r", "3328"], "32 8"),  # another device chooses again
    ],
)
def test_the_texture_queue_takes_smaller_chunks_on_a_small_card(
    exe: Path, queue: int, budgets: list[str], says: str
) -> None:
    r = srccut.run(exe, "c", str(queue), *budgets)
    assert r.returncode == 0 and r.stdout.split() == says.split(), r.stderr


def test_each_queue_writes_its_own_tables_once(exe: Path) -> None:
    r = srccut.run(exe, "t", "1", "1", "0", "0", "1")
    assert r.returncode == 0 and r.stdout == "2 let go8 2,2,waits 1 let go7 1,1,2,", r.stderr


def test_the_tables_are_written_again_when_there_was_no_memory(exe: Path) -> None:
    r = srccut.run(exe, "t", "f", "1", "1")
    assert r.returncode == 0 and r.stdout == "0,2 let go8 2,2,", r.stderr


def test_a_blocks_request_stays_with_its_thread(exe: Path) -> None:
    r = srccut.run(exe, "b")
    assert r.returncode == 0 and r.stdout.split() == ["0", "5"], r.stderr
