"""Page protections lifted and set by runs (MKW_WB_BATCH): mem_thaw_pages of runtime/core/memory/memory.c, the run releases of
memory_early.c and memory_btrap.c and the watch of memory_early.c, cut from the real sources over a scripted page table:

- the pages asked for become writable, no other page changes, with one protection call for each run of pages that hold
  the same trap in the same 2 MiB region, and with no lock taken when none of them is trapped or frozen; their regions,
  and no other, are held against a freeze either way;
- a lazy base's hook sees every page before it is writable; a frozen region is thawed once; a watched page that was not
  read-write before its watch gets its own protection back;
- a submit's watch takes the access of neighbouring pages in one call, and leaves pages alone that have another trap.

Usage: uv run pytest tests/runtime/core/memory/test_memory_thaw_pages.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

MEMORY = srccut.ROOT / "runtime/core/memory/memory.c"
EARLY = srccut.ROOT / "runtime/core/memory/memory_early.c"
BTRAP = srccut.ROOT / "runtime/core/memory/memory_btrap.c"
READ = srccut.ROOT / "runtime/core/memory/memory_read.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define RT_ADDRESS_LIMIT (4ull << 21)
#define FRZ_SHIFT 21
#define PAGE 0x1000ull
#define PAGES (RT_ADDRESS_LIMIT / PAGE)
#define EW_FROZEN 0xf
enum { PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
static int locks, calls, frz_lock;
#define plat_mutex_lock(m) (locks++)
#define plat_mutex_unlock(m) ((void)0)
#define rt_fatal(...) abort()
#define RT_KNOB_ON(m) (m)
static uint8_t map_[PAGES], *trapped = map_, prot[PAGES], frz[4], hooked[PAGES];
static uint64_t meta[PAGES], mem_lastf[PAGES], mem_prevf[PAGES], gpu_wrote[PAGES];
static int mem_settling_locked(uint64_t p, int hard) { (void)p, (void)hard; return 0; }
#define EW_STORAGE 4
#define PART_ROTATES 32
#define PART_NEW 4
static int mem_early_part_add(uint64_t p) { (void)p; return 1; }
static int gpu_writes(uint64_t p, uint64_t f, int kind, uint64_t bits) { (void)f, (void)kind; return (gpu_wrote[p / PAGE] & bits) != 0; }
static int64_t mem_early_pages, nbase;
static uint32_t thaw_ms[4];
static uint32_t plat_now_ms(void) { return 1000; }
static int told_early(void) { return 0; }
static int wait_mode, batch_knob = 1;
static uint64_t (*mem_fence_done)(void);
static int once_knob = 1;
static int rt_knob(const char *n, const char *d) { (void)d; return !strcmp(n, "WB_BATCH") ? batch_knob : strcmp(n, "SUBMIT_INDEX") ? 1 : once_knob; }
static int mem_early_on(void) { return 1; }
static int watched(uint64_t a, uint64_t n) { return a + n <= RT_ADDRESS_LIMIT; }
static void mem_commit_range(uint64_t a, uint64_t n) { (void)a, (void)n; }
static int mem_frozen(uint64_t a) { return frz[a >> FRZ_SHIFT]; }
static int plat_mem_protect(uint64_t a, uint64_t n, int p) {
    calls++;
    memset(prot + a / PAGE, p, n / PAGE);
    return 1;
}
static int asked;
static int plat_mem_state(uint64_t a, uint64_t limit, uint64_t *end) {
    for (asked++, *end = a + PAGE; *end < limit && prot[*end / PAGE] == prot[a / PAGE]; *end += PAGE) {}
    return prot[a / PAGE];
}
static void *plat_mem_alloc_lazy(uint64_t n) { return calloc(1, n); }
static void thaw_locked(uint64_t r, int why) {
    (void)why;
    if (!frz[r]) return;
    frz[r] = 0, calls++;
    for (uint64_t p = r * 512; p < (r + 1) * 512; p++) if (prot[p] == PLAT_PROT_READ) prot[p] = PLAT_PROT_RW;
}
static void untrap_range_locked(uint64_t a, uint64_t n) {   // the other traps: page by page, as before
    for (uint64_t p = a / PAGE; p < (a + n) / PAGE; p++) calls++, prot[p] = PLAT_PROT_RW, trapped[p] = 0;
}
static void hook(uint64_t p) { hooked[p / PAGE] = prot[p / PAGE] == PLAT_PROT_READ; }   // still read-only when it copies
static void (*base_hook)(uint64_t) = hook;
static int mem_read_under_locked(uint64_t p) { (void)p; abort(); }
static void mem_base_fill_locked(uint64_t p) { (void)p; abort(); }
static void mem_spill_fill_locked(uint64_t p, int why) { (void)p, (void)why; abort(); }
#include "thaw.inc"
static void set(int lo, int hi, int trap, int pr) {
    for (int p = lo; p < hi; p++)
        trapped[p] = (uint8_t)trap, prot[p] = (uint8_t)pr, meta[p] = EW_FROZEN, mem_early_pages += trap == 2, nbase += trap == 3;
}
static uint64_t bits[PAGES / 64];
static void want(int lo, int hi) { for (int p = lo; p < hi; p++) bits[p / 64] |= 1ull << (p % 64); }
static void show(void) {
    int rw = 1, other = 1;
    for (uint64_t p = 0; p < PAGES; p++) {
        int w = (int)(bits[p / 64] >> (p % 64) & 1);
        if (w && (prot[p] != PLAT_PROT_RW || trapped[p])) rw = 0;
        if (!w && trapped[p] && prot[p] == PLAT_PROT_RW) other = 0;
    }
    printf("rw %d others %d calls %d locks %d watched %d based %d held", rw, other, calls, locks, (int)mem_early_pages, (int)nbase);
    for (int r = 0; r < 4; r++) printf(" %d", thaw_ms[r] == 1001);
}
int main(int argc, char **argv) {
    (void)argc;
    const char *c = argv[1];
    memset(prot, PLAT_PROT_RW, sizeof prot);
    if (!strcmp(c, "clear")) want(3, 9);
    else if (!strcmp(c, "runs")) set(10, 40, 2, 0), set(50, 60, 3, 1), want(12, 20), want(22, 24), want(50, 60);
    else if (!strcmp(c, "mixed")) set(10, 14, 2, 0), set(14, 18, 3, 1), set(18, 20, 1, 0), want(8, 22);
    else if (!strcmp(c, "regions")) set(500, 530, 2, 0), want(505, 520);
    else if (!strcmp(c, "frozen")) {
        memset(prot, PLAT_PROT_READ, 512), frz[0] = 1;
        set(100, 104, 2, 0), want(98, 106);
    } else if (!strcmp(c, "own")) {   // read-only before its watch, not by a freeze
        set(10, 14, 2, 0), meta[12] = PLAT_PROT_READ;
        want(10, 14);
        mem_thaw_pages(0, bits, PAGES);
        printf("%d %d %d %d calls %d", prot[10], prot[11], prot[12], prot[13], calls);
        return 0;
    } else if (!strncmp(c, "ranges", 6)) {   // two submits, each with three ranges over pages 10-15; 12 is a hole
        once_knob = strcmp(c, "ranges-off") != 0;
        prot[12] = 9;
        for (uint64_t fence = 7; fence < 9; fence++) {
            for (int r = 0; r < 3; r++) mem_early_watch((10 + (uint64_t)r) * PAGE, 4 * PAGE, fence, 1);
            int n = 0;
            for (int p = 10; p < 16; p++) n += trapped[p] == 2 && meta[p] >> 8 == fence && mem_lastf[p] == fence && mem_prevf[p] == (fence == 7 ? 0 : 7);
            printf("watched %d asked %d ", n, asked);
        }
        return 0;
    } else {   // a submit's watch of pages 10-19, 15 with a read trap already
        batch_knob = strcmp(c, "watch-off") != 0;
        trapped[15] = 1;
        mem_early_watch(10 * PAGE, 10 * PAGE, 7, 1);
        int n = 0;
        for (int p = 10; p < 20; p++) n += trapped[p] == 2 && prot[p] == PLAT_PROT_NONE && meta[p] >> 8 == 7;
        printf("watched %d %d calls %d page 15 %d", n, (int)mem_early_pages, calls, prot[15]);
        return 0;
    }
    mem_thaw_pages(0, bits, PAGES);
    show();
    if (!strcmp(c, "runs")) for (int p = 50; p < 60; p++) if (!hooked[p]) printf(" hook missed %d", p);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(READ, "static uint8_t *plain;", "// Before a decommit")
        + srccut.function(EARLY, "static int own_prot(")
        + srccut.function(EARLY, "void mem_early_release_run_locked(")
        + srccut.function(BTRAP, "void mem_base_fill_run_locked(")
        + srccut.function(MEMORY, "void mem_thaw_pages(")
        + srccut.function(EARLY, "static void watch_run_locked(")
        + srccut.function(EARLY, "void mem_early_watch(")
    )
    return srccut.build(tmp_path_factory.mktemp("thaw"), HARNESS, {"thaw.inc": cut}, flags=("-std=gnu11", "-Wall"))


@pytest.mark.parametrize(
    ("case", "says"),
    [
        ("clear", "rw 1 others 1 calls 0 locks 0 watched 0 based 0 held 1 0 0 0"),  # nothing trapped: no lock at all
        ("runs", "rw 1 others 1 calls 3 locks 1 watched 20 based 0 held 1 0 0 0"),  # 20 pages, three runs
        (
            "mixed",
            "rw 1 others 1 calls 4 locks 1 watched 0 based 0 held 1 0 0 0",
        ),  # a run of each trap; the read trap page by page
        (
            "regions",
            "rw 1 others 1 calls 2 locks 1 watched 15 based 0 held 1 1 0 0",
        ),  # cut at the region's end (page 512)
        (
            "frozen",
            "rw 1 others 1 calls 2 locks 1 watched 0 based 0 held 1 0 0 0",
        ),  # the region once, its watched run once
        ("own", "2 2 1 2 calls 3"),
        ("watch", "watched 9 9 calls 2 page 15 2"),
        ("watch-off", "watched 9 9 calls 9 page 15 2"),
        # the same pages watched whether a page that several ranges share is looked at once or each time
        ("ranges", "watched 5 asked 3 watched 5 asked 4 "),
        ("ranges-off", "watched 5 asked 5 watched 5 asked 8 "),
    ],
)
def test_protections_change_by_runs(exe: Path, case: str, says: str) -> None:
    r = srccut.run(exe, case)
    assert (r.returncode, r.stdout) == (0, says), r.stderr
