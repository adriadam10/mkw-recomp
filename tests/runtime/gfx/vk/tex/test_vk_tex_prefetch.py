"""The prefetch thread of runtime/gfx/vk/tex/vk_tex_prefetch.c (pf_main, MKW_TEX_PREFETCH), cut from the real source and
run over a fake clock, a scripted race and a queue of registrations:

- while a race runs the thread makes nothing and counts the pause, 250 ms at a time; the queue waits and is made once
  the race ends (d8151502, #1023: the grind cost the 4-player game thread ~5 ms a frame).
- out of a race, each texture waits PF_DELAY_NS (300 ms) after its registration, in registration order, and one
  already due is made at once.
- near the VRAM budget (vram_room) a texture is made ahead only while the blocks hold PF_SPARE free beside it, and then
  its image (image_in_gaps, vk_tex_image.c) takes a gap in a VRAM block or none: no new block, no system memory.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_prefetch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_prefetch.c"
IMAGE = ROOT / "runtime/gfx/vk/tex/vk_tex_image.c"

HARNESS = r"""
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatOnce, PlatMutex, PlatCond;
#define PLAT_ONCE_INIT 0
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
#define PF_QUEUE 8
#define PF_SEEN 16
#define PF_DELAY_NS 300000000ull
typedef struct { int id; } tex_t;
static _Thread_local int tex_pf_thread;

static uint64_t clock_ns, race_until_ns;
static jmp_buf idle;
static void plat_thread_background(void) {}
static void tex_par_solo_here(void) {}
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static uint64_t plat_now_ns(void) { return clock_ns; }
static void plat_sleep_ns(uint64_t ns) { clock_ns += ns; }
static int race_scene_on(void) { return clock_ns < race_until_ns; }

#include "pf.inc"

static void pf_log(void) {}
static void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, int ms) { (void)c, (void)m, (void)ms; longjmp(idle, 1); }
static void prefetch_one(const tex_t *t) { printf("made %d %llu\n", t->id, (unsigned long long)(clock_ns / 1000000)); }

#include "main.inc"

int main(int argc, char **argv) {
    race_until_ns = (uint64_t)atoll(argv[1]) * 1000000ull;
    static struct { tex_t t; uint64_t at; } q[PF_QUEUE];
    PF.q = (void *)q;
    for (int i = 2; i < argc; i++)   // registration times in ms
        q[PF.n].t.id = i - 1, q[PF.n].at = (uint64_t)atoll(argv[i]) * 1000000ull, PF.n++;
    if (!setjmp(idle)) pf_main(NULL);
    printf("paused %llu\n", (unsigned long long)PF.race_paused_ms);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "static struct {\n    PlatOnce once;", "// A capture replay has no game heap")
    state += "static void pf_log(void);\nstatic void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, int ms);\n"
    state += "static void prefetch_one(const tex_t *t);\n"
    main = srccut.function(SOURCE, "static void pf_main(")
    return srccut.build(tmp_path_factory.mktemp("pf"), HARNESS, {"pf.inc": state, "main.inc": main})


def run(exe: Path, *args: int) -> list[str]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_nothing_is_made_while_a_race_runs(exe: Path) -> None:
    assert run(exe, 1000, 0, 100) == ["made 1 1000", "made 2 1000", "paused 1000"]  # d8151502, #1023


def test_out_of_a_race_each_waits_its_delay(exe: Path) -> None:
    assert run(exe, 0, 0, 100, 1000) == ["made 1 300", "made 2 400", "made 3 1300", "paused 0"]


ROOM = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t flags; uint64_t size; } Heap;
typedef struct { struct { uint32_t memoryHeapCount; Heap memoryHeaps[2]; } mem_props; void *vma; } VkCtx;
typedef struct { uint64_t blockBytes, allocationBytes; } VmaStatistics;
typedef struct { VmaStatistics statistics; uint64_t usage, budget; } VmaBudget;
typedef void *VmaPool, *VmaAllocation;
typedef int VkResult, VkImage, VkImageCreateInfo;
typedef struct { uint32_t flags, requiredFlags; VmaPool pool; } VmaAllocationCreateInfo;
enum { VK_MAX_MEMORY_HEAPS = 16, VK_MEMORY_HEAP_DEVICE_LOCAL_BIT = 1, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT = 1,
       VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT = 2, VK_SUCCESS = 0, NO_ROOM = -2, TEX_PLACE_POOL = 1, TEX_PLACE_DEFAULT = 0 };
