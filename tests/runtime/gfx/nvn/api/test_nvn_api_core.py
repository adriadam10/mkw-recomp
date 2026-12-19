"""Memory pools and device properties of runtime/gfx/nvn/api/nvn_api_core.c, cut from the source with the back end,
the pool index and the platform's memory stubbed to count:

- a GPU-only pool the game initializes without storage gets the runtime's own and works (b3994add, #213: at 21:9 and
  2160 lines its allocation failed and the screen stayed black); finalized, that storage serves the next one.
- a live pool initialized again is finalized first: the back end's record of the old one does not stay (73968b7f).
- MKW_TRACE=gfx logs each nvnDeviceGetInteger property once, not each call (f62df69d, #961: 488,627 lines filled a
  player's 64 MiB log).

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_api_core.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/api/nvn_api_core.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"

typedef struct { uint64_t x[8]; } Cpu;
static uint64_t arg_x(const Cpu *c, int i) { return c->x[i]; }
static void *arg_p(const Cpu *c, int i) { return (void *)(uintptr_t)c->x[i]; }
static void ret_x(Cpu *c, uint64_t v) { c->x[0] = v; }
#define NVN_API(n) static void n(Cpu *c)
#define NVN_BLOCKING() (void)0
#define NVN_POOL_MAGIC 0x4c4f4f50u
#define NVN_MEMORY_POOL_FLAGS_CPU_NO_ACCESS 0x1

typedef struct { uint32_t magic, flags; uint8_t *mem; uint64_t size; uint8_t *game_mem, *host; uint64_t span; } pool_t;
typedef struct { void *dev; void *mem; uint64_t size; uint32_t flags; } pool_builder_t;

static int logs;
__attribute__((format(printf, 1, 2))) static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fprintf(stderr, "\n");
    logs++;
}
#define NVN_LOG(...) rt_log("nvn: " __VA_ARGS__)
static void rt_fatal(const char *m, unsigned w) { fprintf(stderr, m, w); exit(3); }
typedef struct { int number; } RtVersion;
static const RtVersion ver = {180};
static const RtVersion *rt_version(void) { return &ver; }
static const int devinfo_100[0x40] = {[4] = 7}, devinfo_180[0x40] = {[4] = 8};

typedef int PlatMutex;
static PlatMutex pool_lock;
static void plat_mutex_lock(PlatMutex *m) { (*m)++; }
static void plat_mutex_unlock(PlatMutex *m) { (*m)--; }
static int allocs;
static void *plat_mem_alloc(size_t n) { allocs++; return malloc(n); }
static void plat_mem_name(void *p, size_t n, const char *s) { (void)p, (void)n, (void)s; }

static int live, inits, finis;   // the back end's records of pools
static int pool_init(pool_t *p) { (void)p; live++, inits++; return 1; }
static void pool_fini(pool_t *p) { (void)p; live--, finis++; }
static void guest_read(uint64_t a, uint64_t n) { (void)a, (void)n; }
static const struct {
    const char *name;
    int (*pool_init)(pool_t *);
    void (*pool_fini)(pool_t *);
    void (*guest_read)(uint64_t, uint64_t);
} be = {"test", pool_init, pool_fini, guest_read};
#define gfx_backend() (&be)
static void mem_mark(uint64_t a, uint64_t n) { (void)a, (void)n; }
static int tag_calls;
static uintptr_t tag_dst, tag_src;
static uint64_t tag_n;
static void audio_tag_copy(uintptr_t dst, uintptr_t src, uint64_t n) { tag_calls++, tag_dst = dst, tag_src = src, tag_n = n; }
static int pool_place(pool_t *o) { (void)o; return 1; }
static int pool_gpu_visible(const pool_t *o) { (void)o; return 0; }
static void index_add(pool_t *o) { (void)o; }
static void index_del(pool_t *o) { (void)o; }
static void pool_label(const pool_t *o, int live_) { (void)o, (void)live_; }
static int nvn_gpu_only(uintptr_t a) { (void)a; return 0; }
static void gva_free(uintptr_t a) { (void)a; }

#include "own_storage.inc"
#include "pool.inc"
#include "getint.inc"
#include "memcpy.inc"

static int init(pool_t *o, void *mem, uint64_t size, uint32_t flags) {
    pool_builder_t b = {0, mem, size, flags};
    Cpu c = {{(uintptr_t)o, (uintptr_t)&b}};
    nvnMemoryPoolInitialize(&c);
    return (int)c.x[0];
}
static void fini(pool_t *o) {
    Cpu c = {{(uintptr_t)o}};
    nvnMemoryPoolFinalize(&c);
}

int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "own")) {   // a GPU-only pool without storage, finalized, then another of the same size
        pool_t a = {0}, b = {0};
        int ok = init(&a, NULL, 0x10000, 0x21);
        void *first = a.mem;
        fini(&a);
        int ok2 = init(&b, NULL, 0x8000, 0x21);
        int reused = b.mem == first;
        printf("%d %d %d %d %d\n", ok, first != NULL, ok2, reused, allocs);
    }
    if (!strcmp(s, "cpu")) {   // a CPU-visible pool without storage still fails
        pool_t a = {0};
        printf("%d %d\n", init(&a, NULL, 0x10000, 0x8), a.magic == NVN_POOL_MAGIC);
    }
    if (!strcmp(s, "reinit")) {   // initialized twice without a Finalize between
        static uint8_t m1[64], m2[64];
        pool_t a = {0};
        init(&a, m1, 64, 0x8);
        init(&a, m2, 64, 0x8);
        int64_t n, bytes;
        nvn_pool_reinit_stats(&n, &bytes);
        int live_before = live;
        fini(&a);
        printf("%d %d %lld %lld %d\n", live_before, live, (long long)n, (long long)bytes, finis);
    }
    if (!strcmp(s, "getint")) {   // property 4 asked 1000 times
        int v = 0;
        Cpu c = {{0, 4, (uintptr_t)&v}};
        for (int i = 0; i < 1000; i++) nvnDeviceGetInteger(&c);
        printf("%d %d\n", v, logs);
    }
    if (!strcmp(s, "memcpy128")) {   // 128-byte Opus PCM16 copy still calls audio_tag_copy (#1258, #1303)
        static uint8_t src[128], dst[128];
        memset(src, 0x5a, sizeof src);
        Cpu c = {{(uintptr_t)dst, (uintptr_t)src, sizeof src}};
        ov_memcpy(&c);
        printf("%d %d %d %llu\n", tag_calls, tag_dst == (uintptr_t)dst, tag_src == (uintptr_t)src, (unsigned long long)tag_n);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "own_storage.inc": srccut.between(
            SOURCE, "static struct { void *mem; uint64_t size; int used; } own_storage", "// MKW_MEM_POOL_LABELS=1"
        ),
        "pool.inc": srccut.between(SOURCE, "static void pool_finalize(pool_t *o);", "static uint64_t flush_stat"),
        "getint.inc": srccut.function(SOURCE, "NVN_API(nvnDeviceGetInteger)"),
        "memcpy.inc": srccut.function(SOURCE, "static void ov_memcpy(Cpu *c)"),
    }
    return srccut.build(tmp_path_factory.mktemp("nvn_core"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, case: str) -> list[int]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


def test_a_gpu_only_pool_without_storage_gets_the_runtimes_own(exe: Path) -> None:
    ok, has_mem, ok2, reused, allocs = out(exe, "own")
    assert ok == 1 and has_mem == 1  # #213
    assert ok2 == 1 and reused == 1 and allocs == 1  # given back at Finalize, taken by the next


def test_a_cpu_visible_pool_without_storage_still_fails(exe: Path) -> None:
    assert out(exe, "cpu") == [0, 0]


def test_a_live_pool_initialized_again_is_finalized_first(exe: Path) -> None:
    live_before, live_after, n, size, finis = out(exe, "reinit")
    assert live_before == 1 and live_after == 0 and finis == 2
    assert (n, size) == (1, 64)


def test_each_device_property_is_logged_once(exe: Path) -> None:
    assert out(exe, "getint") == [8, 1]  # 1.8.0's table; one line for 1000 calls (#961)


def test_ov_memcpy_propagates_audio_tags_below_1kib(exe: Path) -> None:
    assert out(exe, "memcpy128") == [1, 1, 1, 128]
