"""A region the GPU reads as host memory is not frozen read-only (mem_freeze_hold, runtime/core/memory/memory.c).

Why: Mesa on Linux looks the imported pages up again for each submission and asks for writing, so one read-only page
makes the kernel refuse the submission: "The CS has been rejected (-1)", "upload submit failed (-4)", game over
(Radeon 660M, 25/12/2026: a pool imported because its copy did not fit, frozen while idle). The real driver's side is
`mkw --probe-vkmem`, its frozen import part.

Usage: uv run pytest tests/runtime/core/memory/test_memory_freeze.py
"""

from pathlib import Path

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define RT_ADDRESS_LIMIT (8ull << 21)
#define FRZ_SHIFT 21
#define FRZ_SIZE (1ull << FRZ_SHIFT)
#define FRZ_HOLD_MS 5000u
#define PAGE 0x1000ull
enum { PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
enum { PLAT_MEM_FREE = -2, PLAT_MEM_RESERVED = -1 };
#define plat_mutex_lock(m) ((void)0)
#define plat_mutex_unlock(m) ((void)0)
#define rt_fatal(...) abort()
#define plat_inc32(p) (++*(p))
#define plat_dec32(p) (--*(p))
#define plat_inc64(p) (++*(p))
static volatile uint8_t frz[8];
static uint16_t no_frz[8];
static uint32_t thaw_ms[8];
static volatile int32_t nfrz;
static volatile int64_t frz_count[4];
static int prot[8] = {2, 2, 2, 2, 2, 2, 2, 2};   /* a region's pages share one */
static uint32_t now = 100000;
static uint32_t plat_now_ms(void) { return now; }
// A write-back may refresh a timestamp without frz_lock. Count atomic accesses to this region in the locked paths.
static int reads, writes;
#define __atomic_load_n(p, order) (reads += (void *)(p) == (void *)&thaw_ms[4], __atomic_load_n(p, order))
#define __atomic_store_n(p, v, order) (writes += (void *)(p) == (void *)&thaw_ms[4], __atomic_store_n(p, v, order))
static int watched(uint64_t a, uint64_t n) { return a + n <= RT_ADDRESS_LIMIT; }
static int plat_mem_state(uint64_t a, uint64_t limit, uint64_t *end) { *end = limit; return prot[a >> FRZ_SHIFT]; }
static int plat_mem_protect(uint64_t a, uint64_t n, int p) { (void)n; prot[a >> FRZ_SHIFT] = p; return 1; }
#include "freeze.inc"
static int bad;
#define EXPECT(x) do { if (!(x)) printf("FAIL line %d: %s\n", __LINE__, #x), bad++; } while (0)
#define R(k) ((uint64_t)(k) << FRZ_SHIFT)
int main(void) {
    EXPECT(mem_freeze(R(1)) && prot[1] == PLAT_PROT_READ && nfrz == 1);
    mem_freeze_hold(R(1) + 0x5000, FRZ_SIZE, 1);        /* a pool over the end of region 1 and the start of 2 */
    EXPECT(prot[1] == PLAT_PROT_RW && !mem_frozen(R(1)) && nfrz == 0);
    EXPECT(!mem_freeze(R(1)) && !mem_freeze(R(2)) && prot[1] == PLAT_PROT_RW && prot[2] == PLAT_PROT_RW);
    EXPECT(mem_freeze(R(3)) && mem_freeze(R(0)));       /* its neighbours still freeze */
    mem_freeze_hold(R(2) + 0x8000, 0x1000, 1);          /* a second pool in region 2 */
    mem_freeze_hold(R(1) + 0x5000, FRZ_SIZE, 0);
    EXPECT(mem_freeze(R(1)) && !mem_freeze(R(2)));      /* held until the last one goes */
    mem_freeze_hold(R(2) + 0x8000, 0x1000, 0);
    EXPECT(mem_freeze(R(2)));
    now = UINT32_MAX - 100;   // the hold spans the timer wrapping
    thaw_locked(4, 2);
    EXPECT(writes == 1);
    now += FRZ_HOLD_MS - 1;
    EXPECT(!mem_freeze(R(4)) && reads == 1);
    now++;
    EXPECT(mem_freeze(R(4)) && reads == 2);
    printf(bad ? "bad\n" : "ok\n");
    return bad;
}
"""


def test_a_held_region_is_not_frozen(tmp_path: Path) -> None:
    functions = ("static void thaw_locked(", "static int freeze_locked(", "int mem_freeze(", "void mem_freeze_hold(",
                 "int mem_frozen(")  # fmt: skip
    cut = "".join(srccut.function(SOURCE, f) for f in functions)
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"freeze.inc": cut}, "freeze", ("-std=gnu11", "-Wall")))
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stdout + out.stderr
