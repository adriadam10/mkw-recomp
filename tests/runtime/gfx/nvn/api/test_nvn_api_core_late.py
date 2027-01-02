"""The game's wait for the frame it presented last with the game a frame ahead of the GPU (MKW_FENCE_LATE, nvnSyncWait in
runtime/gfx/nvn/api/nvn_api_core.c, cut from the source with the back end stubbed to say what is waited for):

- it waits for the frame before, once the frame itself is recorded, and for what the game reads of it.
- a frame recorded with a pool that has no mirror in video memory is waited for itself: the GPU reads that pool where the
  game writes the next frame (148 of 879 players' logs have such pools).
- what the game is told is done with the GPU still at it is kept (mem_early_rel): an early read of its bytes waits for it.
- an older frame without mirrors does not count, nor does a wait for anything but the frame presented last.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_api_core_late.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/gfx/nvn/api/nvn_api_core.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[8]; } Cpu;
static uint64_t arg_x(const Cpu *c, int i) { return c->x[i]; }
static void *arg_p(const Cpu *c, int i) { return (void *)(uintptr_t)c->x[i]; }
static void ret_x(Cpu *c, uint64_t v) { c->x[0] = v; }
#define NVN_API(n) static void n(Cpu *c)
#define NVN_BLOCKING() (void)0
#define RT_TRACE_PERF 1
enum { NVN_SYNC_WAIT_RESULT_ALREADY_SIGNALED, NVN_SYNC_WAIT_RESULT_CONDITION_SATISFIED, NVN_SYNC_WAIT_RESULT_TIMEOUT_EXPIRED };
typedef struct { uint32_t magic; int fenced; uint64_t fence; } sync_t;
static int rt_trace;
static void rt_log(const char *f, ...) { (void)f; }
static int seqwatch_probe(void) { return 0; }
static int rt_ab(void) { return 0; }
static int rt_knob(const char *n, const char *d) { (void)n; return atoi(d); }
#define RT_KNOB_ON(m) (m)
static const char *rt_ahead(void) { return "1"; }
static uint64_t kern_now_ns(void) { return 0; }
static uint64_t present_fence[4];
static uint32_t present_at;
static uint64_t mem_early_rel;
static int mem_fence_late;

static uint64_t done, gap;
static uint64_t be_done(void) { return done; }
static int be_wait(uint64_t v, uint64_t ns) { (void)ns; printf("gpu %d ", (int)v); return 1; }
static int be_issued(uint64_t v, uint64_t ns) { (void)ns; printf("recorded %d ", (int)v); return 1; }
static uint64_t be_queued(void) { return 0; }
static void be_synced(uint64_t f) { printf("synced %d ", (int)f); }
static int be_reads(uint64_t f) { printf("reads %d ", (int)f); return 0; }
static uint64_t be_gap(void) { return gap; }
static void be_stamps(uint64_t before, uint64_t f) { printf("times %d-%d ", (int)before + 1, (int)f); }
typedef struct {
    uint64_t (*fence_done)(void);
    int (*fence_wait)(uint64_t, uint64_t), (*fence_wait_issued)(uint64_t, uint64_t);
    uint64_t (*fence_queued)(void);
    void (*cpu_synced)(uint64_t);
    int (*reads_synced)(uint64_t);
    void (*stamps_left)(uint64_t, uint64_t);
    uint64_t (*unmirrored)(void);
} GfxBackend;
static const GfxBackend be = {be_done, be_wait, be_issued, be_queued, be_synced, be_reads, be_stamps, be_gap};
static const GfxBackend *gfx_backend(void) { return &be; }
static int fence_early(const GfxBackend *b) { (void)b; return 0; }
static uint64_t fence_ahead(uint64_t f) { return f; }
static void poll_note(void) {}
static int poll_wait(uint64_t f) { (void)f; return 0; }
static void nvn_walk_join(uint64_t f) { (void)f; }
static void sync_wait_note(uint64_t f, uint64_t ns, uint64_t i) { (void)f, (void)ns, (void)i; }

#include "late.inc"
#include "reads.inc"
#include "wait.inc"

int main(int argc, char **argv) {   // the fence asked for, the GPU's, the newest submission with a pool without a mirror
    (void)argc;
    uint64_t at_present[] = {10, 20, 30};   // three frames presented; the last one's fences are 21 to 30
    for (int i = 0; i < 3; i++) present_fence[present_at++ % 4] = at_present[i];
    done = strtoull(argv[2], NULL, 10), gap = strtoull(argv[3], NULL, 10);
    sync_t s = {0, 1, strtoull(argv[1], NULL, 10)};
    Cpu c = {{(uintptr_t)&s, ~0ull}};
    nvnSyncWait(&c);
    printf("-> %d", (int)c.x[0]);
    if (mem_early_rel) printf(" told %d", (int)mem_early_rel);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "late.inc": srccut.between(SOURCE, "static uint64_t late_kept;", "// The wait for what the game reads of fence"),
        "reads.inc": srccut.function(SOURCE, "static void reads_synced("),
        "wait.inc": srccut.function(SOURCE, "static void frame_turn(") + srccut.function(SOURCE, "static void told_done(") + srccut.function(SOURCE, "NVN_API(nvnSyncWait)"),
    }
    return srccut.build(tmp_path_factory.mktemp("late"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("asked", "gpu", "gap", "does"),
    [
        (30, 15, 0, "recorded 30 gpu 20 reads 30 times 21-30 -> 1 told 30"),  # a frame late: its GPU times given as it goes on
        (30, 22, 0, "recorded 30 reads 30 times 21-30 -> 1 told 30"),  # the frame before is done: only the recording
        (30, 15, 27, "recorded 30 gpu 30 synced 30 -> 1"),  # a pool without a mirror in this frame
        (30, 22, 27, "recorded 30 gpu 30 synced 30 -> 1"),
        (30, 15, 20, "recorded 30 gpu 20 reads 30 times 21-30 -> 1 told 30"),  # in the frame before: that one is waited for
        (33, 15, 0, "gpu 33 synced 33 -> 1"),  # not presented yet: as always
        (30, 30, 27, "synced 30 -> 0"),  # done already
    ],
)
def test_what_a_wait_for_the_last_frame_waits_for(exe: Path, asked: int, gpu: int, gap: int, does: str) -> None:
    assert srccut.output(exe, str(asked), str(gpu), str(gap)) == does
