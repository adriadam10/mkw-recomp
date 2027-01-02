"""The comparing of a fence's write-backs ahead of it (runtime/gfx/vk/mem/vk_wb_early.c, MKW_WB_EARLY), the whole file over
scripted parts, pending writes and shadows, its thread running:

- a range whose last writer is a part the GPU is done with is compared then: a bit for each guest page equal to its base,
  none for one the GPU changed, also when the range begins and ends inside a page; a range of a later part is not looked
  at, and the fence stops the wait for that part.
- nothing is said of a range with two pending writes at the fence, without a base, of a shadow that is not coherent, or
  whose pool left the index; nor of any once a shadow went, since its bases go with it.
- the bits are the fence's own: another fence has none, and a job is not reused before its fence's callbacks ran.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_wb_early.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_wb_early.c"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the harness is on pthread")

HARNESS = r"""
#include <pthread.h>
#include <stdarg.h>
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
#define plat_mutex_lock_shared pthread_mutex_lock
#define plat_mutex_unlock_shared pthread_mutex_unlock
#define plat_cond_wait pthread_cond_wait
#define plat_cond_signal pthread_cond_signal
#define plat_cond_broadcast pthread_cond_broadcast
static int64_t plat_inc64(volatile int64_t *p) { return __atomic_add_fetch(p, 1, __ATOMIC_SEQ_CST); }
static int64_t plat_add64(volatile int64_t *p, int64_t v) { return __atomic_add_fetch(p, v, __ATOMIC_SEQ_CST); }
static int64_t plat_xchg64(volatile int64_t *p, int64_t v) { return __atomic_exchange_n(p, v, __ATOMIC_SEQ_CST); }
static void (*thread_fn)(void *);
static void *thread_main(void *a) { thread_fn(a); return NULL; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)name, (void)stack;
    pthread_t t;
    thread_fn = fn;
    return !pthread_create(&t, NULL, thread_main, arg);
}

#define MERGE_MAX (4ull << 20)
typedef struct LazyBase LazyBase;
typedef struct PoolRec { uint64_t import_lo, import_hi; uint8_t *smap, snc; } PoolRec;
typedef struct { uint64_t lo, hi, fence; PoolRec *pool; uint8_t *mbase; LazyBase *lazy; } SRange;
typedef struct { void *buf; } pidx_ent;
typedef struct { uint64_t addr, size, part; } VkWbItem;
typedef struct WbEarly WbEarly;
static SRange spend[16];
static int nspend, shadow_live = 1, mem_fence_early;
static PlatMutex pool_lock = PLAT_MUTEX_INIT, shadow_lock = PLAT_MUTEX_INIT;
static void spend_take(void) {}
static int pool_index, gone;
static PoolRec pool;
static pidx_ent pool_ent = {&pool};
static const pidx_ent *pidx_find(const int *x, uint64_t a, uint64_t n) { (void)x, (void)a, (void)n; return gone ? NULL : &pool_ent; }
static int lazy_page_base(LazyBase *b, uint64_t x, const uint8_t *s, uint64_t n, uint8_t *tmp) {
    (void)b, (void)x, (void)tmp;
    for (uint64_t i = 0; i < n; i++) if (s[i]) return 2;   // a lazy base: guest memory, all zero here
    return 0;
}
static int rt_knob(const char *name, const char *def) { (void)name; return atoi(def); }
#define RT_KNOB_ON(m) (m)
static void vk_place_helper(void) {}   // device/vk_place.c: tests/runtime/gfx/vk/device/test_vk_place.py asks for the call
static void rt_log(const char *f, ...) { (void)f; }
#define rt_fatal(...) abort()
static void vk_mem_grow(void **p, int *cap, size_t sz) { *cap = *cap ? *cap * 2 : 2; *p = realloc(*p, (size_t)*cap * sz); }
static volatile uint64_t gpu_part, done;
static uint64_t vk_sync_fence_done(void) { return done; }
static volatile int waits;
static int vk_sync_part_wait_ns(uint64_t v, uint64_t ns) {
    (void)ns;
    if (gpu_part >= v) return 1;
    waits++, usleep(200);
    return 0;
}

#include "early.inc"

enum { LO = 0x10000, N = 64 << 10 };
static uint8_t shadow[N], bases[8][N];

static void pend(uint64_t fence, uint64_t lo, uint64_t n, int base) {
    spend[nspend] = (SRange){.lo = lo, .hi = lo + n, .fence = fence, .pool = &pool, .mbase = base ? bases[nspend] : NULL};
    nspend++;
}

