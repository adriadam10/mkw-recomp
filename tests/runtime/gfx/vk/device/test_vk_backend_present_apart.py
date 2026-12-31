"""MKW_PRESENT_READY's wait holds only its own picture (runtime/gfx/vk/device/vk_backend.c), cut from the source with the
flip thread real and the GPU's fence and the swapchain fake:

Why: waited on the present thread, a picture whose GPU work was late left the next frame's job untaken, and the replay's
submissions wait for that job (vk_present_drain): over 1 ms in 6.5 % of a race's frames against 1.0 % (pready1). With two
images past the surface's minimum the present thread hands the picture over and has room for the next blit at once; each
picture still goes out after its own GPU work, in order and spaced.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_backend_present_apart.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_backend.c"
RULE = ROOT / "runtime/gfx/vk/device/vk_present_ready.h"

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the harness uses pthreads")

HARNESS = r"""
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "vk_present_ready.h"
typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
#define plat_mutex_lock pthread_mutex_lock
#define plat_mutex_unlock pthread_mutex_unlock
#define plat_cond_wait pthread_cond_wait
#define plat_cond_broadcast pthread_cond_broadcast
#define RT_KNOB_ON(v) (v)
#define RT_TRACE_PRESENT 1
#define rt_log(...) ((void)0)
#define rt_fatal(...) abort()
static int rt_trace;
static uint64_t kern_now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}
static void plat_sleep_until_ns(uint64_t at) { while (kern_now_ns() < at) usleep(50); }
static void *enter(void *p) { ((void (*)(void *))p)(NULL); return NULL; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, int prio) {
    (void)arg, (void)name, (void)prio;
    pthread_t t;
    return !pthread_create(&t, NULL, enter, (void *)fn);
}
static int spare, thread_on = 1;
static int rt_knob(const char *n, const char *d) { (void)d; return strcmp(n, "FG_FLIP_THREAD") ? 1 : thread_on; }
static const char *cfg_get(const char *n) { (void)n; return NULL; }
static const char *gfx_window_present_mode(void) { return "immediate"; }
static int vk_present_ahead_max(void) { return spare; }
static double vk_present_refresh_hz(void) { return 0; }
static uint64_t vk_present_flip_time(uint64_t t) { (void)t; return 0; }
static void vk_frame_thread(void) {}
static uint64_t gpu_end[4];   // by timeline value
static uint64_t vk_sync_fence_done(void) {
    uint64_t v = 0;
    while (v + 1 < 4 && kern_now_ns() >= gpu_end[v + 1]) v++;
    return v;
}
static uint64_t vk_sync_done_at(uint64_t v) { return vk_sync_fence_done() < v ? 0 : gpu_end[v]; }
static void vk_sync_fence_wait(uint64_t v, uint64_t ns) { (void)ns; while (vk_sync_fence_done() < v) usleep(50); }
static uint64_t flip_at[4];
static int n_flips;
static uint64_t flip(uint64_t id) {
    flip_at[n_flips] = kern_now_ns();
    __atomic_fetch_add(&n_flips, 1, __ATOMIC_SEQ_CST);
    return id;
}
static uint64_t vk_present_flip(void) { return flip(0); }
static uint64_t vk_present_flip_id(uint64_t id) { return flip(id); }
static uint64_t vk_rfx_oob_present_start(uint64_t f) { return f; }
static void vk_rfx_oob_present_end(uint64_t f) { (void)f; }
static uint64_t vk_rfx_present_start(uint64_t f) { return f; }
static void vk_rfx_present_end(uint64_t f) { (void)f; }
static uint64_t vk_present_game_id(uint64_t f) { return f; }
static void vk_al_present(uint64_t f) { (void)f; }
static void vk_lat_flip(uint64_t s, int a, int b, uint64_t id) { (void)s, (void)a, (void)b, (void)id; }
static int late;   // pictures whose GPU work was not done at their slot
static void frame_jit_slack(uint64_t at, int64_t s) { (void)at, late += s < 0; }
#include "flips.inc"

#define MS 1000000ull
int main(int argc, char **argv) {
    (void)argc;
    spare = present_spare_images((uint32_t)atoi(argv[1]), atoi(argv[2]));
    thread_on = atoi(argv[3]);
    int apart = present_ready_apart();
    printf("spare %d apart %d\n", spare, apart);
    if (!apart) return 0;
    uint64_t t0 = kern_now_ns();
    gpu_end[1] = t0 + 120 * MS, gpu_end[2] = t0 + 125 * MS, gpu_end[3] = ~0ull;
    // frame 1: slot at 10 ms, its GPU work ends at 120; frame 2: slot at 50 ms, ends at 125
    flips_queue((FlipJob){.nf = 1, .ready = 1, .first = t0 + 10 * MS, .slot = t0 + 10 * MS, .frame = 1, .value = 1});
    flips_wait_room(1);
    printf("room at once %d\n", kern_now_ns() - t0 < 60 * MS && !__atomic_load_n(&n_flips, __ATOMIC_SEQ_CST));
    flips_queue((FlipJob){.nf = 1, .ready = 1, .first = t0 + 50 * MS, .slot = t0 + 50 * MS, .frame = 2, .value = 2});
    flips_wait_room(1);   // two pictures wait: the third has no image until the first went out
    printf("third waits for the first %d\n", __atomic_load_n(&n_flips, __ATOMIC_SEQ_CST) == 1);
    flips_wait_room(0);
    printf("after the gpu %d\n", n_flips == 2 && flip_at[0] >= gpu_end[1] && flip_at[1] >= gpu_end[2]);
    // the 40 ms between the slots less 1/16
    printf("spaced %d\n", flip_at[1] - flip_at[0] >= 37 * MS);
    printf("late %d\n", late);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    start = text.index("static int64_t ready_slack(uint64_t at, uint64_t value)")
    end = text.index("static int fl_pending(void)")
    tmp = tmp_path_factory.mktemp("apart")
    return srccut.build(
        tmp,
        HARNESS,
        {"flips.inc": text[start:end], RULE.name: RULE.read_text(encoding="utf-8")},
        flags=("-std=gnu11", "-pthread"),
    )


def run(exe: Path, *args: int) -> list[str]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_a_late_picture_leaves_room_for_the_next_blit(exe: Path) -> None:
    assert run(exe, 0, 1, 1) == [
        "spare 2 apart 1",
        "room at once 1",
        "third waits for the first 1",
        "after the gpu 1",
        "spaced 1",
        "late 2",
    ]


@pytest.mark.parametrize(
    ("fg", "held", "thread", "want"),
    [(0, 0, 1, "spare 1 apart 0"), (0, 1, 0, "spare 2 apart 0"), (4, 0, 0, "spare 4 apart 0")],
)
def test_without_a_spare_image_or_the_thread_it_waits_as_before(
    exe: Path, fg: int, held: int, thread: int, want: str
) -> None:
    assert run(exe, fg, held, thread) == [want]
