// MKW_EARLY_SUBMASK (default 1 with the early-read waits; 0 off, "ab": used in the B blocks): which 64-byte pieces a
// submit writes, from its submit (gfx/nvn/api/nvn_subw.c), for the early-read waits of memory_early.c. The replay's
// mask (mem_early_gpu_wrote) comes when it records the writer, after the game's read in 98 % of the waits with the
// game ahead (sim2-piece35). A submit whose writes are all known (nvn_subw.c tells the unknown ones apart) has its
// fence kept in a ring: for it, a page it has no piece of is not written by it at all.
#include <stdint.h>

#include "cfg.h"
#include "host.h"
#include "memory_int.h"

#define PAGE 0x1000ull
#define RING 1024

typedef struct { uint64_t f[2], m[2]; } SMask;   // per guest page: the two newest known submits writing it
static SMask *smask;
static uint64_t ring[RING];   // fence % RING: the fence when all its writes are known
static PlatMutex sm_lock = PLAT_MUTEX_INIT;
static int mode = -1;

int mem_early_sub_mode(void) {
    if (mode < 0) {
        int m = mem_early_waits() ? rt_knob("EARLY_SUBMASK", "1") : 0;
        if (m && !(smask = plat_mem_alloc(RT_ADDRESS_LIMIT / PAGE * sizeof *smask))) m = 0;
        rt_log("mem: what a submit writes is known at the submit for the early-read waits %s (MKW_EARLY_SUBMASK)",
               m == 2 ? "in the B blocks" : m ? "on" : "off");
        __atomic_store_n(&mode, m, __ATOMIC_RELEASE);
    }
    return mode;
}

static uint64_t bits_of(uint64_t p, uint64_t a, uint64_t end) {   // the pieces of page p that [a, end) covers
    uint64_t lo = p > a ? p : a, hi = p + PAGE < end ? p + PAGE : end;
    unsigned first = (unsigned)(lo % PAGE / 64), last = (unsigned)((hi - 1) % PAGE / 64);
    return (~0ull >> (63 - last)) & (~0ull << first);
}

void mem_early_sub_wrote(const uint64_t *r, int n, uint64_t fence) {
    if (mem_early_sub_mode() <= 0 || !fence) return;
    plat_mutex_lock(&sm_lock);
    for (int i = 0; i < n; i++) {
        uint64_t a = r[2 * i], end = a + r[2 * i + 1];
        if (a >= RT_ADDRESS_LIMIT) continue;
        if (end > RT_ADDRESS_LIMIT || end < a) end = RT_ADDRESS_LIMIT;
        for (uint64_t p = a & ~(PAGE - 1); p < end; p += PAGE) {
            SMask *s = &smask[p / PAGE];
            if (s->f[0] != fence) {
                if (fence < s->f[0]) continue;   // submits come in fence order; never expected
                s->f[1] = s->f[0], s->m[1] = s->m[0], s->f[0] = fence, s->m[0] = 0;
            }
            s->m[0] |= bits_of(p, a, end);
        }
    }
    __atomic_store_n(&ring[fence % RING], fence, __ATOMIC_RELEASE);
    plat_mutex_unlock(&sm_lock);
}

// 1 and *bits the pieces of page p fence w writes, when its submit knew all its writes and the knob is on for this
// block; 0 unknown.
int mem_early_sub_bits(uint64_t p, uint64_t w, uint64_t *bits) {
    int m = mode;
    if (m <= 0 || !RT_KNOB_ON(m) || !w || __atomic_load_n(&ring[w % RING], __ATOMIC_ACQUIRE) != w) return 0;
    plat_mutex_lock(&sm_lock);
    const SMask *s = &smask[p / PAGE];
    int known = 1;
    if (s->f[0] == w) *bits = s->m[0];
    else if (s->f[1] == w) *bits = s->m[1];
    else if (w > s->f[1]) *bits = 0;   // newer than the older slot and not in either: it writes nothing here
    else known = 0;                    // pushed out by newer writers
    plat_mutex_unlock(&sm_lock);
    return known;
}

