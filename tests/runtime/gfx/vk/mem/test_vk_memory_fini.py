"""vk_pool_fini (runtime/gfx/vk/mem/vk_memory.c), cut from the source over a model GPU: finalizing a pool whose storage
is ours does not wait for the upload batches, and its storage is freed only once both the submissions issued and those
batches are done. Until 25/12/2026 each finalize waited for every upload in flight, and the game's six job workers
stood in it at once while a course loaded.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_memory_fini.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_memory.c"
MIRROR = ROOT / "runtime/gfx/vk/mem/vk_mem_mirror.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#pragma GCC diagnostic ignored "-Wunused-function"

enum { POOL_IMPORT, POOL_PHYS, POOL_VIRT };
enum { MS_ON = 1 };
typedef struct PoolRec PoolRec;
typedef struct { void *alloc, *buf; uint64_t use; } Chunk;
typedef struct { PoolRec *phys; } Pte;
struct PoolRec {
    int kind, mstate;
    uint64_t lo, size, import_lo, import_hi, npages, use;
    void *smap, *buf, *mem, *mbuf;
    Pte *pt;
    Chunk *chunks;
    uint32_t nchunks;
    uint8_t due;
    int used;
};
typedef struct { void *mem; } pool_t;
typedef struct { int gfx_queue; } VkCtx;
typedef struct { PoolRec *buf; } pidx_ent;
static struct { int n; pidx_ent e[4]; } pool_index;
typedef struct { uint64_t lo, hi; } GoneRange;
#define GONE_N 64
static GoneRange gone[GONE_N];
static uint32_t gone_at;
static uint64_t pool_gen;
static int pool_lock, nphys;
static PoolRec *phys_list[4];

static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static void plat_mutex_lock(int *m) { (void)m; }
static void plat_mutex_unlock(int *m) { (void)m; }
static int pidx_remove(void *ix, pool_t *p, pidx_ent *e) { (void)ix, (void)p; *e = pool_index.e[0]; return 1; }
static void mirror_forget(PoolRec *r) { (void)r; }
static void shadow_forget(PoolRec *r) { (void)r; }
static void mem_untrap(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void mem_thaw(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void vk_texture_range_gone(uint64_t lo, uint64_t n, void *a) { (void)lo, (void)n, (void)a; }
static void vk_queue_lock(void) {}
static void vk_queue_unlock(void) {}
static void vkQueueWaitIdle(int q) { (void)q; printf("idle\n"); }
static int vk_guard_on(void) { return 0; }
static uint64_t vk_sync_issued_pair(uint64_t *part) { *part = 0; return 7; }
static void vk_guard_tie(const char *w, uint64_t h, uint64_t lo, uint64_t use, uint64_t part) {
    (void)w, (void)h, (void)lo, (void)use, (void)part;
}
static uint64_t phys_chunk(void) { return 1; }

// the GPU: the submissions and the upload batches done; the one deferred call
static uint64_t gpu_fence, gpu_seq, seq = 3, defer_fence, dead_fence, dead_seq;
static void (*dead_fn)(void *);
static void *dead_arg;
static uint64_t vk_sync_issued(void) { return 7; }
static uint64_t vk_upload_flush(int wait) {
    printf("flush %s\n", wait ? "and wait" : "only");
    return seq;
}
static uint64_t vk_mem_defer_fence(uint64_t f) { uint64_t was = defer_fence; defer_fence = f; return was; }
static void vk_defer_call(void (*fn)(void *), void *arg) { dead_fn = fn, dead_arg = arg, dead_fence = defer_fence, dead_seq = seq; }
static void vk_mem_collect(void) {
    if (!dead_fn || gpu_fence < dead_fence || gpu_seq < dead_seq) return;
    void (*fn)(void *) = dead_fn;
    dead_fn = NULL, fn(dead_arg);
}
static void (*done_fn)(void *);
static void *done_arg;
static uint64_t done_fence;
static void vk_completion_add(uint64_t f, void (*fn)(void *), void *arg) { done_fn = fn, done_arg = arg, done_fence = f; }
static void completion_thread(void) {
    if (!done_fn || gpu_fence < done_fence) return;
    void (*fn)(void *) = done_fn;
    done_fn = NULL, fn(done_arg);
}

static int retire_lock, nretiring;
static PoolRec *retiring[4];
static void mirror_retiring(PoolRec *r) { retiring[nretiring++] = r; }
static void destroy_rec(VkCtx *c, PoolRec *r) { (void)c, (void)r; printf("freed\n"); }

#include "retire.inc"
#include "fini.inc"

static void step(const char *what, uint64_t f, uint64_t s) {
    gpu_fence = f, gpu_seq = s;
    printf("%s\n", what);
    vk_mem_collect();
    completion_thread();
}

int main(int argc, char **argv) {
    static Chunk chunk = {&ctx, &ctx, 0};
    static PoolRec r = {.kind = POOL_IMPORT, .buf = &ctx, .used = 1};
    static pool_t p;
    if (argc < 2) return 2;
    if (!strcmp(argv[1], "phys")) r.kind = POOL_PHYS, r.chunks = &chunk, r.nchunks = 1;
    if (!strcmp(argv[1], "guest")) r.mem = &ctx;
    if (!strcmp(argv[1], "mirror")) r.mbuf = &ctx;
    if (!strcmp(argv[1], "unused")) r.used = 0;
    pool_index.e[0].buf = &r;
    vk_pool_fini(&p);
    step("submissions done", 7, 0);
    step("the next one too", 8, 0);
    step("uploads done", 8, 3);
    printf("retiring %d due %d fence %d\n", nretiring, retire_due, (int)defer_fence);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    fini = "\n".join(
        srccut.function(SOURCE, name)
        for name in ("static void pool_done(", "static void pool_retire_after(", "void vk_pool_fini(")
    )
    retire = "static int32_t retire_due;\n" + "\n".join(
        srccut.function(MIRROR, name) for name in ("void mirror_retire_due(", "void mirror_retire(")
    )
    return srccut.build(tmp_path_factory.mktemp("fini"), HARNESS, {"fini.inc": fini, "retire.inc": retire})


def out(exe: Path, case: str) -> list[str]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize("case", ["shadow", "phys", "mirror"])
def test_our_storage_waits_for_the_gpu_without_holding_the_game(exe: Path, case: str) -> None:
    want = ["flush only", "submissions done", "the next one too", "uploads done", "freed", "retiring 0 due 0 fence 0"]
    assert out(exe, case) == want


def test_the_guests_storage_goes_back_only_with_the_gpu_idle(exe: Path) -> None:
    assert out(exe, "guest")[:3] == ["flush and wait", "idle", "freed"]


def test_an_unused_pool_goes_at_once(exe: Path) -> None:
    assert out(exe, "unused")[0] == "freed"
