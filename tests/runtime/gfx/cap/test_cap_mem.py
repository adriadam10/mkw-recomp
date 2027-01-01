"""What a capture replay writes into the guest's memory (runtime/gfx/cap/cap_mem.c), cut from the real source:

- a page restored or zeroed is released from its trap first, written, and marked after its bytes (MKW_PAGE_MARKS):
  without the mark the GPU kept its copy, and a replay drew frames two behind the game's (22/12/2026).
- a run's second capture starts from the whole memory again, not from what changed since the first (30/12/2026).

Usage: uv run pytest tests/runtime/gfx/cap/test_cap_mem.py
"""

from __future__ import annotations

from pathlib import Path
import re

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/gfx/cap/cap_mem.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static uint8_t page[64];
static uint64_t base(void) { return (uint64_t)(uintptr_t)page; }
static void mem_untrap(uint64_t a, uint64_t n) { printf("untrap %d+%d ", (int)(a - base()), (int)n); }
static void cap_mem_commit(uint64_t a, uint64_t n) { printf("commit %d+%d ", (int)(a - base()), (int)n); }
static void mem_mark(uint64_t a, uint64_t n) { printf("mark %d+%d holds %d\n", (int)(a - base()), (int)n, page[8]); }
#include "mem.inc"
int main(void) {
    static const uint8_t data[16] = {7, 7, 7, 7};
    page[8] = 1;
    cap_mem_restore(data, base() + 8, 16);
    cap_mem_zero(base() + 8, 16);
    return 0;
}
"""


def test_restored_and_zeroed_pages_are_marked_after_their_bytes(tmp_path: Path) -> None:
    cut = "".join(srccut.function(SOURCE, f"void {f}(") for f in ("cap_mem_restore", "cap_mem_zero"))
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"mem.inc": cut}))
    assert out.stdout.splitlines() == [
        "untrap 8+16 commit 8+16 mark 8+16 holds 7",
        "untrap 8+16 commit 8+16 mark 8+16 holds 0",
    ], out.stderr


CAPTURES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_fatal(...) (fprintf(stderr, __VA_ARGS__), exit(3))
typedef struct { uint64_t base, size; } RtRange;
typedef struct { RtRange heap, alias, stack; } RtGuestLayout;
typedef struct { RtRange modules[1]; int nmodules; } RtGame;
enum { PLAT_MEM_FREE = -2, PLAT_MEM_RESERVED, PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
enum { CAP_MEM = 2, CAP_ZERO };
typedef struct CapOut CapOut;
#define SIZE (2ull << 20)
static uint8_t room[5 * SIZE];   // the game's module, stack, heap and alias region, a whole chunk each
static RtGuestLayout layout;
static RtGame game;
static const RtGuestLayout *mem_layout(void) { return &layout; }
static const RtGame *rt_game(void) { return &game; }
static int plat_mem_state(uint64_t a, uint64_t lim, uint64_t *end) { return (void)a, *end = lim, PLAT_PROT_RW; }
static uint64_t plat_mem_populated(uint64_t a, uint64_t n, uint64_t (*runs)[2], int max) {
    return (void)max, runs[0][0] = a, runs[0][1] = a + n, 1;
}
static int mem_trapped(uint64_t a) { return (void)a, 0; }
static void mem_hold_layout(void) {}
static void mem_release_layout(void) {}
typedef int PlatThread;
static PlatThread *plat_thread_new(void (*f)(void *), void *arg, const char *name) { return (void)name, f(arg), NULL; }
static void plat_thread_join(PlatThread *t) { (void)t; }
static int plat_mem_reserve(uint64_t a, uint64_t n, int f) { return (void)a, (void)n, (void)f, 1; }
static int plat_mem_commit(uint64_t a, uint64_t n) { return (void)a, (void)n, 1; }
static void plat_mem_protect(uint64_t a, uint64_t n, int p) { (void)a, (void)n, (void)p; }
static void mem_untrap(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void mem_mark(uint64_t a, uint64_t n) { (void)a, (void)n; }
static void cap_out(CapOut *o, uint32_t type, const void *h, size_t hn, const void *p, size_t n) {
    const uint64_t *r = h;
    (void)o, (void)hn, (void)p, (void)n;
    printf(" %s%d", type == CAP_ZERO ? "zero " : "", (int)((r[0] - layout.heap.base) / 4096));
}
#include "capmem.inc"
int main(void) {
    RtRange *r[] = {&game.modules[0], &layout.stack, &layout.heap, &layout.alias};
    uint64_t at = ((uint64_t)(uintptr_t)room + SIZE - 1) & ~(SIZE - 1);
    for (int i = 0; i < 4; i++) *r[i] = (RtRange){at + (uint64_t)i * SIZE, SIZE};
    game.nmodules = 1;
    uint8_t *heap = (uint8_t *)(uintptr_t)layout.heap.base;
    heap[3 * 4096] = heap[5 * 4096] = 1;
    printf("first:"), cap_mem_snapshot(NULL);
    heap[7 * 4096] = 1, heap[5 * 4096] = 0;
    printf("\nthen:"), cap_mem_delta(NULL);
    printf("\nsecond:"), cap_mem_snapshot(NULL);
    heap[9 * 4096] = 1;
    printf("\nthen:"), cap_mem_delta(NULL);
    printf("\n");
    return 0;
}
"""


def test_a_second_capture_of_a_run_has_all_the_memory(tmp_path: Path) -> None:
    body = re.sub(r'^#include ".*\n', "", SOURCE.read_text(encoding="utf-8"), flags=re.M)
    out = srccut.run(srccut.build(tmp_path, CAPTURES, {"capmem.inc": body}))
    assert out.stdout.splitlines() == ["first: 3 5", "then: zero 5 7", "second: 3 7", "then: 9"], out.stderr
