"""The chunk threads' priority (runtime/gfx/vk/exec/vk_exec_par.c worker_main, vk_exec_par_priority), cut from the real
source with a made-up job queue: a thread takes the priority asked for at its next job, before its chunks, and only when
it changed.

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
enum { PLAT_PRIO_NORMAL = 0, PLAT_PRIO_HIGHEST = 2 };
static struct { int lock, work; uint32_t gen; int subs, threads, threads_now; } P = {.threads = 2, .threads_now = 2};
static void plat_mutex_lock(int *l) { (void)l; }
static void plat_mutex_unlock(int *l) { (void)l; }
static void plat_cond_wait(int *c, int *l) { (void)c, (void)l, P.gen++; }
static void plat_thread_affinity(void *t, uint64_t m) { (void)t, (void)m; }
static void plat_thread_priority(int prio) { printf("priority %d\n", prio); }
void vk_exec_par_priority(int prio);
static void take_chunks(int t, uint32_t gen) {
    printf("thread %d job %u\n", t, gen);
    if (gen == 1) vk_exec_par_priority(PLAT_PRIO_HIGHEST);
    if (gen == 3) vk_exec_par_priority(PLAT_PRIO_NORMAL);
    if (gen == 4) exit(0);
}
#include "place.inc"
#include "worker.inc"
int main(void) { worker_main((void *)(intptr_t)1); }
"""


def test_priority_taken_at_the_next_job_and_only_when_it_changes(tmp_path):
    cuts = {
        "place.inc": srccut.between(SOURCE, "static uint64_t place_mask[", "int vk_exec_par_threads(void)"),
        "worker.inc": srccut.function(SOURCE, "static void worker_main("),
    }
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == [
        "thread 1 job 1", "priority 2", "thread 1 job 2", "thread 1 job 3", "priority 0", "thread 1 job 4",
    ]  # fmt: skip
