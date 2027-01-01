"""The texture queue (runtime/gfx/vk/mem/vk_upq.c), the whole file over a recorded Vulkan:

- the queue it takes: a compute family without graphics that no one else submits to, the clock keeper's second queue, and
  never a family the device already asks for (transfer, optical flow): a family listed twice makes vkCreateDevice invalid.
- a batch is sent when it is large enough or when what it made is about to be used, not at each texture, and each of its
  numbers is signalled once, in order.
- the graphics queue waits once for the newest batch needed; what it waited for already is not waited for again.
- the 257th batch in flight waits for the oldest one, whose command buffer it takes.
- outside enter and leave a thread is on the graphics queue; the submission happens under the queue lock.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_upq.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_upq.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkDevice, VkQueue, VkSemaphore, VkCommandPool, VkCommandBuffer, VkFence;
typedef int VkResult, VkSemaphoreType, VkStructureType, VkCommandBufferLevel;
typedef uint64_t VkPipelineStageFlags2;
typedef uint32_t VkFlags;
#define VK_NULL_HANDLE 0
enum { VK_SUCCESS = 0, VK_ERROR_DEVICE_LOST = -4, VK_QUEUE_GRAPHICS_BIT = 1, VK_QUEUE_COMPUTE_BIT = 2, VK_QUEUE_TRANSFER_BIT = 4 };
#define VK_QUEUE_FAMILY_IGNORED (~0u)
#define VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT 0x10000ull
enum { VK_STRUCTURE_TYPE_SEMAPHORE_TYPE_CREATE_INFO, VK_STRUCTURE_TYPE_SEMAPHORE_CREATE_INFO, VK_SEMAPHORE_TYPE_TIMELINE,
       VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
       VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, VK_COMMAND_BUFFER_LEVEL_PRIMARY, VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO,
       VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
       VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, VK_STRUCTURE_TYPE_SUBMIT_INFO_2 };
typedef struct { VkStructureType sType; const void *pNext; VkSemaphoreType semaphoreType; uint64_t initialValue; } VkSemaphoreTypeCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; } VkSemaphoreCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t queueFamilyIndex; } VkCommandPoolCreateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkCommandPool commandPool; VkCommandBufferLevel level; uint32_t commandBufferCount; } VkCommandBufferAllocateInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t semaphoreCount; const VkSemaphore *pSemaphores; const uint64_t *pValues; } VkSemaphoreWaitInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; const void *pInheritanceInfo; } VkCommandBufferBeginInfo;
typedef struct { VkStructureType sType; const void *pNext; VkCommandBuffer commandBuffer; uint32_t deviceMask; } VkCommandBufferSubmitInfo;
typedef struct { VkStructureType sType; const void *pNext; VkSemaphore semaphore; uint64_t value; VkPipelineStageFlags2 stageMask; uint32_t deviceIndex; } VkSemaphoreSubmitInfo;
typedef struct { VkStructureType sType; const void *pNext; VkFlags flags; uint32_t waitSemaphoreInfoCount; const VkSemaphoreSubmitInfo *pWaitSemaphoreInfos; uint32_t commandBufferInfoCount; const VkCommandBufferSubmitInfo *pCommandBufferInfos; uint32_t signalSemaphoreInfoCount; const VkSemaphoreSubmitInfo *pSignalSemaphoreInfos; } VkSubmitInfo2;
typedef struct { VkFlags queueFlags; uint32_t queueCount, timestampValidBits; } VkQueueFamilyProperties;
typedef struct { VkDevice device; VkQueue texq; uint32_t texq_family, gfx_family, xfer_family, of_family, clk_family; } VkCtx;
typedef struct { int depth; } PlatRMutex;
#define PLAT_RMUTEX_INIT {0}

static VkCtx ctx = {.device = 1, .texq = 5};
static VkCtx *vk_ctx(void) { return &ctx; }
static uint64_t gpu_done;   // the batch the GPU is at
static int qlock, refuse, lost;
static void plat_rmutex_lock(PlatRMutex *m) { m->depth++; }
static void plat_rmutex_unlock(PlatRMutex *m) { if (--m->depth < 0) printf("unlocked twice "); }
static void vk_queue_lock(void) { qlock++; }
static void vk_queue_unlock(void) { qlock--; }
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { (void)f; printf("fatal\n"); exit(0); }
static int vk_submit_again(VkResult r, int *ms) { return r == -2 && (*ms += 20) < 100; }
static int vk_lost(VkResult r) { return r == VK_ERROR_DEVICE_LOST; }
static void vk_exec_recent_log(void) { printf("last programs "); }
static VkResult vkCreateSemaphore(VkDevice d, const VkSemaphoreCreateInfo *i, void *a, VkSemaphore *s) { (void)d, (void)i, (void)a; *s = 9; return 0; }
static VkResult vkCreateCommandPool(VkDevice d, const VkCommandPoolCreateInfo *i, void *a, VkCommandPool *p) { (void)d, (void)i, (void)a; *p = 8; return 0; }
static VkResult vkAllocateCommandBuffers(VkDevice d, const VkCommandBufferAllocateInfo *i, VkCommandBuffer *cb) {
    (void)d;
    for (uint32_t k = 0; k < i->commandBufferCount; k++) cb[k] = 100 + k;
    return 0;
}
static VkResult vkGetSemaphoreCounterValue(VkDevice d, VkSemaphore s, uint64_t *v) { (void)d, (void)s; *v = gpu_done; return 0; }
static VkResult vkWaitSemaphores(VkDevice d, const VkSemaphoreWaitInfo *w, uint64_t ns) {
    (void)d, (void)ns;
    printf("wait%llu ", (unsigned long long)w->pValues[0]);
    gpu_done = w->pValues[0];
    return 0;
}
static VkResult vkResetCommandBuffer(VkCommandBuffer cb, VkFlags f) { (void)cb, (void)f; return 0; }
static VkResult vkBeginCommandBuffer(VkCommandBuffer cb, const VkCommandBufferBeginInfo *i) { (void)i; printf("begin%d ", (int)cb); return 0; }
static VkResult vkEndCommandBuffer(VkCommandBuffer cb) { (void)cb; return 0; }
static VkResult vkQueueSubmit2(VkQueue q, uint32_t n, const VkSubmitInfo2 *s, VkFence f) {
    (void)n, (void)f;
    if (refuse) return refuse--, -2;
    if (lost) return VK_ERROR_DEVICE_LOST;
    printf("sent%llu%s ", (unsigned long long)s->pSignalSemaphoreInfos[0].value, q != 5 ? " elsewhere" : qlock != 1 ? " unlocked" : "");
    return 0;
}
static void vkDestroySemaphore(VkDevice d, VkSemaphore s, void *a) { (void)d, (void)s, (void)a; }
static void vkDestroyCommandPool(VkDevice d, VkCommandPool p, void *a) { (void)d, (void)p, (void)a; }

#include "upq.inc"

int main(int argc, char **argv) {
    if (argv[1][0] == 'p') {   // p GFX XFER OF CLK FLAGS:COUNT:BITS...
        ctx.gfx_family = (uint32_t)atoi(argv[2]), ctx.xfer_family = (uint32_t)atoi(argv[3]);
        ctx.of_family = (uint32_t)atoi(argv[4]), ctx.clk_family = (uint32_t)atoi(argv[5]);
        VkQueueFamilyProperties qp[8];
        uint32_t n = 0, index = 7;
        for (int i = 6; i < argc; i++, n++) sscanf(argv[i], "%u:%u:%u", &qp[n].queueFlags, &qp[n].queueCount, &qp[n].timestampValidBits);
        int f = (int)vk_upq_pick(&ctx, qp, n, &index);
        printf("%d %u\n", f, index);
        return 0;
    }
    for (int i = 2; i < argc; i++) {   // s: a script
        long long v = atoll(argv[i] + 1);
        VkSemaphoreSubmitInfo w;
        switch (argv[i][0]) {
        case 'r': vk_upq_begin(), vk_upq_work((uint64_t)v << 20), vk_upq_end(); break;   // v M texels recorded
        case 'o': vk_upq_flush(1); break;
        case 'f': vk_upq_flush(0); break;
        case 'n': vk_upq_need((uint64_t)v); break;
        case 't': if (vk_upq_take(&w)) printf("after%llu ", (unsigned long long)w.value); else printf("free "); break;
        case 'g': gpu_done = (uint64_t)v; break;   // the GPU is done with batch v
        case 'l': printf("last%llu ", (unsigned long long)vk_upq_last()); break;
        case 'b': for (long long k = 0; k < v; k++) { vk_upq_begin(), vk_upq_end(), vk_upq_flush(0); } break;
        case 'm': refuse = (int)v; break;   // the driver has no memory v times
        case 'x': lost = 1; break;
        case 'h': vk_upq_enter(), printf("%d", vk_upq_here()), vk_upq_leave(), printf("%d ", vk_upq_here()); break;
        case 'q': vk_upq_shutdown(); break;
        case 'd': printf("%llu ", (unsigned long long)vk_upq_defers()); break;
        case 'w': vk_upq_wait(); break;
        }
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").partition('#include "platform/platform.h"\n')[2]
    return srccut.build(tmp_path_factory.mktemp("upq"), HARNESS, {"upq.inc": body})


def run(exe: Path, *args: object) -> str:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


GFX, COMPUTE, XFER = "7:16:64", "6:8:64", "4:2:64"
NONE = -1


@pytest.mark.parametrize(
    ("gfx", "xfer", "of", "clk", "families", "takes"),
    [
        (0, 1, NONE, NONE, [GFX, XFER, COMPUTE], "2 0"),  # an RTX 3080 Ti, Linux
        (0, 1, NONE, 2, [GFX, XFER, COMPUTE], "2 1"),  # the same on Windows: the clock keeper has the first queue
        (0, 1, NONE, 2, [GFX, XFER, "6:1:64"], "-1 0"),  # one queue, the keeper's
        (0, 1, NONE, NONE, [GFX, COMPUTE], "-1 0"),  # the compute family is the one the uploads transfer on
        (0, 0, 1, NONE, [GFX, COMPUTE], "-1 0"),  # ... or the optical flow's
        (0, 0, NONE, NONE, [GFX], "-1 0"),  # one family
        (0, 0, NONE, NONE, [GFX, GFX], "-1 0"),  # graphics again: no queue beside the frame
        (0, 0, NONE, NONE, [GFX, "6:8:0", COMPUTE], "2 0"),  # no timestamps on the first
    ],
)
def test_the_queue_it_takes(exe: Path, gfx: int, xfer: int, of: int, clk: int, families: list[str], takes: str) -> None:
    assert run(exe, "p", gfx, xfer, of, clk, *families) == takes


def test_a_batch_is_sent_once_large_or_asked(exe: Path) -> None:
    # 10 M texels wait for more, 17 M go; the rest goes when the threads have nothing left
    assert run(exe, "s", "r10", "o", "r7", "o", "o", "r1", "o", "f", "f") == "begin101 sent1 begin102 sent2"


def test_the_first_use_sends_the_open_batch_and_waits_once(exe: Path) -> None:
    assert run(exe, "s", "r1", "l", "t", "n1", "t", "t") == "begin101 last1 free sent1 after1 free"


def test_a_wait_for_a_later_batch_covers_the_earlier_ones(exe: Path) -> None:
    assert (
        run(exe, "s", "r1", "f", "r1", "f", "n2", "n1", "t", "n1", "t") == "begin101 sent1 begin102 sent2 after2 free"
    )


def test_nothing_of_this_queue_needs_no_wait(exe: Path) -> None:
    assert run(exe, "s", "n0", "t", "f") == "free"


def test_a_full_ring_waits_for_its_oldest_batch(exe: Path) -> None:
    out = run(exe, "s", "b256", "r1", "g2", "f", "r1").split()
    assert out[-5:] == ["sent256", "wait1", "begin101", "sent257", "begin102"]  # batch 258's buffer is free: no wait


def test_a_driver_short_of_memory_is_asked_again(exe: Path) -> None:
    assert run(exe, "s", "r1", "m2", "f") == "begin101 sent1"


def test_a_lost_device_says_what_ran(exe: Path) -> None:
    assert run(exe, "s", "r1", "x", "f") == "begin101 last programs fatal"


def test_enter_and_leave_and_a_second_device(exe: Path) -> None:
    assert run(exe, "s", "h", "r1", "n1", "t", "q", "l", "r1", "f", "n1", "t") == (
        "10 begin101 sent1 after1 last0 begin101 sent1 after1"
    )


def test_only_a_thread_of_this_queue_defers_to_its_newest_batch(exe: Path) -> None:
    # the graphics side's objects wait for no batch, one still open least of all: it would keep the memory they give back
    assert run(exe, "s", "r1", "d", "h", "d") == "begin101 0 10 1"


def test_the_wait_is_for_the_batches_sent(exe: Path) -> None:
    assert run(exe, "s", "w", "r1", "w", "f", "r1", "w") == "begin101 sent1 begin102 wait1"
