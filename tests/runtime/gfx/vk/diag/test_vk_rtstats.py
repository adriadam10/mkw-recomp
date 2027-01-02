"""The checking threads of runtime/gfx/vk/diag/vk_rtstats.c (MKW_RTSTATS), cut from the source with threads that run
when joined, so the order is fixed:

- vk_rtstats_shutdown wakes the workers, which scan every queued copy and then return, and joins them: no scan is
  left for after the readback allocator is freed (baac6d12: the workers were detached and waited for ever, and the
  shutdown freed the allocator under them); then MKW_RTSTATS can start again.

Not here: the targets left out of a pass (b0c76b69: the feedback loop ones and a split's), which read the replay's
recording state (VkExec).

Usage: uv run pytest tests/runtime/gfx/vk/diag/test_vk_rtstats.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/diag/vk_rtstats.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"
#pragma GCC diagnostic ignored "-Wunused-variable"

// platform: one thread; a worker runs when it is joined, and a wait with nothing to wake it would wait for ever
typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
typedef struct PlatThread { void (*fn)(void *); void *arg; } PlatThread;
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_signal(PlatCond *c) { (void)c; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) {
    (void)c, (void)m;
    printf("waits for ever\n");
    exit(0);
}
static int spawned;
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *name) {
    (void)name;
    PlatThread *t = malloc(sizeof *t);
    t->fn = fn, t->arg = arg, spawned++;
    return t;
}
static void plat_thread_join(PlatThread *t) { t->fn(t->arg), free(t); }
static int64_t plat_add64(volatile int64_t *p, int64_t v) { return *p += v; }
static void rt_log(const char *f, ...) { (void)f; }

// the readback buffers: a scan or a free after the allocator is gone is the bug
typedef int VkBuffer, VmaAllocation, VmaAllocator;
typedef struct Fmt Fmt;
#define VK_WHOLE_SIZE (~0ull)
#define VK_RTSTATS_RULES 3
static int vma_gone, scans, late;
static VmaAllocator dvma(void) { return 1; }
static void vmaInvalidateAllocation(VmaAllocator v, VmaAllocation a, uint64_t o, uint64_t n) { (void)v, (void)a, (void)o, (void)n; }
static void vmaDestroyBuffer(VmaAllocator v, VkBuffer b, VmaAllocation a) { (void)v, (void)b, (void)a; late += vma_gone; }

#include "state.inc"
static void scan(const Job *j) { (void)j; scans++, late += vma_gone; }
#include "threads.inc"

int main(int argc, char **argv) {
    vk_rtstats_every(60);
    int on = vk_rtstats_on;
    int n = atoi(argv[1]);
    for (int i = 0; i < n; i++) {
        Job *j = calloc(1, sizeof *j);
        pending++;
        job_ready(j);
    }
    vk_rtstats_shutdown();
    vma_gone = 1;   // the shutdown's caller frees the readback allocator
    printf("%d %d %d %lld %d %d\n", on, spawned, scans, (long long)pending, late, vk_rtstats_on);
    vk_rtstats_every(60);
    printf("%d %d\n", vk_rtstats_on, spawned);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "#define RTSTATS_CAP", "static uint64_t mix(")
    threads = "".join(
        srccut.function(SOURCE, head)
        for head in (
            "static void worker(",
            "static void job_ready(",
            "void vk_rtstats_every(",
            "void vk_rtstats_shutdown(",
        )
    )
    return srccut.build(tmp_path_factory.mktemp("rtstats"), HARNESS, {"state.inc": state, "threads.inc": threads})


@pytest.mark.parametrize("jobs", [0, 1, 5])
def test_the_shutdown_scans_every_queued_copy_and_joins_the_workers(exe: Path, jobs: int) -> None:
    out = srccut.output(exe, str(jobs))
    # on, 3 workers, every job scanned before the allocator goes, none after; off; then on again with 3 new workers
    assert out.splitlines() == [f"1 3 {jobs} 0 0 0", "1 6"]  # baac6d12
