"""The drains of runtime/gfx/vk/device/vk_backend.c (held_wait, drain_left, replay_drain), cut from the source, against
a submission held for the other queue's next one (nvn_qorder.c), with the replay thread's steps played by the waits:

- a pool finalized between the two queues' submits waits for what is queued before the held work and leaves that whole:
  it let its waits go, and a split-screen view drew one frame with the other player's trees (#1535, #986).
- nvnQueueFinish takes the held work too: the submit it waits for may come only after it returns.
- a held submission that has its work by then is waited for like any other.
- the replay thread says which submission it waits for while it does, and no longer than that.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_backend_held_drain.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_backend.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int ready; } Held;
typedef int PlatMutex, PlatCond;
enum { DR_POOL_FINI, DR_PROG_RELEASE, DR_FINISH, DR_WRITE_TEXELS, DR_CHECK, DR_N };
static PlatMutex rl;
static PlatCond rcv;
static int rq_n, r_busy, forced, waits, wakes, scene;
static uint64_t dr_calls[DR_N], dr_tcalls[DR_N], r_presents_queued, now;
static Held held;
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; wakes++; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m);
static void plat_cond_wait_ns(PlatCond *c, PlatMutex *m, uint64_t ns);
static uint64_t kern_now_ns(void) { return now; }
static uint64_t perf_begin(void) { return 0; }
static void wait_counted(int why, uint64_t t0) { (void)why, (void)t0; }
static int core_away_unlocked(void) { return 0; }
static void core_back_unlocked(int *away) { (void)away; }
static void simtrace(const char *k, uint64_t a, int b, uint64_t c) { (void)k, (void)a, (void)b, (void)c; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
static int gfx_replay_async(void) { return 1; }
static int gfx_held_force(void) {   // the front end fills what is held, its waits broken
    int n = held.ready ? 0 : 5;
    forced++, held.ready = 1;
    return n;
}
#include "held.inc"
#include "drain.inc"

// What the replay thread does while a drain waits: a submission before the held one ends, it comes to the held one
// (scene 1: whose work arrives meanwhile) and ends it too.
static void plat_cond_wait(PlatCond *c, PlatMutex *m) {
    (void)c, (void)m;
    if (++waits > 9) exit(9);   // a drain that never ends
    if (rq_n) rq_n--, r_held = held.ready ? NULL : &held;
    else if (held.ready) r_held = NULL, r_busy = 0;
    if (scene == 1) held.ready = 1;
}
static int seen;   // held_wait's wait: what a drain sees then
static void plat_cond_wait_ns(PlatCond *c, PlatMutex *m, uint64_t ns) {
    (void)c, (void)m;
    seen |= r_held == &held && wakes ? 1 : 2;
    if (scene == 3) now += ns;   // nobody fills it: the limit
    else held.ready = 1;
}

int main(int argc, char **argv) {
    scene = atoi(argv[argc - 1]);
    if (scene < 2) {   // argv: why scene; a submission being replayed, the held one behind it
        r_busy = 1, rq_n = 1;
        replay_drain(atoi(argv[1]));
        printf("%d %d %d %d\n", forced, held.ready, rq_n + r_busy, (int)hd_drains);
    } else {
        held_wait(&held);
        printf("%d %d %d %d\n", forced, seen, r_held != NULL, (int)(now / 1000000));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "held.inc": srccut.between(SOURCE, "static uint64_t hd_items,", "// MKW_REPLAY_DELAY_US (a measurement"),
        "drain.inc": srccut.function(SOURCE, "static int drain_left(") + srccut.function(SOURCE, "static void replay_drain("),
    }
    return srccut.build(tmp_path_factory.mktemp("held"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def run(exe: Path, *args: int) -> list[int]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, f"exit {r.returncode}: a drain that never ended" if r.returncode == 9 else r.stderr
    return [int(x) for x in r.stdout.split()]


POOL_FINI, PROG_RELEASE, FINISH, WRITE_TEXELS, CHECK = range(5)


@pytest.mark.parametrize("why", [POOL_FINI, PROG_RELEASE, WRITE_TEXELS])
def test_a_drain_leaves_held_work_whole(exe: Path, why: int) -> None:
    # not forced, still without its work, still in the replay's hands; no wait let go
    assert run(exe, why, 0) == [0, 0, 1, 0]


@pytest.mark.parametrize("why", [FINISH, CHECK])
def test_a_finish_takes_the_held_work(exe: Path, why: int) -> None:
    assert run(exe, why, 0) == [1, 1, 0, 5]


def test_held_work_that_arrived_is_waited_for(exe: Path) -> None:
    assert run(exe, POOL_FINI, 1) == [0, 1, 0, 0]


def test_the_replay_names_the_submission_it_waits_for(exe: Path) -> None:
    assert run(exe, 2) == [0, 1, 0, 0]  # named while it waits, and woken drains can see it; not after
    assert run(exe, 3) == [1, 1, 0, 50]  # without its work for MKW_QUEUE_HOLD_MS: let go by the replay itself
