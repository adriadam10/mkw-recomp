"""Linux GPU clocks at shutdown (runtime/gfx/vk/device/vk_pstate.c), with a fake pstate operation and a real thread.
A queued frame and an adaptive worker waking at its tick cannot take back the clock after the final release.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_pstate_shutdown.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/device/vk_pstate.c"
pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux pstate worker with pthreads")

HARNESS = r"""
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "adapt.inc"
typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
typedef pthread_t PlatThread;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
#define plat_mutex_lock pthread_mutex_lock
#define plat_mutex_unlock pthread_mutex_unlock
#define plat_cond_signal pthread_cond_signal
#define rt_log(...) ((void)0)
static int operation(void *ctx, uint32_t op, uint32_t state, uint32_t *out) {
    printf("%u ", state);
    return 0;
}
static int selected;
#define RT_KNOB_ON(mode) ((mode) == selected)
static struct { char dir[300]; unsigned frames; } P;
static void power_check(void) {}
static pthread_barrier_t ready;
static uint64_t now;
static uint64_t kern_now_ns(void) { return now; }
static uint64_t perf_fence_total(void) { return now / 4; }
static int plat_cond_wait_ns(PlatCond *c, PlatMutex *m, uint64_t ns) {
    // Two looks at high GPU load, then a real sleep. Shutdown arrives at the next tick's deadline.
    now += ns;
    if (now <= ADAPT_UP_LOOKS * ADAPT_LOOK_TICKS * ADAPT_TICK_NS) return 0;
    pthread_barrier_wait(&ready);
    pthread_cond_wait(c, m);
    return 0;
}
static void plat_thread_join(PlatThread *t) { assert(!pthread_join(*t, NULL)); puts("joined"); }
#include "pstate.inc"
static void *run(void *arg) { adapt_worker(arg); return NULL; }
int main(int argc, char **argv) {
    S.op = operation;
    S.ctx = &S;
    if (!strcmp(argv[1], "adaptive")) {
        PlatThread thread;
        S.mode = MODE_ADAPT;
        S.set = PSTATE_STANDARD;
        clock_thread = &thread;
        assert(!pthread_barrier_init(&ready, NULL, 2));
        assert(!pthread_create(clock_thread, NULL, run, NULL));
        pthread_barrier_wait(&ready);
        vk_pstate_shutdown();
        pthread_barrier_destroy(&ready);
    } else {
        selected = !strcmp(argv[1], "ab2") ? 4 : !strcmp(argv[1], "ab3") ? 5 : 2;
        S.mode = -selected;
        vk_pstate_frame();
        vk_pstate_shutdown();
        vk_pstate_frame();
    }
    vk_pstate_shutdown();   // already released
    assert(!S.ctx && !clock_thread && S.set == PSTATE_NONE);
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "adapt.inc": SOURCE.with_name("vk_pstate_adapt.h").read_text(encoding="utf-8"),
        "pstate.inc": srccut.between(SOURCE, "enum { PSTATE_NONE", "// The render node")
        + "".join(srccut.function(SOURCE, f"static void {f}(") for f in ("apply", "adapt_worker"))
        + "".join(srccut.function(SOURCE, f"void vk_pstate_{f}(") for f in ("frame", "shutdown")),
    }
    return srccut.build(tmp_path_factory.mktemp("pstate"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror", "-pthread"))


@pytest.mark.parametrize(("mode", "expected"), [("ab", "4 0"), ("ab2", "4 0"), ("ab3", "4 0"), ("adaptive", "4 0 joined")])
def test_release_is_last(exe: Path, mode: str, expected: str) -> None:
    r = srccut.run(exe, mode)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == expected
