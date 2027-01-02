"""The ranges the GPU writes in a submission recorded in chunks (runtime/gfx/vk/exec/vk_exec_written.c and note_written in
vk_exec_cb.c), cut from the real source with two recording threads' resources switched by hand:

- each range is reported pending by one thread only, the first to note it (MKW_REPLAY_PAR_WSHARE).
- its last writer is kept: the highest chunk that binds it, whichever thread records it and in whatever order, also when the
  same thread noted it for an earlier chunk; the range is handed over with that chunk's part (MKW_WB_EARLY).
- what is noted outside the chunks, before or after them, belongs to the last part: it is not handed over.
- a submission that is not the one shared, or is cut (MKW_FENCE_CUT), hands over nothing of before.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_written.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_written.c"
CB = ROOT / "runtime/gfx/vk/exec/vk_exec_cb.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
#define plat_mutex_lock(m) ((void)(m))
#define plat_mutex_unlock(m) ((void)(m))
#define rt_fatal(...) abort()
#define RT_KNOB_ON(m) (m)
static int rt_knob(const char *name, const char *def) { (void)name; return atoi(def); }
typedef struct { uint64_t addr, size, part; } VkWbItem;
typedef struct WbEarly WbEarly;
typedef struct { uint64_t fence; } VkExec;
#define VK_WSHARE_TAIL INT32_MAX
#include "share.inc"

#include "types.inc"
typedef struct { Written *w; int32_t *wslot; } CbRes;
static CbRes res[2], *cur = &res[0];
static uint64_t cur_fence;
static int vk_exec_tail, pending;
#define wpage_note(ex, a, n, w) ((void)0)
#define vk_sync_cut_cancel() ((void)0)
#define cb_res(ex) cur
static void written_done(void *a) { (void)a; }
#define vk_completion_add_game(f, fn, a) ((void)(fn))
static void vk_mem_gpu_pending(uint64_t a, uint64_t n) { (void)a, (void)n, pending++; }
static void *grow_r(void *p, int *cap, size_t elem) { *cap = *cap ? *cap * 2 : 8; return realloc(p, elem * (size_t)*cap); }
#define grow grow_r
#include "note.inc"

static VkExec X;
static void note(int thread, int chunk, uint64_t addr) {
    cur = &res[thread], vk_exec_wchunk = chunk;
    note_written(&X, addr, 0x100);
}

static int by_addr(const void *a, const void *b) { return ((const VkWbItem *)a)->addr < ((const VkWbItem *)b)->addr ? -1 : 1; }

static void take(uint64_t fence) {
    static const uint64_t part[] = {10, 10, 11, 12};
    VkWbItem *it;
    int n = vk_exec_wshare_take(fence, part, 4, &it);
    qsort(it, (size_t)n, sizeof *it, by_addr);
    printf("pending %d:", pending);
    for (int i = 0; i < n; i++) printf(" %llx@%llu", (unsigned long long)it[i].addr, (unsigned long long)it[i].part);
    printf("\n");
}

int main(void) {
    X.fence = cur_fence = 5;
    note(0, VK_WSHARE_TAIL, 0x1000);    // before the chunks
    vk_exec_written_share(&X);
    note(1, 0, 0x2000), note(0, 1, 0x2000), note(0, 3, 0x2000);   // the other thread's range, twice more here
    note(1, 2, 0x2000);                 // an earlier chunk recorded later
    note(0, 3, 0x3000), note(1, 2, 0x3000);
    note(1, 2, 0x4000), note(1, 2, 0x4000);
    note(0, 1, 0x1000);                 // one noted before the chunks: the last part's all the same
    note(0, 0, 0x5000), note(0, VK_WSHARE_TAIL, 0x5000);          // and one written again after them
    take(5), take(6);
    cur = &res[0], vk_exec_written_cut(&X);
    note(0, VK_WSHARE_TAIL, 0x2000);
    take(5);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    share = SOURCE.read_text(encoding="utf-8")
    share = share[share.index("typedef struct { uint64_t addr, size; int32_t chunk; } WKey;") :]
    cb = CB.read_text(encoding="utf-8")
    types = "".join(
        line + "\n" for line in cb.splitlines() if line.startswith("typedef struct") and ("} Range;" in line or "} Written;" in line)
    )
    names = ("static uint32_t wslot_of(", "static void wslot_put(", "void note_written(", "void vk_exec_written_share(",
             "void vk_exec_written_cut(")  # fmt: skip
    note = "".join(srccut.function(CB, f) for f in names)
    return srccut.build(tmp_path_factory.mktemp("written"), HARNESS, {"share.inc": share, "types.inc": types, "note.inc": note})


def test_the_last_writer_of_each_range(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["pending 5: 2000@12 3000@12 4000@11", "pending 5:", "pending 6:"]
