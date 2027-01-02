"""Pages waited for when the game touches them (runtime/core/memory/memory_read.c, MKW_FENCE_LATE_READ), cut from the real
source over a scripted page table:

- a touch by a game thread asks for the bytes and finds the page open with them; by a thread of the runtime, or with
  nobody to ask, the page opens as it is and the epoch moves, so the back end judges the storage again;
- each page gets its own protection back: read-only if it was, or if its write-watch region was frozen meanwhile;
- an early-read watch under the page is set again once the bytes are stored, and not after a thaw;
- a range with a hole, or with a page the GPU is still taking (memory_settle.c), is refused and no page of it changes; a page with a pending read trap gets its bytes first;
- the OS is asked for the pages' state once, not for each page nor each time, until the map changes there;
- a copy by the runtime reads shut pages and leaves them shut.

Usage: uv run pytest tests/runtime/core/memory/test_memory_read.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory_read.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define RT_ADDRESS_LIMIT 0x40000000ull
#define PAGE 0x1000ull
#define BASE 0x10000000ull
#define EW_FROZEN 0xf
enum { PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
#define rt_fatal(...) abort()
static int held;
typedef int PlatMutex;
static PlatMutex frz_lock;
#define plat_mutex_lock(m) (held++ ? abort() : (void)0)
#define plat_mutex_unlock(m) (held--)
static uint8_t map_[RT_ADDRESS_LIMIT / PAGE], *trapped = map_, prot[RT_ADDRESS_LIMIT / PAGE], under = PLAT_PROT_READ;
static int64_t mem_early_pages, mem_read_pages;
static int frozen, calls, pending, self, *tcur = &self;
static void *plat_mem_alloc_lazy(uint64_t n) { return calloc(1, n); }
static int mem_watch_init(void) { return 1; }
static int watched(uint64_t a, uint64_t n) { return a >= BASE && a + n <= RT_ADDRESS_LIMIT; }
static int mem_frozen(uint64_t a) { return (void)a, frozen; }
static uint64_t settling;   // the page that settles, 0 none
static int mem_settling_locked(uint64_t p, int hard) { return hard && p == settling; }
static int mem_early_prot_locked(uint64_t p) { return (void)p, under; }
static void mem_untrap_locked(uint64_t a, uint64_t n) { (void)n, pending++, trapped[a / PAGE] = 0, prot[a / PAGE] = PLAT_PROT_RW; }
static int plat_mem_protect(uint64_t a, uint64_t n, int p) { return calls++, memset(prot + a / PAGE, p, n / PAGE), 1; }
static int asked;
static int plat_mem_state(uint64_t a, uint64_t l, uint64_t *end) {
    for (asked++, *end = a + PAGE; *end < l && prot[*end / PAGE] == prot[a / PAGE]; *end += PAGE) {}
    return prot[a / PAGE];
}
static uint8_t bytes[4 * PAGE];   // what the guest's pages hold, for the copy
#define memcpy(d, s, n) copy(d, (uint64_t)(uintptr_t)(s), n)
static void copy(void *d, uint64_t s, uint64_t n) {
    if (prot[s / PAGE] == PLAT_PROT_NONE || prot[(s + n - 1) / PAGE] == PLAT_PROT_NONE) printf("FAULT ");
    (memcpy)(d, bytes + (s - BASE), n);
}
#include "read.inc"
#undef memcpy
static void show(void) {
    for (int i = 0; i < 4; i++) printf("%d%d ", trapped[BASE / PAGE + i], prot[BASE / PAGE + i]);
}
static int fill_ok(uint64_t a) {
    if (held) abort();
    printf("asked%d ", (int)((a - BASE) / PAGE));
    mem_read_open(BASE, 4 * PAGE), mem_read_stored(BASE, 4 * PAGE);
    return 1;
}
static int fill_no(uint64_t a) { return (void)a, 0; }
int main(int argc, char **argv) {
    (void)argc;
    const char *c = argv[1];
    uint8_t *t = trapped + BASE / PAGE, *p = prot + BASE / PAGE;
    memset(prot, PLAT_PROT_RW, sizeof prot);
    mem_read_hook(!strcmp(c, "cannot") ? fill_no : fill_ok);
    if (!strcmp(c, "own")) p[1] = PLAT_PROT_READ;
    if (!strcmp(c, "under") || !strcmp(c, "thawed")) t[3] = 2, p[3] = PLAT_PROT_NONE, mem_early_pages = 1;
    if (!strcmp(c, "hole")) p[2] = 9;
    if (!strcmp(c, "settling")) settling = BASE + 2 * PAGE;
    if (!strcmp(c, "pending")) t[1] = 1, p[1] = PLAT_PROT_NONE;
    if (!strcmp(c, "asked")) {   // shut and opened three times, then a page given back in between
        for (int i = 0; i < 3; i++) mem_read_arm(BASE, 4 * PAGE), mem_read_open(BASE, 4 * PAGE);
        printf("asked %d ", asked);
        mem_own_changed_locked(BASE + 2 * PAGE, PAGE), p[2] = 9;
        int armed = mem_read_arm(BASE, 4 * PAGE);
        printf("%d asked %d ", armed, asked);
        show();
        return 0;
    }
    printf("%d ", mem_read_arm(BASE + 0x80, 4 * PAGE - 0x100));
    show();
    if (!strcmp(c, "hole") || !strcmp(c, "settling")) return 0;
    if (!strcmp(c, "late")) printf("%d ", mem_read_under_locked(BASE)), under = PLAT_PROT_RW;
    if (!strcmp(c, "frozen")) frozen = 1;
    if (!strcmp(c, "runtime")) tcur = NULL;
    if (!strcmp(c, "copy")) {
        uint8_t out[0x1800];
        for (int i = 0; i < (int)sizeof bytes; i++) bytes[i] = (uint8_t)(i * 7 + i / 4096);
        mem_read_open(BASE + PAGE, 1);
        mem_read_copy_out(out, BASE + 0x900, sizeof out);
        printf("%d ", memcmp(out, bytes + 0x900, sizeof out));
    } else if (!strcmp(c, "thawed")) mem_read_release_locked(BASE + 3 * PAGE), mem_read_stored(BASE, 4 * PAGE);
    else calls = 0, mem_read_fault(BASE + PAGE + 5);
    show();
    printf("shut %d watched %d epoch %u loose %d", (int)mem_read_pages, (int)mem_early_pages, mem_read_epoch(), (int)mem_read_loose());
    if (!strcmp(c, "pending")) printf(" filled %d", pending);
    if (!strcmp(c, "touch")) printf(" calls %d", calls);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("#define UNDER") :].replace("int64_t mem_read_pages;", "")
    return srccut.build(tmp_path_factory.mktemp("memread"), HARNESS, {"read.inc": cut}, flags=("-std=gnu11", "-Wall"))


# pages as trap and protection (0 none, 1 read-only, 2 read-write): 50 is shut, 02 open and read-write
@pytest.mark.parametrize(
    ("case", "says"),
    [
        ("touch", "1 50 50 50 50 asked1 02 02 02 02 shut 0 watched 0 epoch 0 loose 0 calls 1"),
        ("runtime", "1 50 50 50 50 50 02 50 50 shut 3 watched 0 epoch 1 loose 1"),
        ("cannot", "1 50 50 50 50 50 02 50 50 shut 3 watched 0 epoch 1 loose 1"),
        ("own", "1 50 50 50 50 asked1 02 01 02 02 shut 0 watched 0 epoch 0 loose 0"),
        ("frozen", "1 50 50 50 50 asked1 01 01 01 01 shut 0 watched 0 epoch 0 loose 0"),
        ("under", "1 50 50 50 50 asked1 02 02 02 20 shut 0 watched 1 epoch 0 loose 0"),
        ("late", "1 50 50 50 50 15 asked1 20 02 02 02 shut 0 watched 1 epoch 0 loose 0"),
        ("thawed", "1 50 50 50 50 50 50 50 01 shut 3 watched 0 epoch 1 loose 1"),
        ("hole", "0 02 02 09 02"),
        ("settling", "0 02 02 02 02"),  # as with a hole
        ("asked", "asked 1 0 asked 2 02 02 09 02"),  # the OS is asked once a region until the map changes there
        ("pending", "1 50 50 50 50 asked1 02 02 02 02 shut 0 watched 0 epoch 0 loose 0 filled 1"),
        ("copy", "1 50 50 50 50 0 50 02 50 50 shut 3 watched 0 epoch 0 loose 0"),
    ],
)
def test_a_shut_page(exe: Path, case: str, says: str) -> None:
    r = srccut.run(exe, case)
    assert (r.returncode, r.stdout.strip()) == (0, says), r.stderr
