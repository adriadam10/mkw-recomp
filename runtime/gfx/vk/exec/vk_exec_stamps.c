// MKW_STAMPS_LATE (default 1, only read with the game a frame ahead, MKW_FENCE_LATE; 0: left as the submit wrote them): the
// timestamps of a frame the game is told is done while the GPU still has it.
//
// The game times each frame's GPU work with two timestamp reports, its start and its end, and moves the scene's resolution
// with it: main+0x773c takes their difference as a share of 16.67 ms, and main+0x36390 (1.0.0) raises or lowers the scale
// by how far that is from its goal. Ours are written at the submit and moved to the GPU's end when it gets there
// (vk_exec_xfer.c, MKW_REPORT_GPU_END). A frame ahead, the game read them in between: none moved, or the start alone. The
// time it got went up and down with no change in the work, and the scale with it: on a GTX 1050 Ti, two players, every
// render target of another size each few frames, ~8 images a frame made and dropped on the replay thread, and 42 ms a
// frame against 27 (s2a, s2b, 02/01/2027).
//
// So when the game is let go on, all the reports of that frame move as one, the last of them to now: the distances stay the
// submit's, which is what it reads behind the GPU too, and the frame ended when the game was told so, which is also what
// its choice of present interval counts (main+0x13e174). With the GPU's work in them (MKW_REPORT_GPU_BUSY) each goes where
// its address was the last time the GPU got there (the game has three sets in turn), and what the GPU then says of this
// one is kept for the next time, and not written.
#include <stdint.h>
#include <stdlib.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_exec.h"
#include "vk_sync_ts.h"
#include "platform/platform.h"

// A race reports 27 to 45 times a frame, each to one of three addresses in turn (dsm0, s1a, 02/01/2027). With room for 64
// and 32 the frame's end had lost what it was away by when it came to be given, and its start had not: an end before its
// start, which the game read as 1e14 % of a frame, and its scale went to the least.
#define REPS 512     // reports of the last submissions
#define PLACES 512   // addresses the game reports to
typedef struct { uint64_t addr, ts, cur, fence; uint8_t done, left; } Rep;   // ts: the submit's; cur: what is there now
static Rep rep[REPS];
static unsigned nrep;
static struct { uint64_t addr, away; } place[PLACES];   // ticks from the submit's time to the GPU's
static unsigned nplace;
static uint64_t recent;   // what the last report the GPU got to was away by: for an address not seen yet
static PlatMutex st_lock = PLAT_MUTEX_INIT;

static uint64_t *away_of(uint64_t addr, int make) {
    for (unsigned i = 0; i < PLACES; i++)
        if (place[i].addr == addr) return &place[i].away;
    if (!make) return NULL;
    unsigned i = nplace++ % PLACES;
    place[i].addr = addr, place[i].away = 0;
    return &place[i].away;
}

// st_lock held. Only over the value known to be there: the game zeroes a report it has read, and a later submit may have
// reported to the same address since.
static void put(Rep *r, uint64_t stamp) {
    uint64_t was = r->cur;
    if (stamp == was || !__atomic_compare_exchange_n((uint64_t *)(uintptr_t)(r->addr + 8), &was, stamp, 0, __ATOMIC_RELAXED,
                                                     __ATOMIC_RELAXED))
        return;
    r->cur = stamp;
    mem_mark(r->addr + 8, 8);   // a host write the OS's write watch sees (memory_marks.c)
}

// A timestamp report recorded in submission fence; its submit wrote ts there.
void vk_stamp_made(uint64_t addr, uint64_t ts, uint64_t fence) {
    plat_mutex_lock(&st_lock);
    rep[nrep++ % REPS] = (Rep){addr, ts, ts, fence, 0, 0};
    plat_mutex_unlock(&st_lock);
}

// The GPU got to it at stamp.
void vk_stamp_ended(uint64_t addr, uint64_t ts, uint64_t fence, uint64_t stamp) {
    plat_mutex_lock(&st_lock);
    if (stamp > ts) *away_of(addr, 1) = recent = stamp - ts;
    Rep gone = {addr, ts, ts, fence, 0, 0}, *r = &gone;   // (more reports than REPS since)
    for (unsigned i = 0; i < REPS; i++)
        if (rep[i].addr == addr && rep[i].ts == ts && rep[i].fence == fence) r = &rep[i];
    r->done = 1;
    if (!r->left && stamp > ts) put(r, stamp);
    plat_mutex_unlock(&st_lock);
}

static int by_ts(const void *a, const void *b) {
    const Rep *x = *(Rep *const *)a, *y = *(Rep *const *)b;
    return x->ts < y->ts ? -1 : x->ts > y->ts;
}

// Where each of n reports goes, in the order the submits wrote them, and none before one written earlier: taken while the
// GPU's are being moved, a start already moved by a slow frame and an end still to be, by a quick one's, would change
// places. Gives how many the GPU has not got to.
static int places_of(Rep **r, int n, uint64_t *at) {
    int open = 0;
    uint64_t top = 0;
    qsort(r, (size_t)n, sizeof *r, by_ts);
    for (int i = 0; i < n; i++) {
        const uint64_t *away = r[i]->done ? NULL : away_of(r[i]->addr, 0);
        open += !r[i]->done;
        at[i] = r[i]->done ? r[i]->cur : r[i]->ts + (away ? *away : recent);
        if (at[i] < top) at[i] = top;
        top = at[i];
    }
    return open;
}

// The game goes on with submissions (before, fence] recorded and the GPU still at them.
void vk_stamps_leave(uint64_t before, uint64_t fence) {
    static int on = -1;
    static uint64_t n, guessed, calls, over_ticks;
    if (on < 0) on = rt_knob("STAMPS_LATE", "1");
    if (!RT_KNOB_ON(on)) return;
    static Rep *of[REPS];   // under st_lock
    static uint64_t at[REPS];
    uint64_t now = rt_ticks();
    int k = 0;
    plat_mutex_lock(&st_lock);
    for (unsigned i = 0; i < REPS; i++)
        if (rep[i].fence > before && rep[i].fence <= fence && !rep[i].left) of[k++] = &rep[i];
    int open = places_of(of, k, at);
    // Without the GPU's work in them (MKW_REPORT_GPU_BUSY) the distances are the submit's, as they are with the game behind
    // the GPU, and the last time's say nothing: in a load they were 30 frames long (dsm2), and the scale fell to the least.
    if (!vk_ts_reports())
        for (int i = 0; i < k; i++) at[i] = now - (of[k - 1]->ts - of[i]->ts);
    if (open) {   // else the GPU is past them all: they are what they should be
        uint64_t over = at[k - 1] > now ? at[k - 1] - now : 0;
        for (int i = 0; i < k; i++) of[i]->left = 1, put(of[i], at[i] - over);
        n += (uint64_t)k, guessed += (uint64_t)open, over_ticks += over;
    }
    if (++calls % 600 == 0) {
        rt_log("vk: with the game a frame ahead, %llu timestamps given at 600 waits, %llu before the GPU got there; the "
               "frames' ends %.2f ms early on average (MKW_STAMPS_LATE)", (unsigned long long)n, (unsigned long long)guessed,
               (double)over_ticks * RT_TICK_NS / 1e6 / 600.0);
        n = guessed = over_ticks = 0;
    }
    plat_mutex_unlock(&st_lock);
}
