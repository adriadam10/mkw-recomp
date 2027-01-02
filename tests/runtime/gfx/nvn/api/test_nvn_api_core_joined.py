"""Which fence carries the ops of a submission held for another queue's event (nvnQueueSubmitCommands in runtime/gfx/nvn/api/
nvn_api_core.c, cut from the source): every one of the episode is said to run in the stream of the one that opened it
(mem_early_joined), for what the game reads of it is published under that fence.

The result of nvn_qorder_submit went through `&&`, so the 2 that says "it opens an episode" came out as 1, every stream was
fence 0, and the race waited for the whole frame of the GPU each time it read its depth ranges: 6.9 ms a frame on a GTX
1050 Ti, with the dispatches that write them brought forward or not (i1b, 02/01/2027).

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_api_core_joined.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = srccut.ROOT / "runtime/gfx/nvn/api/nvn_api_core.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
static uint64_t fence = 9;
static uint64_t submit(const uint64_t *h, int n) { (void)h, (void)n; return ++fence; }
static uint64_t submit_held(void **slot) { *slot = NULL; return ++fence; }
typedef struct { uint64_t (*submit)(const uint64_t *, int), (*submit_held)(void **); } GfxBackend;
static const GfxBackend be = {submit, submit_held};
static const GfxBackend *gfx_backend(void) { return &be; }
// what nvn_qorder.c answers: 0 goes as it is, 2 opens an episode, 1 is held behind it; '!' is held and closes it
static int nvn_qorder_submit(const void *q, const uint64_t *hs, int n, void **fe) {
    (void)hs, (void)n;
    char w = *(const char *)q;
    *fe = w == '2' || w == '1' ? (void *)q : NULL;
    return w == '!' ? 1 : w - '0';
}
static void nvn_qorder_attach(void *fe, void *slot) { (void)fe, (void)slot; }
static void mem_early_joined(uint64_t f, uint64_t stream) { printf("%d in %d; ", (int)f, (int)stream); }
#define simtrace(...) (void)0
static void one(const char *q) {
    const uint64_t *hs = NULL;
    int n = 1, held = 0;
    uint64_t f;
#include "submit.inc"
    (void)f;
}
int main(int argc, char **argv) {
    (void)argc;
    for (const char *q = argv[1]; *q; q++) one(q);
    return 0;
}
"""


def test_each_held_submission_is_in_the_stream_of_the_one_that_opened_it(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "        void *fe = NULL;", "        if (mem_early_on()) nvn_walk_post(after_queued")
    exe = srccut.build(tmp_path, HARNESS, {"submit.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    # the race's frame: the compute queue's waits, the graphics queue's lets it go; then two of their own
    assert srccut.output(exe, "2!002!").split("; ")[:4] == ["10 in 10", "11 in 10", "14 in 14", "15 in 14"]
    assert srccut.output(exe, "21!").split("; ")[:3] == ["10 in 10", "11 in 10", "12 in 10"]
