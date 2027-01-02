"""A capture's replay with the game a frame ahead (runtime/gfx/vk/diag/vk_hold.c, MKW_CAP_LATE), the whole file built over
a queue that prints what reaches it:

- a frame's submissions reach the queue, in order and with their semaphores and fence, only once the next frame is
  recorded whole.
- whoever waits for the GPU sends all that is kept first, in order, and is counted; off, it does nothing.
- what the caller passed is copied: its arrays are gone by the time the submission goes.

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_hold.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/diag/vk_hold.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkQueue, VkFence, VkResult;
typedef struct { int commandBuffer; } VkCommandBufferSubmitInfo;
typedef struct { int semaphore; uint64_t value; } VkSemaphoreSubmitInfo;
typedef struct {
    int sType;
    uint32_t waitSemaphoreInfoCount, commandBufferInfoCount, signalSemaphoreInfoCount;
    const VkSemaphoreSubmitInfo *pWaitSemaphoreInfos, *pSignalSemaphoreInfos;
    const VkCommandBufferSubmitInfo *pCommandBufferInfos;
} VkSubmitInfo2;
enum { VK_SUCCESS, VK_STRUCTURE_TYPE_SUBMIT_INFO_2 };
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    vprintf(f, ap);
    va_end(ap);
    printf("\n");
}
static void rt_fatal(const char *f, ...) { puts(f); exit(3); }
static int32_t plat_inc32(volatile int32_t *n) { return ++*n; }
static void vk_queue_lock(void) {}
static void vk_queue_unlock(void) {}
static int vk_submit_again(VkResult r, int *ms) { (void)r, (void)ms; return 0; }
static void vk_mem_grow(void **p, int *cap, size_t e) { *cap = *cap ? *cap * 2 : 2; *p = realloc(*p, (size_t)*cap * e); }
static VkResult vkQueueSubmit2(VkQueue q, uint32_t n, const VkSubmitInfo2 *s, VkFence f) {
    (void)n;
    printf("q%d", q);
    for (uint32_t i = 0; i < s->commandBufferInfoCount; i++) printf(" cb%d", s->pCommandBufferInfos[i].commandBuffer);
    for (uint32_t i = 0; i < s->waitSemaphoreInfoCount; i++) printf(" wait%llu", (unsigned long long)s->pWaitSemaphoreInfos[i].value);
    for (uint32_t i = 0; i < s->signalSemaphoreInfoCount; i++) printf(" sig%llu", (unsigned long long)s->pSignalSemaphoreInfos[i].value);
    printf(" fence%d\n", f);
    return VK_SUCCESS;
}

#include "hold.inc"

static void sub(int cb, int nw, VkFence f) {
    VkCommandBufferSubmitInfo c[2] = {{cb}, {cb + 1}};
    VkSemaphoreSubmitInfo w = {1, (uint64_t)cb}, s = {1, (uint64_t)cb + 5};
    VkSubmitInfo2 si = {.commandBufferInfoCount = 2, .pCommandBufferInfos = c, .waitSemaphoreInfoCount = (uint32_t)nw,
                        .pWaitSemaphoreInfos = &w, .signalSemaphoreInfoCount = 1, .pSignalSemaphoreInfos = &s};
    vk_hold_submit(7, &si, f);
    memset(c, 0xff, sizeof c), memset(&w, 0xff, sizeof w), memset(&s, 0xff, sizeof s);
}

int main(void) {
    vk_hold_all("nobody");
    vk_hold_start();
    sub(10, 1, 0), sub(20, 0, 3);
    puts("frame 1 ends"), vk_hold_frame();
    sub(30, 0, 0);
    puts("frame 2 ends"), vk_hold_frame();
    sub(40, 0, 0);
    puts("a wait"), vk_hold_all("a fence wait");
    vk_hold_all("a fence wait");
    vk_hold_log();
    return 0;
}
"""


def test_a_frame_goes_once_the_next_is_recorded(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = "\n".join(line for line in text.splitlines() if not line.startswith('#include "')) + "\n"
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    exe = srccut.build(tmp_path, HARNESS, {"hold.inc": cut}, flags=flags)
    assert srccut.output(exe).splitlines() == [
        "frame 1 ends",
        "frame 2 ends",
        "q7 cb10 cb11 wait10 sig15 fence0",
        "q7 cb20 cb21 sig25 fence3",
        "a wait",
        "q7 cb30 cb31 sig35 fence0",
        "q7 cb40 cb41 sig45 fence0",
        "cap: late: 2 submissions ran after the next frame was recorded, 2 went before (MKW_CAP_LATE)",
        "cap: late: sent early by a fence wait: 1 times, 2 submissions",
    ]
