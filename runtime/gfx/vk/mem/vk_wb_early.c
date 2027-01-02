// MKW_WB_EARLY (default 1; 0: all of it at the fence, as before; "ab"): the comparing of a fence's write-backs begins
// before the fence. What the GPU wrote goes back to guest memory once the whole submission is done (written_done ->
// vk_gpu_written -> merge_back), and nearly all of that is finding that a page did not change: 11.3 MiB a frame compared
// for 0.15 MiB changed, 2.2-2.7 ms between the GPU's end and the game being released in a 1-player race on 5 threads
// (Radeon 660M, 02/01/2027), with every other frame thread waiting. But a submission recorded in chunks goes to the GPU in
// parts, the first ones done 10-15 ms before the last, and the last writes only 8-10 % of those bytes (4 players): a range
// whose last writer is an earlier part holds its final bytes as soon as that part is done.
// So the submission's ranges come here with the part of their last writer (vk_exec_par.c), and a thread of its own waits
// for each part and compares its ranges with their bases, as batch_scan does (vk_mem_merge.c): a bit per guest page found
// equal. The fence's callback stops it (vk_wb_early_join) and its write-backs pass over those pages.
// Why a page found equal still is at the fence: no later part writes the range (every chunk notes what it binds again);
// another range over the same bytes has its own base and is compared for itself; the CPU's bytes merged in meanwhile go to
// the shadow and the base alike (merge_in); and a page of a lazy base keeps the base's bytes when guest memory changes
// (vk_mem_lazy.c). A part ends with no more of a barrier to the host than the fence does.
// Grand Prix A/B on that GPU, whose memory is the CPU's too: the game released 0.7 ms sooner, the GPU 0.5 ms longer, the
// frame 0.20 ms shorter (±0.10) at 720 lines and 0.28 (±0.16) at 1080, where the GPU sets its length.
// MKW_WB_EARLY_CHECK=1 (diagnosis): the pages passed over are compared at the fence again; the log counts those that differ.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk_mem_internal.h"

#define JOBS 4          // submissions in flight that were recorded in chunks: one or two a frame
#define STOP_PAGES 15   // the stop flag is read every 16 pages: ~10 us

typedef struct {
    uint64_t addr, size, part;
    uint32_t bits;          // its first word in the job's
    int seen;               // pending writes of the fence over exactly this range
    const PoolRec *pool;
    const uint8_t *mbase;
    LazyBase *lazy;
} EItem;

enum { E_FREE, E_QUEUED, E_RUN, E_DONE };
struct WbEarly {
    uint64_t fence;
    EItem *e;
    int n, cap;
    int32_t *slot;          // open addressing by range, -1 empty
    int nslot, cslot;
    uint64_t *bits;
    int cbits;
    int state;              // we_lock
    int built;              // the table and the bits are this fence's
    volatile int32_t stop;
};

static PlatMutex we_lock = PLAT_MUTEX_INIT;
static PlatCond we_work = PLAT_COND_INIT, we_idle = PLAT_COND_INIT;
static WbEarly jobs[JOBS];
static int we_mode = -1, we_check, we_started;
static volatile int32_t forgotten;   // shadows gone so far: bases may be freed (vk_wb_early_forget)
static volatile int64_t s_jobs, s_full, s_pages, s_same, s_early_bytes, s_late, s_wrong;

int vk_wb_early_on(void) {
    if (we_mode < 0) {
        we_check = rt_knob("WB_EARLY_CHECK", "0") == 1;
        we_mode = rt_knob("WB_EARLY", "1");
    }
    return shadow_live && !mem_fence_early && RT_KNOB_ON(we_mode);
}

static uint32_t range_hash(uint64_t addr, uint64_t size) {
    return (uint32_t)(((addr ^ size * 0x9E3779B97F4A7C15ull) * 0xBF58476D1CE4E5B9ull) >> 32);
}

static EItem *find(const WbEarly *j, uint64_t addr, uint64_t size) {
    uint32_t m = (uint32_t)j->nslot - 1;
    for (uint32_t k = range_hash(addr, size) & m; j->slot[k] >= 0; k = (k + 1) & m) {
        EItem *e = &j->e[j->slot[k]];
        if (e->addr == addr && e->size == size) return e;
    }
    return NULL;
}

static int by_part(const void *a, const void *b) {
    const EItem *x = a, *y = b;
    return x->part != y->part ? (x->part > y->part) - (x->part < y->part) : (x->addr > y->addr) - (x->addr < y->addr);
}

static uint64_t range_pages(uint64_t addr, uint64_t size) { return ((addr + size - 1) >> 12) - (addr >> 12) + 1; }

