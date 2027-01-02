// Pages whose bytes the game waits for when it touches them, not at its fence (MKW_FENCE_LATE with MKW_FENCE_LATE_READ,
// gfx/vk/tex/vk_tex_read.c: a texture the GPU is still rendering and the game reads in place). trapped is 5: no access,
// until the back end has stored the GPU's bytes. The first touch by a game thread asks the back end for them (fill) and
// is retried; until they are there the page stays shut, so no other thread reads what it held two frames before. A
// thread of the runtime, or one inside the back end's texture lock, gets the page as it is: it cannot wait there.
//
// A page may be watched by MKW_EARLY_READ too (a 128-byte texture shares its page with what the GPU writes beside it):
// that watch is kept under this one (UNDER) and set again once the bytes are stored, so the retried access then waits
// as that rule says.
#include <string.h>

#include "host.h"
#include "kernel_int.h"
#include "memory_int.h"

#define PAGE 0x1000ull
#define UNDER 0x10

static uint8_t *own;   // per guest page: its protection before (as memory_early.c's meta: EW_FROZEN asks the region) | UNDER
static int (*fill)(uint64_t a);
int64_t mem_read_pages;
static uint32_t epoch;
static uint64_t loose;   // pages opened without their bytes since the last mem_read_loose

void mem_read_hook(int (*fn)(uint64_t a)) { fill = fn; }
uint32_t mem_read_epoch(void) { return __atomic_load_n(&epoch, __ATOMIC_ACQUIRE); }
uint64_t mem_read_loose(void) { return __atomic_exchange_n(&loose, 0, __ATOMIC_RELAXED); }

static int ready(void) {
    static int ok = -1;
    if (ok < 0) ok = mem_watch_init() && (own = plat_mem_alloc_lazy(RT_ADDRESS_LIMIT / PAGE)) != NULL;
    return ok;
}

static int own_prot(uint64_t p) {
    int m = own[p / PAGE] & 0xf;
    return m != EW_FROZEN ? m : mem_frozen(p) ? PLAT_PROT_READ : PLAT_PROT_RW;
}

// The raw protection of page p for the early watch a submission sets on it meanwhile. frz_lock held.
int mem_read_under_locked(uint64_t p) { return (own[p / PAGE] |= UNDER) & 0xf; }

static void shut(uint64_t lo, uint64_t hi) {
    if (lo < hi && !plat_mem_protect(lo, hi - lo, PLAT_PROT_NONE))
        rt_fatal("memory: %#llx+%#llx could not be made inaccessible", (unsigned long long)lo, (unsigned long long)(hi - lo));
}

// frz_lock held: the pages of [lo, hi) that are shut get their protection back, a run at a time.
static uint64_t open_locked(uint64_t lo, uint64_t hi) {
    uint64_t n = 0;
    for (uint64_t a = lo, b; a < hi; a = b) {
        b = a + PAGE;
        if (trapped[a / PAGE] != 5) continue;
        int prot = own_prot(a);
        while (b < hi && trapped[b / PAGE] == 5 && own_prot(b) == prot) b += PAGE;
        if (!plat_mem_protect(a, b - a, prot))
            rt_fatal("memory: %#llx+%#llx kept no access", (unsigned long long)a, (unsigned long long)(b - a));
        memset(trapped + a / PAGE, 0, (b - a) / PAGE);
        n += (b - a) / PAGE;
    }
    mem_read_pages -= (int64_t)n;
    return n;
}

// What page p, with no trap, goes back to: EW_FROZEN for read-write, apart from our own freeze; its protection; -1 for a
// hole. frz_lock held. The OS is asked once for each 2 MiB until the map changes there (mem_own_changed_locked): on
// Windows the question walks the page tables to the end of the run of equal pages (patches.c: 5 us for 2 MiB, 195 for
// 64), and asked for each page of two textures it took 5.8 ms of every fence of a GTX 1050 Ti (flatew4, 02/01/2027).
static uint8_t *plain;   // per guest page: 1 seen so

int mem_own_locked(uint64_t p) {
    if (!plain && !(plain = plat_mem_alloc_lazy(RT_ADDRESS_LIMIT / PAGE))) rt_fatal("memory: no table of the pages' state");
    if (plain[p / PAGE]) return EW_FROZEN;
    uint64_t hi = (p & ~((2ull << 20) - 1)) + (2ull << 20), end;
    int st = plat_mem_state(p, hi, &end);
    if (st != PLAT_PROT_RW && !(st == PLAT_PROT_READ && mem_frozen(p))) return st == PLAT_PROT_READ ? st : -1;
    memset(plain + p / PAGE, 1, ((end < hi ? end : hi) - p) / PAGE);
    return EW_FROZEN;
}

// Before a decommit or a guest protection of [a, a+n).
void mem_own_changed_locked(uint64_t a, uint64_t n) {
    if (plain && n && a < RT_ADDRESS_LIMIT)
        memset(plain + a / PAGE, 0, ((a + n < RT_ADDRESS_LIMIT ? a + n : RT_ADDRESS_LIMIT) + PAGE - 1) / PAGE - a / PAGE);
}

