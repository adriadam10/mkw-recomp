"""The submit an early read of a page waits for (MKW_EARLY_READ=3, wait_for of runtime/core/memory/memory_early.c, cut from
the source):

- the writer before the newest while the GPU is at it, as on the console right after a submit;
- the newest writer once the game was told that submit is done with the GPU still at it (MKW_FENCE_LATE, MKW_FENCE_EARLY):
  with the one before, a race a frame ahead read the shadow cascades of a frame earlier and drew 30 to 55 % more;
- none for what the GPU is done with.

And which pages a submit writes at all (gpu_writes): one written for the first time too, when the submit says so. By the
earlier frames alone the game read the ground under the camera before the GPU wrote it (f_700056b520, a block of 1,024 in
turns) and started its particles over and over.

And the watch on a page, which its first access ends: bytes the game says it reads next (mem_early_invalidate) are watched
again when a neighbour's read took the watch, and so are the pages the GPU was taking (memory_settle.c, mem_early_rearm).
Without either the same ground came white (jd14, jd18). While the GPU takes a page no watch goes on it (a GTX 1050 Ti lost
the device, za1-3), so an invalidate waits there for the writer of those bytes, if the game was told it is done.

Usage: uv run pytest tests/runtime/core/memory/test_memory_early.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory_early.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define PAGE 0x1000ull
static int mem_fence_early, mem_fence_late;
static uint64_t mem_early_rel, lastf[4], prevf[4], *mem_lastf = lastf, *mem_prevf = prevf;
#include "wait.inc"
int main(int argc, char **argv) {   // the two newest writers, the GPU's, what the game was told is done, which switch
    (void)argc;
    prevf[1] = strtoull(argv[1], NULL, 10), lastf[1] = strtoull(argv[2], NULL, 10);
    mem_early_rel = strtoull(argv[4], NULL, 10);
    mem_fence_late = argv[5][0] == 'l', mem_fence_early = argv[5][0] == 'e';
    printf("%d", (int)wait_for(PAGE, strtoull(argv[3], NULL, 10)));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int told_early(") + srccut.function(SOURCE, "static uint64_t wait_for(")
    return srccut.build(
        tmp_path_factory.mktemp("early"), HARNESS, {"wait.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror")
    )


@pytest.mark.parametrize(
    ("prev", "last", "gpu", "told", "how", "waits"),
    [
        (20, 30, 15, 0, "no", 20),  # behind the GPU's fences: the one before the newest
        (20, 30, 20, 0, "no", 0),
        (20, 30, 20, 30, "late", 30),  # a frame ahead, told 30 is done: its own bytes
        (20, 30, 15, 30, "late", 30),
        (20, 30, 20, 30, "early", 30),
        (20, 30, 15, 20, "late", 20),  # 30 is only submitted: the console's GPU has barely begun it
        (20, 30, 20, 20, "late", 0),
        (20, 30, 30, 30, "late", 0),  # the GPU is done with both
    ],
)
def test_which_submit_an_early_read_waits_for(
    exe: Path, prev: int, last: int, gpu: int, told: int, how: str, waits: int
) -> None:
    assert srccut.output(exe, str(prev), str(last), str(gpu), str(told), how) == str(waits)


WRITES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define PAGE 0x1000ull
#define EW_STORAGE 4
static uint64_t wrote[4], *gpu_wrote = wrote, mask;
static int known;
static int mem_early_sub_bits(uint64_t p, uint64_t w, uint64_t *bits) { (void)p, (void)w, *bits = mask; return known; }
#include "writes.inc"
int main(int argc, char **argv) {   // the pieces earlier frames wrote, whether the submit is known and its pieces, kind, asked
    (void)argc;
    wrote[1] = strtoull(argv[1], NULL, 16), known = atoi(argv[2]), mask = strtoull(argv[3], NULL, 16);
    printf("%d", gpu_writes(PAGE, 9, atoi(argv[4]), strtoull(argv[5], NULL, 16)));
    return 0;
}
"""