// ---------------------------------------------------------------- MKW_EARLY_PART
// MKW_EARLY_PART (default 0; with MKW_EARLY_READ=3 and MKW_EARLY_SUBMASK, a measurement): an early read of a page waits
// for the part of the writer's submission that holds the page's last write, not for the whole submission. With the
// frame wait a frame late (MKW_FENCE_LATE) the shadow cascades' page (read by exe+0x52957 every frame) waited for the
// whole of the newest frame, ~37 ms a read wait (w60fw), while its writers are dispatches near the start of a
// submission of thousands of ops (w60wp, w60ep4: ops ~1100-1300). Here: the pages such reads waited for (candidates);
// for each part the replay sends (vk_sync_split_with), those its walk of the submission (gfx/vk/exec/vk_exec_early.c)
// shows final there get their mirror's write-back at the part's end (vk_mem_mmerge.c mmerge_early), and the part's
// value is published for them; the read waits for that value, else for the submission as before.

#define PCAND 32
static struct { uint64_t page, fence, value, used; } cand[PCAND];   // pc_lock
static uint64_t cand_clock, cand_rows;   // rows: pages taken at their submit
static PlatMutex pc_lock = PLAT_MUTEX_INIT;
static PlatCond pc_cv = PLAT_COND_INIT;
static int (*part_wait_fn)(uint64_t value, uint64_t timeout_ns), (*gpu_wait_fn)(uint64_t fence, uint64_t timeout_ns);
static int64_t pw_n[2], pw_ns[2], pw_back[2], pw_back_ns[2];   // [rt_ab()]: per MKW_AB block kind
static uint64_t joined[RING][2];   // fence % RING: a fence and the one that carries its ops
static int cand_find(uint64_t page);   // pc_lock: part waits, their time, and reads that waited for the whole submission

void mem_early_set_part(int (*part_wait)(uint64_t value, uint64_t timeout_ns), int (*gpu_wait)(uint64_t, uint64_t)) {
    part_wait_fn = part_wait, gpu_wait_fn = gpu_wait;
}

// MKW_EARLY_READ_DRY=diff: the GPU at fence itself, not its completion (the page then is the submission's own: by the
// time the completion thread counts fence done, the next submission's part may have merged its own bytes there)
// Returns the fence page's part is published for then (newer than fence: the next submission's may be in the page).
uint64_t mem_early_part_gpu(uint64_t page, uint64_t fence) {
    if (gpu_wait_fn) gpu_wait_fn(fence, 500000000ull);
    plat_mutex_lock(&pc_lock);
    int i = cand_find(page);
    uint64_t f = i >= 0 ? cand[i].fence : 0;
    plat_mutex_unlock(&pc_lock);
    return f;
}

int mem_early_part_on(void) {
    static int on = -1;
    if (on < 0) {
        int v = mem_early_sub_mode() > 0 ? rt_knob("EARLY_PART", rt_ahead()) : 0;
        if (v) rt_log("mem: an early read waits for the part of the submission with the page's last write%s (MKW_EARLY_PART)",
                      v == 2 ? " in the B blocks" : "");
        __atomic_store_n(&on, v, __ATOMIC_RELEASE);
    }
    return on;
}

static int cand_find(uint64_t page) {   // pc_lock
    for (int i = 0; i < PCAND; i++)
        if (cand[i].page == page) return i;
    return -1;
}

static int cand_take(uint64_t page) {   // pc_lock: page's place, the least recently read one's for a new page
    int i = cand_find(page);
    if (i < 0) {
        i = 0;
        for (int k = 1; k < PCAND; k++)
            if (cand[k].used < cand[i].used) i = k;
        cand[i].page = page, cand[i].fence = cand[i].value = 0;
    }
    cand[i].used = ++cand_clock;
    return i;
}

// The submit that writes page: a candidate before any read of it (memory_early.c mem_early_watch). 1 when it is one now.
int mem_early_part_add(uint64_t page) {
    int on = mem_early_part_on();
    if (on <= 0 || !RT_KNOB_ON(on)) return 0;
    plat_mutex_lock(&pc_lock);
    cand_take(page), cand_rows++;
    plat_mutex_unlock(&pc_lock);
    return 1;
}

// The replay, sending a part: the candidate pages, at most max.
int mem_early_part_pages(uint64_t *pages, int max, uint64_t fence) {
    int n = 0;
    plat_mutex_lock(&pc_lock);
    for (int i = 0; i < PCAND && n < max; i++)
        if (cand[i].page && cand[i].fence != fence) pages[n++] = cand[i].page;
    plat_mutex_unlock(&pc_lock);
    return n;
}

