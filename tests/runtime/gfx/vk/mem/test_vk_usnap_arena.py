"""The buffers the snapshot of uniform blocks copies into (runtime/gfx/vk/mem/vk_usnap.c arena_get, arena_done), cut
from the source over a scripted allocator:

- the three the submissions in flight can hold are made with the first, at boot: 262 of 442 recorded runs made the third
  while driving, and the block of memory it can bring stops the game for a moment (vk_headroom.c).
- they go round from there; one more in flight gets one of its own. A snapshot over 4 MiB (3D has three copies in it)
  takes 8, 16, ... and the first of a size brings three again.
- the submission that asks has its own first: with room for one it gets it, without any it has none, and the next one
  asks again and brings the three; after a shutdown the first makes them all again.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_usnap_arena.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_usnap.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef uint64_t VkBuffer, VmaAllocation;
typedef int VkResult, PlatMutex;
typedef struct { int sType; uint64_t size; uint32_t usage; } VkBufferCreateInfo;
typedef struct { int usage; uint32_t flags; } VmaAllocationCreateInfo;
typedef struct { void *pMappedData; } VmaAllocationInfo;
typedef struct { int vma; } VkCtx;
enum { VK_SUCCESS, VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE };
enum { VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT = 1, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT = 2, VK_BUFFER_USAGE_VERTEX_BUFFER_BIT = 4,
       VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT = 1, VMA_ALLOCATION_CREATE_MAPPED_BIT = 2 };
#define PLAT_MUTEX_INIT 0
static int made, gone, refused, room = -1, locked;   // room: how many more the driver gives, -1 any
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint32_t vk_bda_usage(void) { return 0; }
static void plat_mutex_lock(PlatMutex *m) { if (*m) puts("locked twice"), exit(1); *m = locked = 1; }
static void plat_mutex_unlock(PlatMutex *m) { *m = locked = 0; }
static void rt_fatal(const char *f, ...) { puts(f), exit(1); }
static void rt_log(const char *f, ...) { (void)f; }
static VkResult vmaCreateBuffer(int a, const VkBufferCreateInfo *bi, const VmaAllocationCreateInfo *ai, VkBuffer *b,
                                VmaAllocation *al, VmaAllocationInfo *info) {
    (void)a, (void)ai;
    if (locked) puts("asks the driver under the lock"), exit(1);
    if (!room) return refused++, -2;
    room -= room > 0;
    printf("%llu ", (unsigned long long)(bi->size >> 20));
    *b = (VkBuffer)++made, *al = (VmaAllocation)made, info->pMappedData = &made;
    return VK_SUCCESS;
}
static void vmaDestroyBuffer(int a, VkBuffer b, VmaAllocation al) { (void)a, (void)b, (void)al, gone++; }

typedef struct Arena {
    struct Arena *next;
    VkBuffer buf;
    VmaAllocation alloc;
    uint8_t *map;
    uint64_t size;
} Arena;
#include "arena.inc"

#define MIB (1ull << 20)
#define SAY(...) (printf(__VA_ARGS__), puts(""))
int main(void) {
    Arena *a[12];
    room = 0;
    int none = arena_get(100) == NULL;
    SAY("no memory: %d, asked %d", none, refused);
    room = -1;
    a[0] = arena_get(100), SAY("| first");
    a[1] = arena_get(4 * MIB), a[2] = arena_get(1), SAY("| in flight");
    a[3] = arena_get(1), SAY("| one more");
    for (int turn = 0; turn < 3; turn++) {
        for (int i = 0; i < 4; i++) arena_done(a[i]);
        for (int i = 0; i < 4; i++) a[i] = arena_get(4 * MIB);
    }
    SAY("| round");
    arena_done(a[3]), a[4] = arena_get(4 * MIB + 1), SAY("| larger than the free one");
    a[3] = arena_get(8 * MIB), a[5] = arena_get(5 * MIB), a[6] = arena_get(4 * MIB), SAY("| all in flight");
    room = 0;
    none = arena_get(1) == NULL;
    room = -1;
    a[7] = arena_get(1), SAY("| after none: %d", none);
    a[8] = arena_get(6 * MIB), SAY("| one more of the larger");
    a[9] = arena_get(16 * MIB), SAY("| two sizes up");
    room = 1;
    a[10] = arena_get(17 * MIB), SAY("| room for one: %d", a[10] != NULL);
    room = -1;
    for (int i = 0; i < 11; i++) arena_done(a[i]);
    vk_usnap_shutdown(), SAY("shutdown: %d of %d", gone, made);
    a[0] = arena_get(1), SAY("| first after it");
    return 0;
}
"""


def test_the_arenas_in_flight_are_made_with_the_first(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define ARENA_MIN", "int vk_usnap_host_wanted;")
    cut += srccut.between(SOURCE, "static Arena *free_arenas;", "static void *grow(")
    cut += srccut.between(SOURCE, "static Arena *arena_new(", "// The largest storage or vertex buffer of the snapshot")
    cut += srccut.function(SOURCE, "void vk_usnap_shutdown(")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"arena.inc": cut}))
    assert r.stdout.splitlines() == [
        "no memory: 1, asked 1",
        "4 4 4 | first",
        "| in flight",
        "4 | one more",
        "| round",
        "8 8 8 | larger than the free one",
        "| all in flight",
        "4 | after none: 1",
        "8 | one more of the larger",
        "16 16 16 | two sizes up",
        "32 | room for one: 1",
        "shutdown: 13 of 13",
        "4 4 4 | first after it",
    ], r.stdout + r.stderr
