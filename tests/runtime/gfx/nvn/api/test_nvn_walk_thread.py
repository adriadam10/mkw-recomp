"""What a queued submit leaves for after, on a thread of its own (runtime/gfx/nvn/api/nvn_walk_thread.c,
MKW_SUBMIT_WALK_THREAD), the whole file built over pthreads:

- the submit goes on while its walk runs, with a copy of the handles, which the caller frees.
- the next submit, and a wait for that submission or a later one, find it done; a wait for an earlier one does not wait.
- with the switch off it runs on the thread that submits.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_walk_thread.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/api/nvn_walk_thread.c"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the harness stands on pthreads")

HARNESS = r"""
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

typedef pthread_mutex_t PlatMutex;
typedef pthread_cond_t PlatCond;
#define PLAT_MUTEX_INIT PTHREAD_MUTEX_INITIALIZER
#define PLAT_COND_INIT PTHREAD_COND_INITIALIZER
#define plat_mutex_lock pthread_mutex_lock
#define plat_mutex_unlock pthread_mutex_unlock
#define plat_cond_wait pthread_cond_wait
#define plat_cond_broadcast pthread_cond_broadcast
#define RT_KNOB_ON(m) ((m) == 1)
typedef void (*NvnWalkFn)(const uint64_t *h, int n, uint64_t fence);
static int knob;
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return knob; }
static void rt_fatal(const char *f, ...) { puts(f); exit(3); }
static void (*thread_fn)(void *);
static void *thread_main(void *a) { thread_fn(a); return NULL; }
static int plat_thread_spawn(void (*fn)(void *), void *a, const char *name, size_t stack) {
    pthread_t t;
    (void)name, (void)stack;
    thread_fn = fn;
    return !pthread_create(&t, NULL, thread_main, a);
}
#include "walk.inc"

static pthread_t poster;
static int go, sum, same;   // the walk goes on once go is set
static void walk(const uint64_t *h, int n, uint64_t fence) {
    while (!__atomic_load_n(&go, __ATOMIC_ACQUIRE)) usleep(100);
    for (int i = 0; i < n; i++) sum += (int)h[i];
    same = pthread_equal(poster, pthread_self()) != 0;
    (void)fence;
}

int main(int argc, char **argv) {
    (void)argc;
    knob = atoi(argv[1]), poster = pthread_self();
    nvn_walk_join(UINT64_MAX);   // none posted yet
    if (!knob) go = 1;
    for (int f = 1; f <= 3; f++) {
        uint64_t *h = malloc(sizeof *h * (size_t)f);
        for (int i = 0; i < f; i++) h[i] = 10;
        nvn_walk_post(walk, h, f, (uint64_t)f);
        memset(h, 0x55, sizeof *h * (size_t)f), free(h);
        nvn_walk_join((uint64_t)f - 1);   // an earlier submission: goes on though the walk is held
        __atomic_store_n(&go, 1, __ATOMIC_RELEASE);
        nvn_walk_join((uint64_t)f);
        printf("%d%s ", sum, same ? " here" : "");
        if (knob) go = 0;
    }
    puts("");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = "\n".join(line for line in text.splitlines() if not line.startswith('#include "'))
    flags = ("-std=gnu11", "-Wall", "-Werror", "-pthread")
    return srccut.build(tmp_path_factory.mktemp("nvn_walk_thread"), HARNESS, {"walk.inc": cut}, flags=flags)


def test_a_wait_for_the_submission_finds_its_walk_done(exe: Path) -> None:
    assert srccut.output(exe, "1").split() == ["10", "30", "60"]


def test_off_it_runs_on_the_thread_that_submits(exe: Path) -> None:
    assert srccut.output(exe, "0").split() == ["10", "here", "30", "here", "60", "here"]