static void build(WbEarly *j) {
    qsort(j->e, (size_t)j->n, sizeof *j->e, by_part);
    int ns = 64;
    while (ns < 2 * j->n) ns *= 2;
    if (ns > j->cslot) {
        free(j->slot);
        if (!(j->slot = malloc(sizeof *j->slot * (size_t)ns))) rt_fatal("vk: out of memory (early write-backs)");
        j->cslot = ns;
    }
    j->nslot = ns;
    memset(j->slot, 0xff, sizeof *j->slot * (size_t)ns);
    uint32_t words = 0;
    for (int i = 0; i < j->n; i++) {
        EItem *e = &j->e[i];
        e->bits = words, words += (uint32_t)((range_pages(e->addr, e->size) + 63) / 64);
        uint32_t k = range_hash(e->addr, e->size) & (uint32_t)(ns - 1);
        while (j->slot[k] >= 0) k = (k + 1) & (uint32_t)(ns - 1);
        j->slot[k] = i;
    }
    if ((int)words > j->cbits) {
        free(j->bits);
        if (!(j->bits = malloc(sizeof *j->bits * words))) rt_fatal("vk: out of memory (early write-backs)");
        j->cbits = (int)words;
    }
    memset(j->bits, 0, sizeof *j->bits * words);
    // The bases: every part of the fence is with the queue, so every one is made. They stay until the fence's own
    // write-back, which stops this thread first, or until their shadow goes (forgotten, read with pool_lock held).
    plat_mutex_lock_shared(&pool_lock);
    plat_mutex_lock(&shadow_lock);
    spend_take();
    for (int i = 0; i < nspend; i++) {
        if (spend[i].fence != j->fence) continue;
        EItem *e = find(j, spend[i].lo, spend[i].hi - spend[i].lo);
        if (e) e->seen++, e->pool = spend[i].pool, e->mbase = spend[i].mbase, e->lazy = spend[i].lazy;
    }
    plat_mutex_unlock(&shadow_lock);
    plat_mutex_unlock_shared(&pool_lock);
}

static int page_same(const EItem *e, const uint8_t *s, uint64_t o, uint64_t n) {
    uint8_t tmp[4096];
    int r = e->lazy ? lazy_page_base(e->lazy, e->addr + o, s + o, n, tmp) : 1;
    return !r || (r == 1 && !memcmp(s + o, e->mbase + o, n));
}

// pool_lock held shared: the pages of e equal to their base. Not where the CPU's view of the shadow needs invalidating: that
// could drop what a sync is writing there.
static void compare(WbEarly *j, const EItem *e) {
    const pidx_ent *p = pidx_find(&pool_index, e->addr, e->size);
    if (e->seen != 1 || !e->mbase || !e->pool || !p || p->buf != e->pool || e->pool->snc) return;
    if (e->addr < e->pool->import_lo || e->addr + e->size > e->pool->import_hi || e->size > MERGE_MAX) return;
    const uint8_t *s = e->pool->smap + (e->addr - e->pool->import_lo);
    uint64_t k = 0, same = 0, o = 0;
    for (uint64_t x; o < e->size; o = x, k++) {
        if ((k & STOP_PAGES) == STOP_PAGES && __atomic_load_n(&j->stop, __ATOMIC_RELAXED)) break;
        x = ((e->addr + o) & ~0xfffull) + 0x1000 - e->addr;
        if (x > e->size) x = e->size;
        if (page_same(e, s, o, x - o)) j->bits[e->bits + k / 64] |= 1ull << (k % 64), same++;
    }
    plat_add64(&s_pages, (int64_t)k), plat_add64(&s_same, (int64_t)same), plat_add64(&s_early_bytes, (int64_t)o);
}

static void run(WbEarly *j) {
    int32_t gone = __atomic_load_n(&forgotten, __ATOMIC_ACQUIRE);
    build(j);
    j->built = 1;
    uint64_t part = 0;
    for (int i = 0; i < j->n; i++) {
        if (j->e[i].part != part) {
            part = j->e[i].part;
            while (!__atomic_load_n(&j->stop, __ATOMIC_ACQUIRE) && !vk_sync_part_wait_ns(part, 20000000ull)) {}
        }
        if (__atomic_load_n(&j->stop, __ATOMIC_ACQUIRE)) {
            plat_inc64(&s_late);
            return;
        }
        plat_mutex_lock_shared(&pool_lock);
        int ok = __atomic_load_n(&forgotten, __ATOMIC_ACQUIRE) == gone;
        if (ok) compare(j, &j->e[i]);
        plat_mutex_unlock_shared(&pool_lock);
        if (!ok) return;
    }
}

static void we_main(void *arg) {
    (void)arg;
    plat_mutex_lock(&we_lock);
    for (;;) {
        WbEarly *j = NULL;
        for (int i = 0; i < JOBS; i++)
            if (jobs[i].state == E_QUEUED && (!j || jobs[i].fence < j->fence)) j = &jobs[i];
        if (!j) {
            plat_cond_wait(&we_work, &we_lock);
            continue;
        }
        j->state = E_RUN;
        plat_mutex_unlock(&we_lock);
        vk_place_helper();   // the replay thread starts it: by inheritance it had that thread's one processor
        run(j);
        plat_mutex_lock(&we_lock);
        j->state = E_DONE;
        plat_cond_broadcast(&we_idle);
    }
}