int mem_read_arm(uint64_t a, uint64_t n) {
    if (!n || !watched(a, n) || !ready()) return 0;
    uint64_t lo = a & ~(PAGE - 1), hi = (a + n + PAGE - 1) & ~(PAGE - 1), from = lo;
    int ok = 1;
    plat_mutex_lock(&frz_lock);
    for (uint64_t p = lo; ok && p < hi; p += PAGE) {
        uint8_t t = trapped[p / PAGE];
        if (mem_settling_locked(p, 1)) ok = 0;   // the GPU is taking it: waited for at the fence
        if (!ok || t == 2 || t == 5) continue;
        if (t) mem_untrap_locked(p, PAGE);   // its pending bytes first
        ok = mem_own_locked(p) >= 0;
    }
    for (uint64_t p = lo; ok && p < hi; p += PAGE) {
        uint8_t t = trapped[p / PAGE];
        if (t == 5) {
            shut(from, p), from = p + PAGE;
            continue;
        }
        if (t == 2) own[p / PAGE] = (uint8_t)(mem_early_prot_locked(p) | UNDER), mem_early_pages--;
        else own[p / PAGE] = (uint8_t)mem_own_locked(p);
        __atomic_store_n(&trapped[p / PAGE], 5, __ATOMIC_RELEASE);   // before the protection: a fault finds it
        mem_read_pages++;
    }
    if (ok) shut(from, hi);
    plat_mutex_unlock(&frz_lock);
    return ok;
}

int mem_read_armed(uint64_t a, uint64_t n) {
    if (!own || !n || !__atomic_load_n(&mem_read_pages, __ATOMIC_RELAXED)) return 0;
    for (uint64_t p = a & ~(PAGE - 1); p < a + n; p += PAGE)
        if (__atomic_load_n(&trapped[p / PAGE], __ATOMIC_RELAXED) == 5) return 1;
    return 0;
}

void mem_read_open(uint64_t a, uint64_t n) {
    if (!own || !n) return;
    plat_mutex_lock(&frz_lock);
    open_locked(a & ~(PAGE - 1), (a + n + PAGE - 1) & ~(PAGE - 1));
    plat_mutex_unlock(&frz_lock);
}

// The bytes of [a, a+n) are stored: the early watches under its pages are set again.
void mem_read_stored(uint64_t a, uint64_t n) {
    if (!own || !n) return;
    plat_mutex_lock(&frz_lock);
    for (uint64_t p = a & ~(PAGE - 1); p < a + n; p += PAGE) {
        if (!(own[p / PAGE] & UNDER) || trapped[p / PAGE]) continue;
        own[p / PAGE] = 0;
        if (mem_settling_locked(p, 1)) continue;   // mem_settle_end sets it
        trapped[p / PAGE] = 2, mem_early_pages++;
        shut(p, p + PAGE);
    }
    plat_mutex_unlock(&frz_lock);
}

// A thaw, a mapping change or a thread that cannot wait takes page p as it is.
void mem_read_release_locked(uint64_t p) {
    uint64_t n = open_locked(p, p + PAGE);
    if (!n) return;
    own[p / PAGE] = 0;
    __atomic_add_fetch(&epoch, 1, __ATOMIC_RELEASE);
    __atomic_add_fetch(&loose, n, __ATOMIC_RELAXED);
}

void mem_read_fault(uint64_t a) {
    if (tcur && fill && fill(a)) return;
    plat_mutex_lock(&frz_lock);
    if (trapped[a / PAGE] == 5) mem_read_release_locked(a & ~(PAGE - 1));
    plat_mutex_unlock(&frz_lock);
}

// mem_copy_out where no read goes through a protection (Windows): the shut pages are read-only for the copy, under
// frz_lock, so a game thread that touches one meanwhile finds it shut again once it gets the lock.
void mem_read_copy_out(void *dst, uint64_t a, uint64_t n) {
    for (uint64_t x = a, y; x < a + n; x = y) {
        plat_mutex_lock(&frz_lock);
        int in = trapped[x / PAGE] == 5;
        for (y = (x & ~(PAGE - 1)) + PAGE; y < a + n && (trapped[y / PAGE] == 5) == in; y += PAGE) {}
        uint64_t lo = x & ~(PAGE - 1), hi = y;
        if (y > a + n) y = a + n;
        if (in) {
            if (!plat_mem_protect(lo, hi - lo, PLAT_PROT_READ)) rt_fatal("memory: %#llx kept no access", (unsigned long long)lo);
            memcpy((uint8_t *)dst + (x - a), (const void *)(uintptr_t)x, y - x);
            shut(lo, hi);
        }
        plat_mutex_unlock(&frz_lock);
        if (!in) memcpy((uint8_t *)dst + (x - a), (const void *)(uintptr_t)x, y - x);
    }
}
