"""A staging buffer that finds memory full (runtime/gfx/vk/mem/vk_mem_upload.c staging): the thread holds cmd_lock while it
waits for the GPU (wait_and_collect) and while it reports what holds the memory (vk_mem_log.c vram_log). Neither may need
a lock whose holder wants cmd_lock, or the game stops there for good:

- the completion thread (vk_sync.c completion_main) says a submission is done and then frees what it held, under
  cmd_lock: with two submissions in flight it stopped at the first, and the wait is for the second.
- the report counts the textures under tex_lock, and vk_texture_range_gone holds that one while it defers under cmd_lock.

Cut from the real source with the locks scripted: one held by another thread ends the program when it is waited for.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_upload_oom.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

VK = Path(__file__).resolve().parents[5] / "runtime/gfx/vk"
UPLOAD = VK / "mem/vk_mem_upload.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { int owner; } PlatMutex;             // 0 free, 1 this thread, 2 another that never lets go meanwhile
typedef struct { uint32_t owner; int depth; } PlatRMutex;
typedef int PlatCond, PlatOnce;
typedef struct { int none; } VkCtx;
typedef struct { uint32_t epoch; uint64_t live; } VkTexCensus;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint32_t plat_thread_id(void) { return 1; }
static void plat_once(PlatOnce *o, void (*f)(void *), void *a) { if (!*o) *o = 1, f(a); }
static void waits(const char *what) { printf("waits for %s\n", what); exit(0); }
static PlatRMutex cmd_lock;
static PlatMutex tex_lock, st_lock;
static void plat_mutex_lock(PlatMutex *m) { if (m->owner == 2) waits("tex_lock"); m->owner = 1; }
static void plat_mutex_unlock(PlatMutex *m) { m->owner = 0; }
static int plat_mutex_trylock(PlatMutex *m) { return m->owner ? 0 : (m->owner = 1); }
static void plat_rmutex_lock(PlatRMutex *m) { if (m->owner == 2) waits("cmd_lock"); m->owner = 1, m->depth++; }
static void plat_rmutex_unlock(PlatRMutex *m) { if (!--m->depth) m->owner = 0; }
static int plat_rmutex_trylock(PlatRMutex *m) { if (m->owner == 2) return 0; return plat_rmutex_lock(m), 1; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void rt_fatal(const char *f, ...) { printf("fatal %s\n", f); exit(3); }
static void rt_log(const char *f, ...) { printf("%s; ", strstr(f, "not counted") ? "not counted" : f); }

static PlatOnce cmd_once;
static void cmd_init(void *p) { (void)p; }
static int collected;
static void collect_locked(VkCtx *c) { (void)c; collected++; }
#include "upload.c"

static uint64_t done;
static PlatCond cv_done;
static int vk_tl_on(void) { return 0; }
static void vk_tl_reached(uint64_t a, uint64_t b, int c) { (void)a, (void)b, (void)c; }
static void cb_log(uint64_t n) { (void)n; }
static void done_note(uint64_t a, uint64_t b) { (void)a, (void)b; }
static void completed(uint64_t reached) {   // completion_main with the GPU at `reached`
    plat_mutex_lock(&st_lock);
#include "completion.c"
    plat_mutex_unlock(&st_lock);
}

static int tex_ready = 1, tex_excl_depth, tex_shared_depth;
static PlatOnce tex_once;
static void tex_init(void *p) { (void)p; }
static uint32_t submit_epoch = 9;
#include "locks.c"
static void tile_census(VkTexCensus *s) { (void)s; }
#include "census.c"
    s->live = 5;   // the count itself
    unlock();
    return 1;
}
static void report(void) {   // vram_log
#include "report.c"
    printf("%d textures\n", (int)t.live);
}

int main(int argc, char **argv) {
    (void)argc;
    cmd_lock.owner = (uint32_t)atoi(argv[2]), cmd_lock.depth = cmd_lock.owner != 0;
    tex_lock.owner = atoi(argv[3]);
    if (!strcmp(argv[1], "report")) { report(); return 0; }
    completed(1), completed(2);
    printf("done %d, collected %d", (int)done, collected);
    cmd_lock.owner = 0, cmd_lock.depth = 0;
    completed(3);
    printf(", then %d\n", collected);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    locks = VK / "tex/vk_tex_internal.h"
    cuts = {
        "upload.c": srccut.function(UPLOAD, "int vk_upload_held(void)")
        + srccut.between(UPLOAD, "void vk_mem_collect(void) {", "uint64_t upload_batches(void)"),
        "completion.c": srccut.between(
            VK / "device/vk_sync.c",
            "        if (reached > done) {\n            // Waiters are released first",
            "    }\n    plat_mutex_unlock(&st_lock);\n    return;",
        ),
        "locks.c": srccut.function(locks, "static inline void lock(void)")
        + srccut.function(locks, "static inline void unlock(void)")
        + srccut.function(locks, "static inline int trylock_excl(void)"),
        "census.c": srccut.between(
            VK / "tex/vk_texture.c", "int vk_texture_census(", "    for (uint32_t i = 0; i < by_key.cap; i++) {"
        ),
        "report.c": srccut.between(VK / "mem/vk_mem_log.c", "    VkTexCensus t;", "    const double M"),
    }
    return srccut.build(tmp_path_factory.mktemp("upload_oom"), HARNESS, cuts)


def play(exe: Path, what: str, cmd_lock: int, tex_lock: int = 0) -> str:
    r = srccut.run(exe, what, str(cmd_lock), str(tex_lock))
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


FREE, MINE, OTHERS = 0, 1, 2


def test_completions_go_on_while_an_upload_waits_for_them(exe: Path) -> None:
    assert play(exe, "completion", OTHERS) == "done 2, collected 0, then 1"


def test_a_completion_frees_what_it_held(exe: Path) -> None:
    assert play(exe, "completion", FREE) == "done 2, collected 2, then 3"


def test_the_report_inside_an_upload_does_not_wait_for_the_textures(exe: Path) -> None:
    assert play(exe, "report", MINE, OTHERS) == "not counted; 0 textures"
    assert play(exe, "report", MINE, FREE) == "5 textures"


def test_the_report_outside_an_upload_waits_to_count_them(exe: Path) -> None:
    assert play(exe, "report", FREE, OTHERS) == "waits for tex_lock"
