"""The woven output's order between Vulkan and Direct3D (runtime/gfx/nvn/host/gfx_leia.c gfx_leia_submit), cut from the
source with both queues stood in:

- a frame: the pictures' submission signals `ready`, the weave is queued after it, the woven picture's waits for `done`
- a wait is queued only for what the other side has accepted: no weave after a submission that failed, no submission after
  a weave that Direct3D did not take, and the next picture is flat
- the third failure is the last: the weaver is not made again

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_leia.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_leia.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkResult;
typedef void *VkCommandBuffer, *VkImage, *VkSemaphore, *VkQueue, *VkFence;
typedef uint64_t VkPipelineStageFlags2;
enum { VK_SUCCESS = 0, VK_ERROR_DEVICE_LOST = -4, VK_ERROR_UNKNOWN = -13 };
enum { VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO, VK_STRUCTURE_TYPE_SUBMIT_INFO_2, VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO };
enum { VK_PIPELINE_STAGE_2_TRANSFER_BIT, VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT };
#define VK_NULL_HANDLE NULL
typedef struct { int sType; VkCommandBuffer commandBuffer; } VkCommandBufferSubmitInfo;
typedef struct { int sType; VkSemaphore semaphore; uint64_t value; VkPipelineStageFlags2 stageMask; } VkSemaphoreSubmitInfo;
typedef struct {
    int sType;
    uint32_t waitSemaphoreInfoCount;
    const VkSemaphoreSubmitInfo *pWaitSemaphoreInfos;
    uint32_t commandBufferInfoCount;
    const VkCommandBufferSubmitInfo *pCommandBufferInfos;
    uint32_t signalSemaphoreInfoCount;
    const VkSemaphoreSubmitInfo *pSignalSemaphoreInfos;
} VkSubmitInfo2;
typedef struct { VkQueue queue; unsigned slot; VkCommandBuffer compose; VkImage dst; VkSemaphore acquired, done; VkFence fence; } GfxLeiaSubmit;
enum { SLOTS = 2, CLOSING = 4, LEIA_FAIL_RUNTIME = 1 };
#define RETRY_NS 4000000000ull
static struct {
    int state, failed, fails, breaks;
    char err[600];
    uint64_t retry, value, frames;
    VkSemaphore sem;
    VkCommandBuffer cb[SLOTS];
} G;
static int fence, submits, bad_submit, weave_says = 1;
static uint64_t accepted;   // the fence's value once the submissions accepted so far are done
static void rt_log(const char *f, ...) { (void)f; }
static uint64_t plat_now_ns(void) { return 5; }
static void vk_queue_lock(void) {}
static void vk_queue_unlock(void) {}
static int record_copy(VkCommandBuffer cb, VkImage dst) { return cb && dst; }
static void leia_submitted(VkQueue q) { (void)q; }
static void detach(void) { printf("detach "); }
static void work(int s) { G.state = s; }
static int refuse(int why, const char *text) { return (void)text, G.failed = why, 0; }
static VkResult vkQueueSubmit2(VkQueue q, int n, const VkSubmitInfo2 *s, VkFence f) {
    (void)q, (void)n, (void)f;
    if (++submits == bad_submit) { printf("refused "); return VK_ERROR_DEVICE_LOST; }
    for (uint32_t i = 0; i < s->waitSemaphoreInfoCount; i++)
        if (s->pWaitSemaphoreInfos[i].semaphore == &fence && s->pWaitSemaphoreInfos[i].value > accepted) printf("STUCK ");
    for (uint32_t i = 0; i < s->signalSemaphoreInfoCount; i++)
        if (s->pSignalSemaphoreInfos[i].semaphore == &fence) accepted = s->pSignalSemaphoreInfos[i].value;
    printf("submit ");
    return VK_SUCCESS;
}
static int leia_weave(uint64_t ready, uint64_t done) {
    printf(ready > accepted ? "STUCK " : "weave ");
    if (weave_says >= 0) accepted = done;
    return weave_says;
}

#include "leia.inc"

int main(int argc, char **argv) {   // which submission fails (0 none), what the weave of the second frame says, frames
    bad_submit = atoi(argv[1]);
    int x[4], frames = argc > 3 ? atoi(argv[3]) : 2;
    G.sem = &fence, G.cb[0] = &x[0], G.cb[1] = &x[1];
    for (unsigned i = 0; i < (unsigned)frames; i++) {
        if (i == 1) weave_says = atoi(argv[2]);
        VkResult r = gfx_leia_submit(&(GfxLeiaSubmit){NULL, i, &x[2], &x[3], NULL, NULL, NULL});
        printf("%s\n", r != VK_SUCCESS ? "error" : "shown");
        if (G.state == CLOSING && frames == 2) break;
        if (G.state == CLOSING) G.state = 0, G.value = accepted = 0;   // made anew
    }
    printf("%s %s\n", G.state == CLOSING ? "flat" : "on", G.retry == UINT64_MAX && G.failed ? "for good" : "again");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("static VkSemaphoreSubmitInfo sem_at(", "static VkResult broken(", "VkResult gfx_leia_submit(")
    cut = "\n".join(srccut.function(SOURCE, h) for h in heads)
    return srccut.build(tmp_path_factory.mktemp("leia"), HARNESS, {"leia.inc": cut})


FRAME = "submit weave submit shown"


@pytest.mark.parametrize(
    ("bad", "weave", "says"),
    [
        ("0", "1", [FRAME, FRAME, "on again"]),
        ("0", "0", [FRAME, FRAME, "on again"]),  # the runtime failed, Direct3D's queue goes on
        ("3", "1", [FRAME, "refused detach error", "flat again"]),
        ("4", "1", [FRAME, "submit weave refused detach error", "flat again"]),
        ("0", "-1", [FRAME, "submit weave detach error", "flat again"]),
    ],
)
def test_no_wait_without_its_signal(exe: Path, bad: str, weave: str, says: list[str]) -> None:
    r = srccut.run(exe, bad, weave)
    assert (r.returncode, r.stdout.splitlines()) == (0, says), r.stderr


def test_three_failures_are_enough(exe: Path) -> None:
    assert srccut.run(exe, "0", "-1", "3").stdout.splitlines()[-1] == "on again"  # two of them
    assert srccut.run(exe, "0", "-1", "4").stdout.splitlines()[-1] == "on for good"
