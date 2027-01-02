"""The shader-library table of runtime/gfx/vk/pipe/vk_pipe_gpl.c (graphics pipeline libraries), cut from the real
source with the driver's build, P.lock and the waits scripted (each step printed):

- a library is built once: its entry goes in first, building, so another thread waits for it instead of repeating
  it; the build runs with P.lock released, and a failed one is kept as VK_NULL_HANDLE.
- a building entry with a queued job is built by the thread that needs it (the job leaves the queue, head, middle or
  tail); a lookup that may not build misses instead (#36, #38, #54, #20: a draw that waits for a driver that never
  returns held the game's start).
- a prewarm thread that the stall watch lowered takes its normal priority back as soon as the driver returns, before
  it takes P.lock (#1031, #734).
- an entry dropped while building (the prewarm stopped on low memory, #733) leaves the table and wakes its waiters.
- the layouts: pre-rasterisation and fragment libraries need their half layout; without one there is no build.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_gpl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_gpl.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkPipeline, VkPipelineLayout;
#define VK_NULL_HANDLE 0
typedef struct { void *p; } PlatMutex;
typedef struct { void *p; } PlatCond;
typedef struct { int vs; } VkPipeState;
typedef struct { int unused; } GKey;
typedef struct { int has_half[2]; } Layout;
enum { LIB_VI, LIB_PR, LIB_FS, LIB_FO };
typedef struct Lib { struct Lib *next; uint64_t hash; VkPipeline pipe; uint32_t size; uint8_t building, pad[3];
                     struct LibJob *job; uint8_t key[]; } Lib;
typedef struct LibJob { struct LibJob *next; Lib *b; int kind; Layout *l; VkPipeState s; GKey k; } LibJob;
typedef struct { LibJob *head, *tail; int idle, running, on, helpers; uint64_t waits, queued, by_worker, stolen, timeouts; } LibQueue;
static struct {
    PlatMutex lock;
    void *device;
    struct { int lib_n[4], lib_fail; double lib_ms[4], lib_max[4]; } g;
} P;
#define LIB_BUCKETS 1024
static Lib *libs[LIB_BUCKETS];
static PlatCond done_cv;

static void rt_log(const char *f, ...) { (void)f; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; printf("lock\n"); }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; printf("unlock\n"); }
static void plat_cond_broadcast(PlatCond *c) { (void)c; printf("wake\n"); }
static Lib *other_build;   // what another thread finishes while this one waits
static void plat_cond_wait(PlatCond *c, PlatMutex *m) {
    (void)c, (void)m;
    printf("wait\n");
    other_build->building = 0, other_build->pipe = 77;
}
static uint64_t pipe_qpc(void) { return 0; }
static double ms_since(uint64_t t) { (void)t; return 1.5; }
static uint64_t key_hash(const void *k, uint32_t n) { (void)n; return *(const uint32_t *)k; }
static VkPipelineLayout half_layout(Layout *l, int i) { return l && l->has_half[i] ? 5 : 0; }
static void vkDestroyPipeline(void *d, VkPipeline p, const void *a) { (void)d, (void)a; printf("destroy %lu\n", (unsigned long)p); }
static int fail_build;
static VkPipeline lib_create(int kind, const VkPipeState *s, const GKey *k, VkPipelineLayout lay, const void *key) {
    (void)s, (void)k, (void)lay;
    printf("create kind %d key %u\n", kind, *(const uint32_t *)key);
    return fail_build ? 0 : 100 + *(const uint32_t *)key;
}
static void pairs_build_returned(void) { printf("priority back\n"); }

#include "gpl.inc"

static LibJob *queue(Lib *b, int kind) {
    LibJob *j = calloc(1, sizeof *j);
    j->b = b, j->kind = kind, b->job = j;
    if (U.tail) U.tail->next = j;
    else U.head = j;
    U.tail = j;
    return j;
}
static void show_queue(void) {
    printf("queue");
    for (LibJob *j = U.head; j; j = j->next) printf(" %u", *(const uint32_t *)j->b->key);
    printf(" tail %u\n", U.tail ? *(const uint32_t *)U.tail->b->key : 0);
}

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    Layout l = {{1, 1}};
    VkPipeState st = {0};
    GKey k = {0};
    int miss = 0;
    uint32_t key = 7;
    if (!strcmp(s, "build")) {   // a missing library, built once, then found; argv[2]: fail
        fail_build = argc > 2;
        printf("got %lu\n", (unsigned long)lib_get(LIB_FS, &st, &k, &l, &key, 4, 1, &miss));
        // each call before its printf: MSVC's ABI evaluates the arguments right to left
        VkPipeline again = lib_get(LIB_FS, &st, &k, &l, &key, 4, 1, &miss);
        printf("again %lu built %d failed %d\n", (unsigned long)again, P.g.lib_n[LIB_FS], P.g.lib_fail);
    }
    if (!strcmp(s, "lookup")) {   // build 0: a missing one and a building one miss
        VkPipeline got = lib_get(LIB_VI, &st, &k, &l, &key, 4, 0, &miss);
        printf("got %lu miss %d\n", (unsigned long)got, miss);
        Lib *b = lib_new(7, &key, 4);
        queue(b, LIB_VI);
        miss = 0;
        got = lib_get(LIB_VI, &st, &k, &l, &key, 4, 0, &miss);
        printf("got %lu miss %d\n", (unsigned long)got, miss);
    }
    if (!strcmp(s, "no-layout")) {   // the fragment half layout is missing: no build
        Layout none = {{1, 0}};
        VkPipeline got = lib_get(LIB_FS, &st, &k, &none, &key, 4, 1, &miss);
        printf("got %lu miss %d\n", (unsigned long)got, miss);
    }
    if (!strcmp(s, "steal")) {   // three queued; argv[2] which one this thread needs
        uint32_t keys[3] = {1, 2, 3};
        for (int i = 0; i < 3; i++) queue(lib_new(keys[i], &keys[i], 4), LIB_VI);
        uint32_t want = (uint32_t)atoi(argv[2]);
        printf("got %lu\n", (unsigned long)lib_get(LIB_VI, &st, &k, &l, &want, 4, 1, &miss));
        printf("stolen %llu\n", (unsigned long long)U.stolen);
        show_queue();
    }
    if (!strcmp(s, "wait")) {   // building on another thread, no job queued: wait for it
        other_build = lib_new(7, &key, 4);
        printf("got %lu\n", (unsigned long)lib_get(LIB_VI, &st, &k, &l, &key, 4, 1, &miss));
    }
    if (!strcmp(s, "drop")) {   // two entries in one bucket; the building one dropped
        uint32_t a = 5, b2 = 5 + LIB_BUCKETS;
        lib_new(a, &a, 4);
        Lib *b = lib_new(b2, &b2, 4);
        lib_drop(b);
        printf("left %d %d\n", lib_find(a, &a, 4) != NULL, lib_find(b2, &b2, 4) != NULL);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"gpl.inc": srccut.between(SOURCE, "Lib *lib_find(uint64_t h,", "void libs_destroy(void)")}
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("vk_pipe_gpl"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    return srccut.output(exe, *args).splitlines()


def test_a_library_is_built_once_without_the_lock(exe: Path) -> None:
    # #1031 #734: the priority comes back as the driver returns, before P.lock
    assert out(exe, "build") == [
        "unlock",
        "create kind 2 key 7",
        "priority back",
        "lock",
        "wake",
        "got 107",
        "again 107 built 1 failed 0",
    ]


def test_a_failed_build_is_kept(exe: Path) -> None:
    assert out(exe, "build", "fail")[-2:] == ["got 0", "again 0 built 1 failed 1"]


def test_a_lookup_that_may_not_build_misses(exe: Path) -> None:
    assert out(exe, "lookup") == ["got 0 miss 1", "got 0 miss 1"]


def test_no_half_layout_no_build(exe: Path) -> None:
    assert out(exe, "no-layout") == ["got 0 miss 1"]


@pytest.mark.parametrize(
    ("want", "rest"), [("1", "queue 2 3 tail 3"), ("2", "queue 1 3 tail 3"), ("3", "queue 1 2 tail 2")]
)
def test_a_queued_job_is_built_by_the_thread_that_needs_it(exe: Path, want: str, rest: str) -> None:
    # #36 #38 #54 #20: the job leaves the queue (its tail kept right) and is built here
    assert out(exe, "steal", want) == [
        "unlock",
        f"create kind 0 key {want}",
        "priority back",
        "lock",
        "wake",
        f"got 10{want}",
        "stolen 1",
        rest,
    ]


def test_a_build_on_another_thread_is_waited_for(exe: Path) -> None:
    assert out(exe, "wait") == ["wait", "got 77"]


def test_a_dropped_entry_leaves_its_bucket_and_wakes_waiters(exe: Path) -> None:
    # #733: the prewarm stopped on low memory
    assert out(exe, "drop") == ["wake", "left 1 0"]