static VkCtx ctx = {.mem_props = {2, {{0, 16000ull << 20}, {VK_MEMORY_HEAP_DEVICE_LOCAL_BIT, 6000ull << 20}}}};
static VmaBudget heap[2];
static VkCtx *vk_ctx(void) { return &ctx; }
static void vmaGetHeapBudgets(void *a, VmaBudget *b) { (void)a; memcpy(b, heap, sizeof heap); }
static uint32_t tex_pool_type = 1;
static int tl_place, pool_gap, vram_gap;
static VkResult vmaFindMemoryTypeIndexForImageInfo(void *a, const VkImageCreateInfo *c, const VmaAllocationCreateInfo *i,
                                                   uint32_t *t) { (void)a, (void)c, (void)i; *t = 1; return VK_SUCCESS; }
// VMA: without NEVER_ALLOCATE a new block, without a required type system memory
static VkResult vmaCreateImage(void *a, const VkImageCreateInfo *c, const VmaAllocationCreateInfo *i, VkImage *img,
                               VmaAllocation *al, void *info) {
    (void)a, (void)c, (void)img, (void)al, (void)info;
    if (i->pool ? pool_gap : vram_gap) return VK_SUCCESS;
    if (!(i->flags & VMA_ALLOCATION_CREATE_NEVER_ALLOCATE_BIT)) { printf("new block "); return VK_SUCCESS; }
    if (!i->pool && !(i->requiredFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) { printf("system memory "); return VK_SUCCESS; }
    return NO_ROOM;
}

#include "room.inc"
#include "gaps.inc"

int main(int argc, char **argv) {
    if (argc == 5) {   // MiB: VRAM use, allocated in its blocks, the texture; its budget
        heap[1] = (VmaBudget){{strtoull(argv[1], 0, 10) << 20, strtoull(argv[2], 0, 10) << 20},
                              strtoull(argv[1], 0, 10) << 20, strtoull(argv[4], 0, 10) << 20};
        printf("%d\n", vram_room(strtoull(argv[3], 0, 10) << 20));
        return 0;
    }
    pool_gap = atoi(argv[1]), vram_gap = atoi(argv[2]);
    VmaAllocationCreateInfo ai = {0};
    VkImageCreateInfo ci = 0;
    VkImage img;
    VmaAllocation al;
    VkResult r = image_in_gaps(&ctx, &ctx, &ci, &ai, &img, &al);
    printf("%s\n", r != VK_SUCCESS ? "none" : tl_place == TEX_PLACE_POOL ? "pool" : "vram");
    return 0;
}
"""


@pytest.fixture(scope="module")
def room(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "#define PF_VRAM_PCT", "// Pace:") + srccut.function(SOURCE, "static int vram_room(")
    gaps = srccut.function(IMAGE, "static VkResult image_in_gaps(")
    return srccut.build(tmp_path_factory.mktemp("room"), ROOM, {"room.inc": cut, "gaps.inc": gaps})


@pytest.mark.parametrize(
    ("use", "allocated", "size", "budget", "expected"),
    [
        (3000, 2990, 8, 5000, "1"),  # under 80 % of the budget
        (4608, 3850, 8, 5000, "2"),  # past it, 758 MiB free inside the blocks: nothing was made ahead there before
        (4608, 4300, 8, 5000, "2"),  # 308 MiB: this one still leaves 300
        (4608, 4300, 9, 5000, "0"),
        (4608, 4600, 1, 5000, "0"),
        (4608, 4608, 1, 0, "1"),  # no budget known
    ],
)
def test_near_the_budget_only_the_free_space_of_the_blocks(
    room: Path, use: int, allocated: int, size: int, budget: int, expected: str
) -> None:
    assert run(room, use, allocated, size, budget) == [expected]


@pytest.mark.parametrize(("pool", "vram", "expected"), [(1, 1, "pool"), (0, 1, "vram"), (0, 0, "none")])
def test_a_texture_made_ahead_near_the_budget_takes_a_gap_or_nothing(
    room: Path, pool: int, vram: int, expected: str
) -> None:
    assert run(room, pool, vram) == [expected]
