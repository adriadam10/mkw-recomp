"""The memory of the stand-ins for what the game did not bind (runtime/gfx/vk/exec/vk_exec_view.c: make_dummy's image, the
zero buffer of dummies_init, free_dummy), cut from the real source over a scripted allocator. When memory is full under
our own cap they are made past it (vk_mem_past_cap, vk_mem_past_cap_image) and freed in the allocator they came from; the
game stops only if there is no memory there either. A 2-player race's replay at a cap of 2000 MiB stopped at a 1x1 image
with 5 GB of the PC's RAM free.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_view_standin.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_view.c"

# argv[1]: the allocator under our cap has memory; argv[2]: there is some past it
HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int VkResult, VkImage, VkBuffer, VkImageView, VkDevice, VmaAllocator, VmaAllocation;
typedef int VkImageCreateInfo, VkBufferCreateInfo, VmaAllocationCreateInfo;
typedef struct { void *pMappedData; } VmaAllocationInfo;
typedef struct { VmaAllocator vma; VkDevice device; } VkCtx;
enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, CAPPED = 1, PAST = 2 };
#include "dummy.inc"
static struct { VkBuffer zbuf; VmaAllocation zalloc; VmaAllocator zvma; } Z;
static VkCtx ctx = {.vma = CAPPED};
static VkCtx *vk_ctx(void) { return &ctx; }
static int room[3];
static char mem[16];
#define ZERO_BYTES sizeof mem
#define VK_WHOLE_SIZE 0
#define rt_fatal(...) (printf("FATAL: " __VA_ARGS__), putchar('\n'), exit(0))
static VkResult make(VmaAllocator v, int *obj, VmaAllocation *a) { *obj = *a = v; return room[v] ? VK_SUCCESS : -2; }
static VkResult vmaCreateImage(VmaAllocator v, const int *ii, const int *ai, VkImage *i, VmaAllocation *a, void *info) {
    (void)ii, (void)ai, (void)info;
    return make(v, i, a);
}
static VkResult vmaCreateBuffer(VmaAllocator v, const int *bi, const int *ai, VkBuffer *b, VmaAllocation *a, VmaAllocationInfo *o) {
    (void)bi, (void)ai;
    o->pMappedData = mem;
    return make(v, b, a);
}
static VkResult vk_mem_past_cap(const int *bi, int ai, const char *what, VmaAllocator *from, VkBuffer *b, VmaAllocation *a,
                                VmaAllocationInfo *o) {
    (void)what;
    return vmaCreateBuffer(*from = PAST, bi, &ai, b, a, o);
}
static VkResult vk_mem_past_cap_image(const int *ii, int ai, const char *what, VmaAllocator *from, VkImage *i, VmaAllocation *a) {
    (void)what;
    return vmaCreateImage(*from = PAST, ii, &ai, i, a, NULL);
}
static void vmaFlushAllocation(VmaAllocator v, VmaAllocation a, int off, int size) {
    (void)off, (void)size;
    printf("buffer of allocator %d flushed in %d\n", a, v);
}
static void vmaDestroyImage(VmaAllocator v, VkImage i, VmaAllocation a) { (void)i; printf("image of allocator %d freed in %d\n", a, v); }
static void vkDestroyImageView(VkDevice d, VkImageView v, void *cb) { (void)d, (void)cb; printf("view %d gone\n", v); }
#include "free.inc"
int main(int argc, char **argv) {
    (void)argc;
    room[CAPPED] = atoi(argv[1]), room[PAST] = atoi(argv[2]);
    VkCtx *c = vk_ctx();
    Dummy made = {.view = 5, .sview = 6}, *d = &made;
    VkImage *image = &d->image;
    int ii = 0, ia = 0, bi = 0, ai = 0, i = 3;
    VmaAllocationInfo info;
#include "image.inc"
    free_dummy(d);
#include "buffer.inc"
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    internal = SOURCE.with_name("vk_draw_internal.h")
    cuts = {
        "dummy.inc": srccut.between(
            internal, "typedef struct { VkImage image; VmaAllocation alloc;", "typedef struct {\n    int ready;"
        ),
        "free.inc": srccut.function(SOURCE, "static void free_dummy("),
        "image.inc": srccut.between(SOURCE, "    d->vma = c->vma;", "    VkImageViewCreateInfo vi = "),
        "buffer.inc": srccut.between(SOURCE, "    Z.zvma = c->vma;", "    VkBufferViewCreateInfo bv = "),
    }
    return srccut.build(tmp_path_factory.mktemp("standin"), HARNESS, cuts)


@pytest.mark.parametrize(("capped", "past", "where"), [(1, 1, 1), (0, 1, 2)])
def test_a_stand_in_is_freed_where_it_was_made(exe: Path, capped: int, past: int, where: int) -> None:
    lines = srccut.run(exe, str(capped), str(past)).stdout.splitlines()
    image, buffer = f"image of allocator {where} freed in {where}", f"buffer of allocator {where} flushed in {where}"
    assert lines == ["view 6 gone", "view 5 gone", image, buffer]


def test_the_game_stops_when_the_driver_is_full_too(exe: Path) -> None:
    assert srccut.run(exe, "0", "0").stdout == "FATAL: vk: stand-in image 3 failed\n"
