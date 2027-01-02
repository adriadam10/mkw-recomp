// Pages whose protection must not change: memory the GPU has just imported, until the driver is done taking it. Windows
// pins the pages of an import behind vkAllocateMemory's back: one made inaccessible, or only read-only, before that is
// over loses the device. The queue's next call never returns and the driver gives the GPU up 10 to 30 s later, with
// every command finished and no address to blame (GTX 1050 Ti, 582.66: 5 starts of 5 with MKW_GAME_AHEAD, whose
// early-read watches go on those pages at the next submit, and none of 3 without watches; za1-3, zb1-3, 02/01/2027).
// The same without the game, 1 MiB an import: a page shut, or made read-only, right after the import loses it in 0.3 s;
// shut once the GPU is done with a submission made after the import, 2,200 imports go by.
//
// So while a page settles no early-read watch (memory_early.c) and no texture's read trap (memory_read.c) goes on it, and
// its write-watch regions are not frozen (memory.c mem_freeze_hold). Linux's drivers take the pages in the call: there
// only the watches stay off, while a pool's storage is being made (lazy_back, hard 0). A texture refused its trap makes the
// fence wait for the whole frame and drops the frame's other traps, and with that on Linux too the game read the ground
// under the camera stale for one frame about once a race (9 times in 9 races against 1 in 12; 660M, jset1 to jfin4).
#include "host.h"
#include "memory_int.h"

#define PAGE 0x1000ull

#define HARD 16
static uint8_t *over;    // frz_lock: per guest page, the ranges over it: 1 each, HARD a hard one (mapped lazily)
static int64_t nover;    // frz_lock: their sum

int mem_settling_locked(uint64_t p, int hard) { return nover && over[p / PAGE] >= (hard ? HARD : 1); }

static void count(uint64_t a, uint64_t n, int by) {
    uint64_t end = a + n < RT_ADDRESS_LIMIT ? a + n : RT_ADDRESS_LIMIT;
    plat_mutex_lock(&frz_lock);
    if (!over && !(over = plat_mem_alloc_lazy(RT_ADDRESS_LIMIT / PAGE))) rt_fatal("memory: no table of the pages that settle");
    for (uint64_t p = a & ~(PAGE - 1); p < end; p += PAGE) over[p / PAGE] = (uint8_t)(over[p / PAGE] + by), nover += by;
    plat_mutex_unlock(&frz_lock);
}

// From here to mem_settle_end, [a, a+n) keeps the protection it has; hard 0: no early-read watch goes there, no more (ranges
// may overlap, fewer than 16 over a page). The caller thaws it after this.
void mem_settle_begin(uint64_t a, uint64_t n, int hard) {
    if (!n || a >= RT_ADDRESS_LIMIT) return;
    count(a, n, hard ? HARD : 1);
    if (hard) mem_freeze_hold(a, n, 1);
}

// The watches of submits the GPU is not done with are set where they could not be.
void mem_settle_end(uint64_t a, uint64_t n, int hard) {
    if (!n || a >= RT_ADDRESS_LIMIT) return;
    count(a, n, hard ? -HARD : -1);
    if (hard) mem_freeze_hold(a, n, 0);
    mem_early_rearm(a, n);
}