@pytest.fixture(scope="module")
def writes(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int gpu_writes(")
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("writes"), WRITES, {"writes.inc": cut}, flags=flags)


STORAGE, COPY = 4, 1


@pytest.mark.parametrize(
    ("before", "known", "pieces", "kind", "asked", "does"),
    [
        ("f0", 0, "0", STORAGE, "ffffffffffffffff", 1),  # written in earlier frames
        ("0", 1, "3", STORAGE, "ffffffffffffffff", 1),  # the first time, by what its submit says
        ("0", 1, "3", STORAGE, "4", 0),  # other bytes of that page
        ("0", 1, "0", STORAGE, "ffffffffffffffff", 0),  # a buffer its shaders only read
        ("0", 0, "0", STORAGE, "ffffffffffffffff", 0),  # not known: it may be just read
        ("0", 0, "0", COPY, "ffffffffffffffff", 1),  # a copy's destination is written
    ],
)
def test_which_pages_a_submit_writes(
    writes: Path, before: str, known: int, pieces: str, kind: int, asked: str, does: int
) -> None:
    assert srccut.output(writes, before, str(known), pieces, str(kind), asked) == str(does)


WATCH = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define PAGE 0x1000ull
#define EW_STORAGE 4
#define EW_FROZEN 0xf
#define PLAT_PROT_NONE 0
typedef int PlatMutex;
typedef struct { uint64_t f[2], m[2]; } WMask;
#define plat_mutex_lock(m) (void)(m)
#define plat_mutex_unlock(m) (void)(m)
static PlatMutex frz_lock;
static uint8_t trap[4], *trapped = trap;
static uint64_t metas[4], *meta = metas, lastf[4], prevf[4], *mem_lastf = lastf, *mem_prevf = prevf, mask[16];
static int64_t mem_early_pages, range_skips;
static WMask wm, *wmask = &wm;
static int wait_mode = 2;
static uint64_t gpu;
static uint64_t gpu_done(void) { return gpu; }
static uint64_t (*mem_fence_done)(void) = gpu_done;
static int mem_early_on(void) { return 1; }
static int range_on(void) { return 1; }
static int told_early(void) { return 1; }
static int settling;
static int mem_settling_locked(uint64_t p, int hard) { (void)p, (void)hard; return settling; }
static uint64_t mem_early_frame, told, waited;
static struct { uint64_t page, pc, done, last, frame, addr; int diff; } wq;
static uint64_t plat_exe_base(void) { return 0; }
static uint64_t wait_for(uint64_t p, uint64_t done) { uint64_t l = mem_lastf[p / PAGE]; return l > done && l <= told ? l : 0; }
static void mem_early_wait(uint64_t f) { waited = f, gpu = f; }
static int watched(uint64_t a, uint64_t n) { (void)a, (void)n; return 1; }
static int mem_own_locked(uint64_t p) { (void)p; return EW_FROZEN; }
static int plat_mem_protect(uint64_t p, uint64_t n, int prot) { (void)p, (void)n, (void)prot; return 1; }
static uint64_t mem_early_release_locked(uint64_t a, int access) { (void)access; trap[a / PAGE] = 0, mem_early_pages--; return 0; }
static int writer_mask(uint64_t p, uint64_t f, uint64_t *m) { (void)p; *m = mask[f]; return 1; }
#include "watch.inc"
int main(void) {   // page 1: 5 wrote its first block, done; 7 writes its second, pending
    (void)range_skips;
    gpu = 6, prevf[1] = 5, lastf[1] = 7, mask[5] = 0x1ffffff, mask[7] = 0x3ffffffe000000;
    arm_locked(PAGE, 7, EW_STORAGE);
    printf("%d", trap[1]);
    mem_early_invalidate(PAGE, 0x640);   // the first block: nothing to wait for
    printf("%d", trap[1]);
    mem_early_invalidate(PAGE + 0x640, 0x640);   // the second
    printf("%d ", trap[1]);
    mem_early_release_locked(PAGE, 0), settling = 1;   // the GPU takes the page: neither sets a watch meanwhile
    mem_early_invalidate(PAGE + 0x640, 0x640), mem_early_rearm(PAGE, PAGE);
    printf("%d", trap[1]);
    settling = 0, mem_early_rearm(PAGE, PAGE);
    printf("%d", trap[1]);
    mem_early_release_locked(PAGE, 0), gpu = 7;   // the GPU is done: no watch to set
    mem_early_rearm(PAGE, PAGE), mem_early_invalidate(PAGE + 0x640, 0x640);
    printf("%d %d", trap[1], (int)mem_early_pages);
    gpu = 6, settling = 1, told = 7;   // told 7 is done: the first block needs no wait, the second does
    mem_early_invalidate(PAGE, 0x640);
    printf(" %d", (int)waited);
    mem_early_invalidate(PAGE + 0x640, 0x640);
    printf(" %d %d", (int)waited, trap[1]);
    return wq.diff;
}
"""


def test_a_watch_lifted_before_its_bytes_were_read_is_set_again(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static int pending_writes(") + srccut.between(
        SOURCE, "// A watch on page p, which has none", "// MKW_WB_BATCH (vk_mem_merge.c"
    )
    flags = ("-std=gnu11", "-Wall", "-Werror")
    exe = srccut.build(tmp_path, WATCH, {"watch.inc": cut}, flags=flags)
    assert srccut.output(exe) == "202 020 0 0 7 0"
