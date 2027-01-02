"""The mirrors' uploads copied while recording (runtime/gfx/vk/mem/vk_mem_mstage.c, MKW_MIRROR_STAGE), the whole file built
over model pools, staging and a command buffer that copies at once:

- the mirror gets the bytes the game's memory had at the copy, whatever the game writes afterwards (the frame wait a frame
  late, MKW_FENCE_LATE: the next frame's bytes reached the frame before).
- the bytes an unfinished submission still writes back into are left to the GPU's own copy, and the rest of their page
  and range is copied; once that submission is done they are copied too. Another pool's pending bytes change nothing.
- with bytes left to the GPU, the game's wait is for the part that copies them; with none it waits for nothing.
- ranges larger than one staging buffer go in several, and every staging buffer goes at the submission's fence.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_mstage.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_mstage.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t *VkBuffer, *VmaAllocation;
typedef int VkCommandBuffer;
typedef struct { uint64_t srcOffset, dstOffset, size; } VkBufferCopy;
typedef struct { int vma; } VkCtx;
typedef struct PoolRec { uint64_t import_lo, aw_fence; VkBuffer mbuf; } PoolRec;
typedef struct { PoolRec *r; uint64_t off, size; } MRange;
#define VK_WHOLE_SIZE (~0ull)
#define RT_KNOB_ON(m) ((m) == 1)
static const char *rt_ahead(void) { return "0"; }
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return 1; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { puts(f); exit(3); }
static uint64_t kern_now_ns(void) { return 0; }
static uint64_t done;
static uint64_t vk_sync_fence_done(void) { return done; }
static uint64_t vk_sync_part_next(void) { return 41; }
static uint64_t waited;
static int vk_sync_part_wait_ns(uint64_t part, uint64_t ns) { (void)ns; waited = part; return 1; }
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static int nstage, live, late_frees;
static uint64_t largest;
static void *vk_staging(uint64_t size, VkBuffer *b, VmaAllocation *a) {
    nstage++, live++;
    if (size > largest) largest = size;
    return *b = *a = malloc(size);
}
static void vmaFlushAllocation(int vma, VmaAllocation a, uint64_t o, uint64_t n) { (void)vma, (void)a, (void)o, (void)n; }
static void vmaDestroyBuffer(int vma, VkBuffer b, VmaAllocation a) { (void)vma, (void)a; free(b), live--; }
static struct { uint64_t fence; void (*fn)(void *); void *arg; } cbs[64];
static int ncbs;
static void vk_completion_add(uint64_t fence, void (*fn)(void *), void *arg) { cbs[ncbs].fence = fence, cbs[ncbs].fn = fn, cbs[ncbs++].arg = arg; }
static void mem_copy_out(void *d, uint64_t a, uint64_t n) { memcpy(d, (const void *)(uintptr_t)a, n); }
static void vk_mem_grow(void **p, int *cap, size_t e) { *cap = *cap ? *cap * 2 : 2; *p = realloc(*p, (size_t)*cap * e); }
// The GPU runs the copies at run(), after the game went on writing.
static struct { VkBuffer s, d; VkBufferCopy c; } cmds[256];
static int ncmds;
static void vkCmdCopyBuffer(VkCommandBuffer cb, VkBuffer s, VkBuffer d, uint32_t n, const VkBufferCopy *c) {
    (void)cb;
    for (uint32_t i = 0; i < n; i++) cmds[ncmds].s = s, cmds[ncmds].d = d, cmds[ncmds++].c = c[i];
}
static void run(void) { for (int i = 0; i < ncmds; i++) memcpy(cmds[i].d + cmds[i].c.dstOffset, cmds[i].s + cmds[i].c.srcOffset, cmds[i].c.size); }

#include "mstage.inc"

#define P 4096
int main(int argc, char **argv) {
    (void)argc;
    uint64_t size = !strcmp(argv[1], "big") ? 40ull << 20 : 8 * P;
    uint8_t *game = malloc(size), *other = malloc(size);
    memset(game, 1, size);
    PoolRec r = {(uintptr_t)game, 0, calloc(1, size)}, o = {(uintptr_t)other, 0, calloc(1, size)};
    MRange a[1] = {{&r, 0, size}}, *left = NULL;
    int nleft = 0, cleft = 0;
    uint64_t copies = 0;
    if (!mstage_on()) return 4;
    if (!strcmp(argv[1], "pending") || !strcmp(argv[1], "finished")) mstage_wrote(&r, 2 * P + 8, P, 7), mstage_wrote(&r, 6 * P, 4, 7);
    if (!strcmp(argv[1], "other")) mstage_wrote(&o, 0, size, 7);
    if (!strcmp(argv[1], "finished")) done = 7;
    uint64_t n = mstage_copy(0, a, 1, 9, &left, &nleft, &cleft, &copies);
    memset(game, 2, size);   // the next frame
    run();
    printf("%llu left", (unsigned long long)n);
    for (int i = 0; i < nleft; i++) printf(" %llu+%llu", (unsigned long long)left[i].off, (unsigned long long)left[i].size);
    vk_mem_stage_wait();
    printf(" wait %d", (int)waited);
    printf(" mirror ");
    int same = 1;
    for (uint64_t i = 1; i < size; i++) same &= r.mbuf[i] == r.mbuf[0];
    if (size == 8 * P) for (int i = 0; i < 8; i++) printf("%d", r.mbuf[i * P + P / 2]);
    else printf("%d%s", r.mbuf[0], same ? " all" : " mixed");
    for (int i = 0; i < ncbs; i++) late_frees += cbs[i].fence == 9, cbs[i].fn(cbs[i].arg);
    printf(" staging %d largest %llu freed at the fence %d live %d\n", nstage, (unsigned long long)largest >> 20, late_frees, live);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = "\n".join(line for line in text.splitlines() if not line.startswith('#include "')) + "\n"
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("mstage"), HARNESS, {"mstage.inc": cut}, flags=flags)


@pytest.mark.parametrize(
    ("case", "left", "wait", "mirror"),
    [
        ("plain", {}, 0, "11111111"),  # the next frame's 2s never get there
        ("other", {}, 0, "11111111"),
        ("pending", {8200: 4096, 24576: 4}, 41, "11011111"),  # 8 bytes into page 2 for a page; 4 bytes of page 6
        ("finished", {}, 0, "11111111"),
    ],
)
def test_the_mirror_gets_the_bytes_of_the_recording(
    exe: Path, case: str, left: dict[int, int], wait: int, mirror: str
) -> None:
    copied = 8 * 4096 - sum(left.values())
    says = "".join(f" {at}+{size}" for at, size in left.items())
    assert srccut.output(exe, case) == (
        f"{copied} left{says} wait {wait} mirror {mirror} staging 1 largest 0 freed at the fence 1 live 0\n"
    )


def test_a_large_range_goes_in_several_staging_buffers(exe: Path) -> None:
    assert srccut.output(exe, "big") == f"{40 << 20} left wait 0 mirror 1 all staging 3 largest 16 freed at the fence 3 live 0\n"