// The replay: fence's last write of page is in the part that signals value, its write-back at that part's end.
void mem_early_part_pub(uint64_t page, uint64_t fence, uint64_t value) {
    plat_mutex_lock(&pc_lock);
    int i = cand_find(page);
    if (i >= 0) cand[i].fence = fence, cand[i].value = value;
    plat_cond_broadcast(&pc_cv);
    plat_mutex_unlock(&pc_lock);
}

// The game's submit, in queue order. The queues' submissions that wait for each other's events reach the replay as one
// stream under the first one's fence (nvn_qorder.c), and its parts publish for that one. The race reads each frame a page
// its other queue writes: asked for by its own fence no part ever matched, and it waited for the whole frame, 9.3 ms
// (ln1, 02/01/2027).
void mem_early_joined(uint64_t fence, uint64_t stream) {
    uint64_t *j = joined[fence % RING];
    __atomic_store_n(&j[0], 0, __ATOMIC_RELEASE);
    __atomic_store_n(&j[1], stream, __ATOMIC_RELEASE);
    __atomic_store_n(&j[0], fence, __ATOMIC_RELEASE);
}

static uint64_t stream_of(uint64_t fence) {
    const uint64_t *j = joined[fence % RING];
    if (__atomic_load_n(&j[0], __ATOMIC_ACQUIRE) != fence) return fence;
    uint64_t s = __atomic_load_n(&j[1], __ATOMIC_ACQUIRE);
    return __atomic_load_n(&j[0], __ATOMIC_ACQUIRE) == fence ? s : fence;
}

// The read's wait (mem_early_wait): for page's part of fence once published, until fence is done otherwise. 1 when it
// waited for a part; 0 when the caller waits for fence (not published before fence's end, or off).
int mem_early_part_wait(uint64_t page, uint64_t fence, uint64_t (*done)(void),
                        int (*fwait)(uint64_t value, uint64_t timeout_ns)) {
    int on = mem_early_part_on();   // "ab": the A blocks wait for the whole submission
    if (on <= 0 || !RT_KNOB_ON(on) || !part_wait_fn || !done || !fwait) return 0;
    uint64_t t0 = plat_now_ns(), v = 0;
    fence = stream_of(fence);
    plat_mutex_lock(&pc_lock);
    int i = cand_take(page);
    while (!(cand[i].page == page && cand[i].fence == fence && (v = cand[i].value)) && done() < fence &&
           plat_now_ns() - t0 < 500000000ull)
        plat_cond_wait_ns(&pc_cv, &pc_lock, 200000);   // a publication wakes it; the fence's end is polled
    plat_mutex_unlock(&pc_lock);
    if (v) {
        if (fence > 1) fwait(fence - 1, 500000000ull);   // the submissions before: their write-backs and callbacks
        part_wait_fn(v, 500000000ull);
    }
    plat_mutex_lock(&pc_lock);
    int b = rt_ab() != 0;
    if (v) pw_n[b]++, pw_ns[b] += (int64_t)(plat_now_ns() - t0);
    else pw_back[b]++, pw_back_ns[b] += (int64_t)(plat_now_ns() - t0);
    if (pw_n[0] + pw_back[0] + pw_n[1] + pw_back[1] >= 600) {
        for (int k = 0; k < 2; k++)
            if (pw_n[k] + pw_back[k])
                rt_log("mem: early reads that waited for their part %lld, %.2f ms a wait; for the whole submission "
                       "%lld, %.2f ms a wait%s (MKW_EARLY_PART)", (long long)pw_n[k], pw_n[k] ? pw_ns[k] / 1e6 / (double)pw_n[k] : 0.0,
                       (long long)pw_back[k], pw_back[k] ? pw_back_ns[k] / 1e6 / (double)pw_back[k] : 0.0, k ? " (MKW_AB B blocks)" : cfg_get("MKW_AB") ? " (MKW_AB A blocks)" : "");
        rt_log("mem: pages made candidates at their submit, no recent one wrote them: %llu (MKW_EARLY_PART)",
               (unsigned long long)cand_rows);
        cand_rows = 0, pw_n[0] = pw_n[1] = pw_ns[0] = pw_ns[1] = pw_back[0] = pw_back[1] = pw_back_ns[0] = pw_back_ns[1] = 0;
    }
    plat_mutex_unlock(&pc_lock);
    return v != 0;
}
