"""Command buffers whose recording runs out of memory (runtime/gfx/vk/device/vk_sync.c vk_cb_begin, vk_cb_end, part_cbs)
and a replay chunk's (runtime/gfx/vk/exec/vk_exec_par.c send_ready), cut from the source with the driver's answers and the
recording scripted: memory is freed and the buffer begun once more, a chunk is recorded again on the replay thread, and one
that fails again is left out of the submission instead of sent half recorded, with the others in their order.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_sync_cb.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_sync.c"
CHUNKS = ROOT / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int VkResult;
typedef struct Cb { int id, broken; } *VkCommandBuffer;
typedef struct { int sType, flags; } VkCommandBufferBeginInfo;
typedef struct { int sType; VkCommandBuffer commandBuffer; } VkCommandBufferSubmitInfo;
enum { VK_SUCCESS, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, VK_COMMAND_BUFFER_RESET_RELEASE_RESOURCES_BIT = 1,
       VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO = 0, VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT = 1,
       VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO = 0 };
#define VK_NULL_HANDLE NULL
static int fails, freed;   // begins the driver still fails; times memory was freed
static VkResult vkBeginCommandBuffer(VkCommandBuffer cb, const VkCommandBufferBeginInfo *bi) {
    (void)bi;
    cb->broken = fails > 0 && fails--;
    return cb->broken ? VK_ERROR_OUT_OF_DEVICE_MEMORY : VK_SUCCESS;
}
static VkResult vkEndCommandBuffer(VkCommandBuffer cb) { return cb->broken ? VK_ERROR_OUT_OF_DEVICE_MEMORY : VK_SUCCESS; }
static void vkResetCommandBuffer(VkCommandBuffer cb, int f) { (void)cb, (void)f; }
static void vk_mem_relieve_back(uint64_t n, const char *what) { (void)n, (void)what, freed++; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static const char *cfg_get(const char *k) { return getenv(k); }
static int plat_inc32(volatile int32_t *p) { return ++*p; }
#include "cb.inc"

// ---- the chunks
typedef struct { uint64_t fence; void (*fn)(void *); void *arg; } Ent;
typedef struct { int bad, counters; uint64_t drops, op0; struct { int n; Ent *e; } done; VkCommandBuffer cb; const void *ho; } Chunk;
static struct { int sent, avail, nch, lock, finished, n_again, drops_early; int ready[8]; uint64_t part[8]; Chunk ch[8];
                struct { int nfbl, dopt_img; VkCommandBuffer cb; } *ex; uint64_t first_ns, t_job; } P;
static int again_fails;   // the chunk whose second recording fails too
#define MAX_CHUNKS 8
#define CPUCTR_REPLAY 0
#define CPUCTR_WAIT 0
static uint64_t kern_now_ns(void) { return 0; }
static void plat_mutex_lock(int *m) { (void)m; }
static void plat_mutex_unlock(int *m) { (void)m; }
static void plat_cond_wait(int *c, int *m) { (void)c, (void)m; }
static void cpuctr_add(int a, int b, uint64_t n) { (void)a, (void)b, (void)n; }
static int vk_usnap_regions(void) { return 0; }
static int wrong_hits(const Chunk *c) { (void)c; return 0; }
static void chunk_record(int k, int t, int again) { (void)t; P.ch[k].bad = again && k == again_fails; printf("again %d ", k); }
static void vk_exec_frame_add(const int *c) { (void)c; }
static void vk_completion_ent(Ent e) { (void)e; }
#define vk_exec_barrier(x) (void)(x)
#define vk_exec_barrier_whole(x) (void)(x)
#define vk_exec_pass_end(x) (void)(x)
static void vk_sync_split_cover(uint64_t ops) { (void)ops; }
static uint64_t vk_sync_part_next(void) { return 1; }
static VkCommandBuffer vk_sync_split_with(const VkCommandBuffer *cb, int n) {
    for (int i = 0; i < n; i++) printf("sent %d ", cb[i]->id);
    return NULL;
}
#include "par.inc"

int main(int argc, char **argv) {
    struct Cb cb[6];
    for (int i = 0; i < 6; i++) cb[i] = (struct Cb){i, 0};
    if (!strcmp(argv[1], "begin")) {
        fails = atoi(argv[2]);
        int r = vk_cb_begin(&cb[0], "x", argc > 3);
        printf("%d freed %d end %d", r, freed, vk_cb_end(&cb[0], "x"));
    } else if (!strcmp(argv[1], "part")) {
        VkCommandBuffer extra[2] = {&cb[2], &cb[3]};
        VkCommandBufferSubmitInfo out[6];
        int no = atoi(argv[2]), n = part_cbs(out, no == 0 ? NULL : &cb[0], no == 1 ? NULL : &cb[1], extra, 2, no == 4 ? NULL : &cb[4],
                                             no == 5 ? NULL : &cb[5]);
        for (int i = 0; i < n; i++) printf("%d", out[i].commandBuffer->id);
    } else {
        static __typeof__(*P.ex) ex;
        P.ex = &ex, P.nch = P.avail = 4, again_fails = atoi(argv[2]);
        for (int k = 0; k < 4; k++) P.ready[k] = 1, P.ch[k].cb = &cb[k];
        P.ch[2].bad = 1;
        send_ready(1);
        printf("freed %d", freed);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("int vk_cb_fail_now(", "VkResult vk_cb_begin(", "int vk_cb_end(", "static int part_cbs(")
    cuts = {
        "cb.inc": "\n".join(srccut.function(SOURCE, h) for h in heads),
        "par.inc": srccut.function(CHUNKS, "static void chunk_failed(")
        + "\n"
        + srccut.function(CHUNKS, "static void send_ready(int wait) {"),
    }
    return srccut.build(tmp_path_factory.mktemp("vk_sync_cb"), HARNESS, cuts)


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("begin", "0", "relieve"), "0 freed 0 end 1"),
        (("begin", "1", "relieve"), "0 freed 1 end 1"),  # worked once memory was freed
        (("begin", "1"), "0 freed 0 end 1"),  # a caller that may not free: still a second try
        (("begin", "2", "relieve"), "-2 freed 1 end 0"),  # not to be submitted
        (("part", "-1"), "012345"),
        (("part", "0"), "12345"),
        (("part", "1"), "02345"),  # the part's own recording failed: the chunks after it still go
        (("part", "4"), "01235"),
        (("chunks", "-1"), "again 2 sent 0 sent 1 sent 2 sent 3 freed 1"),
        (("chunks", "2"), "again 2 sent 0 sent 1 sent 3 freed 1"),
    ],
)
def test_a_failed_recording_is_not_submitted(exe: Path, args: tuple[str, ...], says: str) -> None:
    assert srccut.run(exe, *args).stdout.strip() == says


def test_mkw_cb_fail_makes_every_nth_fail(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MKW_CB_FAIL", "1")
    assert srccut.run(exe, "begin", "0", "relieve").stdout == "0 freed 1 end 1"
