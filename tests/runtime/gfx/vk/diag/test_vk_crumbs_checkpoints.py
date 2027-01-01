"""The breadcrumb report where the marks are checkpoints (runtime/gfx/vk/diag/vk_crumbs.c nv_report): after the newest
mark the GPU finished, the marks that follow it in its command buffer, the suspects.

Why: #1537 (Intel UHD 630) ended 7 marks before the last one made, and its log named the finished pass alone.
"""

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/diag/vk_crumbs.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef void *VkCommandBuffer, *VkQueue, *VkDevice;
enum { VK_CRUMB_UPLOAD, VK_CRUMB_PASS, VK_CRUMB_DISPATCH, RING = 64 };
enum { VK_STRUCTURE_TYPE_CHECKPOINT_DATA_NV = 1 };
typedef struct { uint32_t id, past; VkCommandBuffer cb; uint8_t kind; uint64_t frame; } Mark;
typedef struct { int sType; void *pNext; int stage; void *pCheckpointMarker; } VkCheckpointDataNV;
typedef void (*PFN_vkGetQueueCheckpointDataNV)(VkQueue, uint32_t *, VkCheckpointDataNV *);
typedef struct { VkDevice device; VkQueue gfx_queue; } VkCtx;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static Mark ring[RING];
static uint32_t seq;
static uint64_t stages[2];
static void checkpoints(VkQueue q, uint32_t *n, VkCheckpointDataNV *d) {
    (void)q, *n = 2;
    for (int i = 0; d && i < 2; i++) d[i].stage = 1 << i, d[i].pCheckpointMarker = (void *)(uintptr_t)stages[i];
}
static void *vkGetDeviceProcAddr(VkDevice d, const char *name) { return (void)d, (void)name, (void *)checkpoints; }
static void describe(uint32_t id, char *o, size_t size) { snprintf(o, size, "%u", id); }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
}
#include "report.inc"

static void put(uint32_t id, int cb, uint32_t past) {
    ring[id % RING] = (Mark){.id = id, .past = past, .cb = (void *)(uintptr_t)cb, .kind = VK_CRUMB_PASS, .frame = 5};
}
int main(int argc, char **argv) {
    (void)argv;
    put(10, 1, 12), put(11, 1, 0), put(12, 1, 0);   // a pass and its two draws
    put(13, 2, 0), put(14, 1, 0), put(15, 1, 0), seq = 15;
    stages[0] = argc > 1 ? 15 * 2 + 1 : 14 * 2, stages[1] = argc > 1 ? 15 * 2 + 1 : 10 * 2 + 1;
    nv_report();
    return 0;
}
"""


def test_what_follows_the_last_finished_mark_is_named(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static uint32_t next_in_cb(") + srccut.function(SOURCE, "static void nv_report(")
    exe = srccut.build(tmp_path, HARNESS, {"report.inc": cut}, flags=("-std=gnu11", "-Wall"))
    assert srccut.run(exe).stdout.splitlines()[1:] == [
        "vk:   stage 0x1 last ran the start of mark 14",
        "vk:   stage 0x2 last ran the end of mark 10",
        "vk:     after it, in order: 14",  # not its own draws, nor another command buffer's 13
        "vk:     after it, in order: 15",
    ]
    assert srccut.run(exe, "all").stdout.splitlines()[-1] == "vk:     after it: no more marks in its command buffer"