static void say(const WbEarly *j, uint64_t lo, uint64_t n) {
    const uint64_t *b = vk_wb_early_same(j, lo, n);
    if (b) printf("%llx ", (unsigned long long)*b);
    else printf("- ");
}

static void settle(void) {   // the thread is waiting for a part, or done
    for (int i = 0, w = waits; i < 5000 && waits < w + 2; i++) {
        pthread_mutex_lock(&we_lock);
        int busy = 0;
        for (int k = 0; k < JOBS; k++) busy |= jobs[k].state == E_QUEUED || jobs[k].state == E_RUN;
        pthread_mutex_unlock(&we_lock);
        if (!busy) break;
        usleep(200);
    }
}

int main(int argc, char **argv) {
    const char *w = argv[1];
    (void)argc;
    pool = (PoolRec){LO, LO + N, shadow, !strcmp(w, "incoherent")};
    gone = !strcmp(w, "gone");
    VkWbItem it[] = {{LO + 0x8000, 0x2000, 9}, {LO + 0x800, 0x3000, 5}, {LO + 0x4000, 0x2000, 6}};
    if (!vk_wb_early_on()) return 1;
    shadow[0x1900] = 1, shadow[0x5000] = 1, shadow[0x8000] = 1;   // the GPU's: page 1 of the 2nd range, 1 of the 3rd, 0 of the 1st
    pend(7, LO + 0x8000, 0x2000, 1), pend(7, LO + 0x800, 0x3000, 1), pend(7, LO + 0x4000, 0x2000, strcmp(w, "baseless"));
    if (!strcmp(w, "twice")) pend(7, LO + 0x4000, 0x2000, 1);
    if (!strcmp(w, "older")) pend(6, LO + 0x4000, 0x2000, 1);
    if (!strcmp(w, "lazy")) spend[2].lazy = (LazyBase *)1;
    gpu_part = !strcmp(w, "late") ? 4 : 6;
    vk_wb_early_push(7, it, 3);
    settle();
    if (!strcmp(w, "forget")) {   // a shadow goes while the last part runs: what was found stands, nothing more is read
        vk_wb_early_forget();
        gpu_part = 9;
        settle();
    }
    const WbEarly *j = vk_wb_early_join(7);
    for (int i = 0; i < 3; i++) say(j, it[i].addr, it[i].size);
    printf("%s %s", vk_wb_early_same(j, LO, 64) ? "other" : "-", vk_wb_early_join(8) ? "other" : "-");
    if (!strcmp(w, "reuse")) {   // four more before fence 7's callbacks ended: three jobs are left; then they ended
        printf(";");
        nspend = 0, gpu_part = 99;
        for (uint64_t f = 8; f < 12; f++) {
            if (f < 11) pend(f, LO + 0x4000, 0x2000, 1);
            vk_wb_early_push(f, it + 2, 1), settle();
            printf(" %d", vk_wb_early_join(f) != NULL);
        }
        say(vk_wb_early_join(7), LO + 0x4000, 0x2000);
        done = 7;
        vk_wb_early_push(12, it + 2, 1), settle();
        printf("%d %d", vk_wb_early_join(12) != NULL, vk_wb_early_join(7) != NULL);
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("#define JOBS") :]
    return srccut.build(tmp_path_factory.mktemp("early"), HARNESS, {"early.inc": cut}, flags=("-std=gnu11", "-O1", "-pthread"))


@pytest.mark.parametrize(
    ("case", "want"),
    [
        # the part-9 range not compared; pages 0 (from 0x800), 2 and 3 of the next; page 0 of the third
        ("plain", "0 d 1 - -"),
        ("lazy", "0 d 1 - -"),
        ("older", "0 d 1 - -"),  # an earlier fence's write of the same range is not this one's
        ("twice", "0 d - - -"),
        ("baseless", "0 d 0 - -"),
        ("incoherent", "0 0 0 - -"),
        ("gone", "0 0 0 - -"),
        ("late", "0 0 0 - -"),  # no part done: the fence does not wait for one
        ("forget", "0 d 1 - -"),
        ("reuse", "0 d 1 - -; 1 1 1 01 1 0"),
    ],
)
def test_what_is_known_at_the_fence(exe: Path, case: str, want: str) -> None:
    assert srccut.output(exe, case).strip() == want