void wb_early_log(void) {
    int64_t n = plat_xchg64(&s_jobs, 0);
    if (!n) return;
    rt_log("mem: write-backs compared ahead of their fence since the last line (MKW_WB_EARLY): %lld submissions, %.2f MiB each, %.1f%% of the "
           "pages equal to their base; %lld stopped by the fence before their end, %lld left out (none free)%s",
           (long long)n, (double)plat_xchg64(&s_early_bytes, 0) / 1048576.0 / (double)(n ? n : 1),
           100.0 * (double)plat_xchg64(&s_same, 0) / (double)(__atomic_load_n(&s_pages, __ATOMIC_RELAXED) + 1),
           (long long)plat_xchg64(&s_late, 0), (long long)plat_xchg64(&s_full, 0), we_check ? "; checked" : "");
    plat_xchg64(&s_pages, 0);
    if (we_check)
        rt_log("mem: MKW_WB_EARLY_CHECK: %lld pages passed over that differed at the fence",
               (long long)__atomic_load_n(&s_wrong, __ATOMIC_RELAXED));
}

// The replay thread, before fence is published: the ranges whose last writer is a part before its last.
void vk_wb_early_push(uint64_t fence, const VkWbItem *it, int n) {
    if (n <= 0) return;
    plat_mutex_lock(&we_lock);
    if (!we_started) {
        we_started = plat_thread_spawn(we_main, NULL, "vk wb early", 0) ? 1 : -1;
        rt_log("mem: a fence's write-backs are compared from each part's end on%s (MKW_WB_EARLY)",
               we_started < 0 ? ": off, no thread" : we_mode == 2 ? ", in the B blocks" : "");
    }
    // A job is free once the fence's callbacks ran: they read its bits
    WbEarly *j = NULL;
    uint64_t done = vk_sync_fence_done();
    for (int i = 0; i < JOBS && !j && we_started > 0; i++)
        if (jobs[i].state == E_FREE || (jobs[i].state == E_DONE && jobs[i].fence <= done)) j = &jobs[i];
    if (!j) {
        plat_inc64(&s_full);
        plat_mutex_unlock(&we_lock);
        return;
    }
    while (j->cap < n) vk_mem_grow((void **)&j->e, &j->cap, sizeof *j->e);
    for (int i = 0; i < n; i++) j->e[i] = (EItem){.addr = it[i].addr, .size = it[i].size, .part = it[i].part};
    j->n = n, j->fence = fence, j->built = 0, j->stop = 0, j->state = E_QUEUED;
    plat_cond_signal(&we_work);
    plat_inc64(&s_jobs);
    plat_mutex_unlock(&we_lock);
}

// The completion thread, before fence's write-backs free the bases: the thread is off them when this returns. What it
// found for vk_wb_early_same, NULL when nothing.
const WbEarly *vk_wb_early_join(uint64_t fence) {
    if (!__atomic_load_n(&we_started, __ATOMIC_ACQUIRE)) return NULL;
    WbEarly *j = NULL;
    plat_mutex_lock(&we_lock);
    for (int i = 0; i < JOBS; i++)
        if (jobs[i].fence == fence && jobs[i].state != E_FREE) j = &jobs[i];
    if (j) {
        __atomic_store_n(&j->stop, 1, __ATOMIC_RELEASE);
        if (j->state == E_QUEUED) j->state = E_DONE;   // not begun: nothing to read
        while (j->state == E_RUN) plat_cond_wait(&we_idle, &we_lock);
        if (!j->built) j = NULL;
    }
    plat_mutex_unlock(&we_lock);
    return j;
}

// A bit per guest page from addr's: equal to its base, nothing to write back. NULL: not compared.
const uint64_t *vk_wb_early_same(const WbEarly *j, uint64_t addr, uint64_t size) {
    const EItem *e = j && size ? find(j, addr, size) : NULL;
    return e && e->seen == 1 ? j->bits + e->bits : NULL;
}

void vk_wb_early_forget(void) { __atomic_add_fetch(&forgotten, 1, __ATOMIC_RELEASE); }

// MKW_WB_EARLY_CHECK, at the fence with the bases still there: the pages same says are equal that are not.
void wb_early_check(uint64_t addr, uint64_t size, const uint8_t *s, const uint8_t *base, LazyBase *lazy, const uint64_t *same) {
    if (!we_check || !same) return;
    EItem e = {.addr = addr, .size = size, .mbase = base, .lazy = lazy};
    uint64_t k = 0;
    for (uint64_t o = 0, x; o < size; o = x, k++) {
        x = ((addr + o) & ~0xfffull) + 0x1000 - addr;
        if (x > size) x = size;
        if (!(same[k / 64] >> (k % 64) & 1) || page_same(&e, s, o, x - o)) continue;
        if (plat_inc64(&s_wrong) <= 32)
            rt_log("mem: MKW_WB_EARLY_CHECK: page %#llx of %#llx+%#llx differs from its base at the fence",
                   (unsigned long long)((addr + o) & ~0xfffull), (unsigned long long)addr, (unsigned long long)size);
    }
}
