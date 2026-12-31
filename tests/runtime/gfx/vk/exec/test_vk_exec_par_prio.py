"""The chunk threads' priority (runtime/gfx/vk/exec/vk_exec_par.c worker_main), cut from the real source with a made-up
job queue: a thread asks for the one of the frame's threads (vk_place.c vk_frame_thread) at each job, before its chunks.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par_prio.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define MAX_THREADS 16
static struct { int lock, work; uint32_t gen; int subs, threads, threads_now; } P = {.threads = 2, .threads_now = 2};
static void plat_mutex_lock(int *l) { (void)l; }
static void plat_mutex_unlock(int *l) { (void)l; }
static void plat_cond_wait(int *c, int *l) { (void)c, (void)l, P.gen++; }
static void plat_thread_affinity(void *t, uint64_t m) { (void)t, (void)m; }
static void vk_frame_thread(void) { puts("priority"); }
static void take_chunks(int t, uint32_t gen) {
    printf("thread %d job %u\n", t, gen);
    if (gen == 2) exit(0);
}
#include "place.inc"
#include "worker.inc"
int main(void) { worker_main((void *)(intptr_t)1); }
"""


def test_priority_asked_for_before_the_chunks_of_each_job(tmp_path):
    cuts = {
        "place.inc": srccut.between(SOURCE, "static uint64_t place_mask[", "int vk_exec_par_threads(void)"),
        "worker.inc": srccut.function(SOURCE, "static void worker_main("),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["priority", "thread 1 job 1", "priority", "thread 1 job 2"]
