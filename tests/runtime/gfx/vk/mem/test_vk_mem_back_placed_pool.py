"""A pool whose placed map fails keeps the game's bytes (placed_pool, runtime/gfx/vk/mem/vk_mem_back.c).

Why: the driver may drop the guest range before it refuses the map. Fresh pages replace it, and the copy taken into the
allocation has to come back: it never did, so the pool read as zeros.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_back_placed_pool.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/mem/vk_mem_back.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
enum { VK_SUCCESS, VK_ERROR_MEMORY_MAP_FAILED, VK_WHOLE_SIZE, VK_MEMORY_MAP_PLACED_BIT_EXT,
       VK_STRUCTURE_TYPE_MEMORY_MAP_INFO_KHR, VK_STRUCTURE_TYPE_MEMORY_UNMAP_INFO_KHR,
       VK_STRUCTURE_TYPE_MEMORY_MAP_PLACED_INFO_EXT };
typedef int VkResult;
typedef struct { int sType; const void *pNext; int flags; int memory, size; } VkMemoryMapInfoKHR;
typedef struct { int sType; int memory; } VkMemoryUnmapInfoKHR;
typedef struct { int sType; void *pPlacedAddress; } VkMemoryMapPlacedInfoEXT;
typedef struct { int device; } VkCtx;
static uint8_t guest[8192], driver[8192], elsewhere[8192];
static int wrong_address, maps;
static uint64_t marked;
static VkResult p_map2(int device, const VkMemoryMapInfoKHR *mi, void **p) {
    (void)device;
    if (mi->pNext) {                       /* the placed map: the range is lost, and the map fails or lands elsewhere */
        memset(guest, 0xee, sizeof guest);
        if (!wrong_address) return VK_ERROR_MEMORY_MAP_FAILED;
        return maps++, *p = elsewhere, VK_SUCCESS;
    }
    return maps++, *p = driver, VK_SUCCESS;
}
static void p_unmap2(int device, const VkMemoryUnmapInfoKHR *ui) { (void)device, (void)ui, maps--; }
static int plat_mem_replace_anon(uint64_t lo, uint64_t n) { memset((void *)(uintptr_t)lo, 0, n); return 1; }
static void mem_mark(uint64_t a, uint64_t n) { (void)a, marked += n; }
#define rt_fatal(...) abort()
int main(int argc, char **argv) {
    (void)argv;
    wrong_address = argc > 1;
    VkCtx ctx = {0}, *c = &ctx;
    int mem = 1;
    uint64_t lo = (uint64_t)(uintptr_t)guest, n = sizeof guest;
    const char *why = NULL;
    for (unsigned i = 0; i < n; i++) guest[i] = (uint8_t)(i * 7 + 1);
#include "map.inc"
    unsigned bad = 0;
    for (unsigned i = 0; i < n; i++) bad += guest[i] != (uint8_t)(i * 7 + 1);
    printf("%u bytes lost, marked %d, maps left %d, %s\n", bad, marked == n, maps, why ? why : "placed");
    return 0;
}
"""


@pytest.mark.parametrize("args", [(), ("elsewhere",)], ids=["refused", "elsewhere"])
def test_a_failed_placed_map_gives_the_bytes_back(tmp_path: Path, args: tuple[str, ...]) -> None:
    cut = srccut.between(SOURCE, "    if (!why) {   // fill it through", "    if (why) {\n        static volatile")
    exe = srccut.build(tmp_path, HARNESS, {"map.inc": cut})
    out = srccut.run(exe, *args)
    assert out.stdout.strip() == "0 bytes lost, marked 1, maps left 0, placed map failed", out.stdout + out.stderr
