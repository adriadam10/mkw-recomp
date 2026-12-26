"""A chunk thread late from a finished job (runtime/gfx/vk/exec/vk_exec_par.c take_chunks), cut from the real source with
chunk_wait: it takes nothing of the next job, and leaves every chunk of it to be taken. It added to P.next
first and compared the job after, so the index it got was lost: nobody recorded that chunk, and send_ready waited for it
for good (95aafb75, 04/12/2026, a capture's replay with no end after 240 s).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par_late.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int PlatMutex, PlatCond;
static struct {
    uint64_t next, t_job, ch0_rdy_ns;
    uint32_t gen;
    int avail, walking, nch, reverse, norder, order[8], ready[8];
    PlatMutex lock;
    PlatCond work, finished;
} P;
static int place_active;
static void plat_mutex_lock(PlatMutex *m) { ++*m; }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { (void)c, (void)m; printf("stuck"); exit(0); }
static uint64_t kern_now_ns(void) { return 1; }
static void send_ready(int wait) { (void)wait; }
static void take_chunks(int t, uint32_t gen);
static int late_at = -1;   // a thread of the first job wakes once this chunk of the second is recorded
static void chunk_record(int k, int t, int again) {
    (void)again;
    printf("%d:%d ", t, k);
    if (P.gen == 2 && k == late_at) late_at = -1, take_chunks(3, 1);
}
#include "take.c"
static void job(int chunks) {   // what job_start leaves, and every chunk handed out
    P.nch = chunks, P.avail = 0;
    for (int k = 0; k < chunks; k++) P.ready[k] = 0;
    uint32_t gen = ++P.gen;
    P.next = (uint64_t)gen << 32;
    P.avail = chunks;
}

int main(int argc, char **argv) {
    (void)argc;
    job(2);
    take_chunks(1, 1);
    printf("| ");
    job(4);
    late_at = atoi(argv[1]);
    if (late_at < 0) take_chunks(3, 1);   // before any thread of the new job
    take_chunks(1, 2);
    int missing = 0;
    for (int k = 0; k < P.nch; k++) missing += !P.ready[k];
    printf("| missing %d\n", missing);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int chunk_wait(") + srccut.function(SOURCE, "static void take_chunks(")
    return srccut.build(tmp_path_factory.mktemp("par_late"), HARNESS, {"take.c": cut})


@pytest.mark.parametrize("late_at", [-1, 0, 2, 3])
def test_a_late_thread_takes_nothing_of_the_next_job(exe: Path, late_at: int) -> None:
    r = srccut.run(exe, str(late_at))
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "1:0 1:1 | 1:0 1:1 1:2 1:3 | missing 0"
