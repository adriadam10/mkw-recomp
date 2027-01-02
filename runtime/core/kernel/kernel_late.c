// Part of the kernel (kernel.c). The log's `late:` lines: while a frame is late, which of the game's functions its
// threads are in.
//
// The frames a native function can shorten are those where one thread of the game computes and the rest wait for its
// result (runtime/core/boot/path_score.c, curve_thin.c). They were found with perf on one laptop, in one cup of one
// version; no player's log could name them: its worst frames say how much was the replay's or the GPU's and leave the
// rest unnamed (34,000 of 97,000 of them in 1,500 logs, 22/12/2026), and the preemption's addresses are of threads in
// another's way, not of threads waited for.
//
// A thread of its own sleeps until the frame in progress is past 1.5 times its interval, 25 ms at least; then, every
// 2 ms until the present, it stops each thread that holds a virtual core and runs game code (thr_stop, as the
// asynchronous preemption does), reads where it is and lets it go on. The time goes to the function when that thread is
// the only one in game code, to "several" when there are more, and to "none" when all wait (for the GPU, the replay,
// the disk) or are in host calls. A frame in time costs nothing but one wake of this thread.
// A function counts in a frame it held for HELD_NS or more: without that the list was the game's steady work, tenths of
// a millisecond in each of 5,400 late frames (main+0x830120 1275 ms), above the ones that hold a frame (22/12/2026).
// Every 5 minutes with late frames, and at the exit: the functions by their milliseconds since the last line, in how
// many frames, the most in one, and the number of that frame (MKW_FRAMES's rows and the log's worst frames have it).
// MKW_LATE_PROF=0 turns it off.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "kernel_int.h"
#include "platform/platform.h"

#define LATE_NS 25000000ull
#define STEP_NS 2000000ull
#define REPORT_NS 300000000000ull
#define HELD_NS 4000000ull
#define SITES 256   // functions of one report; a power of two
#define HERE 32     // functions of one frame: past them, one that held it would have come before
#define TOP 14

typedef struct { uint32_t host, guest; } FnAt;   // a lifted function: offsets from the first one's code and from main
typedef struct { uint32_t guest, frames, where; uint64_t ns, most; } Site;   // where: the frame of the most

static FnAt *fns;   // by host
static size_t nfns;
static uintptr_t fn_lo;
static Site sites[SITES], here[HERE];   // since the last line; in the frame in progress
static int nhere;
static uint32_t here_frame;   // the frame in progress
static uint64_t alone_ns, several_ns, none_ns, late_frames, missed_ns;   // since the last line; the sampler's

static int by_host(const void *a, const void *b) {
    uint32_t x = ((const FnAt *)a)->host, y = ((const FnAt *)b)->host;
    return (x > y) - (x < y);
}

// The guest offset from main of the lifted function whose code holds rip
static uint32_t fn_at(uint64_t rip) {
    size_t lo = 0, hi = nfns;
    while (hi - lo > 1) {
        size_t mid = (lo + hi) / 2;
        if (fns[mid].host <= rip - fn_lo) lo = mid;
        else hi = mid;
    }
    return fns[lo].guest;
}

static void site_add(uint32_t guest, uint64_t ns) {   // one frame's
    for (uint32_t k = 0, i = (guest >> 2) * 2654435761u; k < SITES; k++, i++) {
        Site *s = &sites[i & (SITES - 1)];
        if (s->ns && s->guest != guest) continue;
        s->guest = guest, s->ns += ns, s->frames++;
        if (ns > s->most) s->most = ns, s->where = here_frame;
        return;
    }
    missed_ns += ns;   // the table is full: the sum still says so
}

static void here_add(uint32_t guest, uint64_t ns) {
    int i = 0;
    while (i < nhere && here[i].guest != guest) i++;
    if (i == HERE) return;
    if (i == nhere) here[nhere++] = (Site){.guest = guest};
    here[i].ns += ns;
}

static void frame_end(void) {   // the functions that held the frame go to the report
    for (int i = 0; i < nhere; i++)
        if (here[i].ns >= HELD_NS) site_add(here[i].guest, here[i].ns);
    nhere = 0;
}

static int by_ns(const void *a, const void *b) {
    uint64_t x = ((const Site *)a)->ns, y = ((const Site *)b)->ns;
    return (x < y) - (x > y);
}

static void late_report(void) {
    frame_end();
    if (!late_frames) return;
    char list[TOP * 72] = "", name[64];
    size_t n = 0;
    qsort(sites, SITES, sizeof *sites, by_ns);
    for (int i = 0; i < TOP && sites[i].ns && n < sizeof list; i++) {
        const char *at = rt_guest_name(0x7000000000ull + sites[i].guest, name, sizeof name), *p = strchr(at, '(');
        int len = p ? (int)strcspn(p + 1, ")") : (int)strlen(at);
        n += (size_t)snprintf(list + n, sizeof list - n, "%s%.*s %.0f (%u, %.0f at %u)", n ? ", " : "", len,
                              p ? p + 1 : at, sites[i].ns / 1e6, sites[i].frames, sites[i].most / 1e6, sites[i].where);
    }
    rt_log("late: %llu late frames; past their time, in ms: one thread alone in game code %.0f, several %.0f, "
           "none %.0f; functions that held one, ms (frames, most in one at frame): %s%s",
           (unsigned long long)late_frames, alone_ns / 1e6, several_ns / 1e6, none_ns / 1e6, *list ? list : "-",
           missed_ns ? " (more functions than the table holds)" : "");
    memset(sites, 0, sizeof sites);
    alone_ns = several_ns = none_ns = late_frames = missed_ns = 0;
}

// A thread at one same instruction for STOOD_NS is not computing: the log says once per stop what the system has it
// doing (a page from the disk, no processor). The Windows PC's race loads had stops of 100 to 800 ms like that in
// another function each time (25/12/2026), which the counts above take for the function's own work: pages of the game
// code read from the disk (gamelib.c), 9 of 13 inside the kernel, 4 for another thread and none for a processor.
#define STOOD_NS 40000000ull
#define STOOD_LINES 40
// seen: the last sample that found it there. A thread away in a host call, or between two late frames, has not stood:
// without this the next time it was at that instruction counted the whole way, up to 20 minutes (half of the 1,224 stops in
// the logs of 0.1.27 to 0.1.30 were past 277 ms, 01/01/2027)
static struct { const RtThread *t; uint64_t rip, since, seen; } stood[NCORE];

static void late_stood(int c, RtThread *o, uint64_t rip, uint32_t fn) {
    static int lines;
    uint64_t now = kern_now_ns();
    int away = now - stood[c].seen > 5 * STEP_NS;
    stood[c].seen = now;
    if (stood[c].t != o || stood[c].rip != rip || away) {
        stood[c].t = o, stood[c].rip = rip, stood[c].since = now;
        return;
    }
    if (!stood[c].since || now - stood[c].since < STOOD_NS || lines >= STOOD_LINES) return;
    char doing[128];
    if (!plat_intr_doing(o->hthr, doing, sizeof doing)) snprintf(doing, sizeof doing, "the system does not say");
    rt_log("late: frame %u: a thread stood %.0f ms at one instruction of main+%#x: %s", here_frame,
           (now - stood[c].since) / 1e6, fn, doing);
    stood[c].since = 0, lines++;
}

// The functions the threads on the virtual cores are in now, in at[]; how many are in game code. Holding G, but for each
// stop itself (thr_stop): a thread that has left its core by the end of the pass does not count, or one that changed core
// meanwhile would count twice.
static int late_sample(uint32_t *at) {
    const RtThread *on[NCORE];
    int core[NCORE], n = 0, still = 0;
    for (int c = 0; c < NCORE; c++) {
        RtThread *o = g_core_owner[c];
        uint64_t rip, rsp;
        if (!o || o->ap_pending || __atomic_load_n(&o->host_depth, __ATOMIC_RELAXED) > 0) continue;
        if (!thr_stop(o, &rip, &rsp)) continue;
        thr_resume(o, 0);
        if (rip < g_gen_lo || rip > g_gen_hi) continue;
        on[n] = o, core[n] = c, at[n] = fn_at(rip);
        late_stood(c, o, rip, at[n++]);
    }
    for (int i = 0; i < n; i++)
        if (g_core_owner[core[i]] == on[i]) at[still++] = at[i];
    return still;
}

static volatile int64_t frame_t0, frame_late;   // the frame in progress: its start, and when it is late
static volatile uint32_t frame_no, frame_by;    // its number, and the thread that presents (its handle; 0: a host thread)
static PlatMutex late_lock = PLAT_MUTEX_INIT;   // the counts, between the sampler and the exit's line

static int fns_build(void) {
    RtModule m[16];
    int n = rt_linked_modules(m, 16);
    size_t all = 0;
    for (int i = 0; i < n; i++) all += m[i].count;
    if (!all || !(fns = malloc(all * sizeof *fns))) return 0;
    fn_lo = g_gen_lo;
    for (int i = 0; i < n; i++)
        for (uint64_t k = 0; k < m[i].count; k++)
            fns[nfns++] = (FnAt){(uint32_t)((uintptr_t)m[i].fns[k] - fn_lo),
                                 (uint32_t)(m[i].addrs[k] - 0x7000000000ull)};
    qsort(fns, nfns, sizeof *fns, by_host);
    return 1;
}

// A frame past STOP_NS: kernel_stop.c says what holds it, once. And when this watch, which sleeps 50 ms at most, slept for
// WATCH_NS more, no thread of the game is the cause; when it waited that long for the kernel's lock, whoever held it is.
#define STOP_NS 700000000ull
#define WATCH_NS 500000000ull
#define WATCH_LINES 20

static uint64_t stop_said;   // the start of the frame last told

static int watch_since(uint64_t from, const char *what) {
    static int lines;
    uint64_t away = kern_now_ns() - from;
    if (away <= WATCH_NS) return 0;
    if (lines++ < WATCH_LINES)
        rt_log("stop: frame %u: %.0f ms %s", __atomic_load_n(&frame_no, __ATOMIC_RELAXED), away / 1e6, what);
    return 1;
}

static void watch_sleep(uint32_t ms) {   // 0: the sampling step. Between frames in time, the coarse sleep, which never spins
    uint64_t from = kern_now_ns();
    if (ms) plat_sleep_ms(ms);
    else plat_sleep_ns(STEP_NS);
    if (watch_since(from, "in which this watch did not run either: the system held the whole game (another program, a driver, the "
                          "PC asleep) or had no processor for it"))
        stop_said = (uint64_t)__atomic_load_n(&frame_t0, __ATOMIC_ACQUIRE);   // what its threads do now, all just awake, says nothing
}

static void late_stop(uint64_t t0, uint64_t now) {
    if (!t0 || t0 == stop_said || now < t0 + STOP_NS) return;
    stop_said = t0;
    kern_stop_line(__atomic_load_n(&frame_no, __ATOMIC_RELAXED), (now - t0) / 1e6, __atomic_load_n(&frame_by, __ATOMIC_RELAXED));
}

static void late_main(void *arg) {
    (void)arg;
    plat_thread_background();
    if (!fns_build()) return;
    uint64_t counted = 0, last = 0, reported = kern_now_ns();
    for (;;) {
        uint64_t t0 = (uint64_t)__atomic_load_n(&frame_t0, __ATOMIC_ACQUIRE), now = kern_now_ns();
        uint64_t late = (uint64_t)__atomic_load_n(&frame_late, __ATOMIC_ACQUIRE);
        late_stop(t0, now);
        if (!t0 || now < late || now - t0 > 2000000000ull) {   // in time, or no frames at all (a load, a pause)
            uint64_t ms = t0 && now < late ? (late - now) / 1000000 + 1 : 20;
            watch_sleep(ms > 50 ? 50 : (uint32_t)ms);
            last = 0;
            continue;
        }
        uint32_t at[NCORE];
        lock();
        watch_since(now, "waiting for the kernel's lock: a thread of the game held it");
        int n = late_sample(at);
        unlock();
        now = kern_now_ns();
        uint64_t ns = last && now - last < 5 * STEP_NS ? now - last : STEP_NS;
        last = now;
        plat_mutex_lock(&late_lock);
        if (t0 != counted)
            frame_end(), counted = t0, late_frames++, here_frame = __atomic_load_n(&frame_no, __ATOMIC_RELAXED);
        if (n == 1) alone_ns += ns, here_add(at[0], ns);
        else if (n) several_ns += ns;
        else none_ns += ns;
        if (now - reported > REPORT_NS) late_report(), reported = now;
        plat_mutex_unlock(&late_lock);
        watch_sleep(0);
    }
}

// Every present: frame, the one just presented; interval, the game's present interval in 60ths of a second.
void kern_late_frame(uint32_t frame, uint64_t now, int interval) {
    static int on = -1;
    if (on < 0) {
        on = cfg_bool("MKW_LATE_PROF") && g_gen_lo && g_gen_hi;
        if (on && !plat_thread_spawn(late_main, NULL, "late frames", 0)) on = 0;
    }
    if (!on) return;
    uint64_t limit = (uint64_t)(interval > 0 ? interval : 1) * 25000000ull;   // 1.5 times interval / 60 s
    __atomic_store_n(&frame_late, (int64_t)(now + (limit > LATE_NS ? limit : LATE_NS)), __ATOMIC_RELEASE);
    __atomic_store_n(&frame_no, frame + 1, __ATOMIC_RELAXED);
    __atomic_store_n(&frame_by, tcur ? tcur->handle : 0, __ATOMIC_RELAXED);
    __atomic_store_n(&frame_t0, (int64_t)now, __ATOMIC_RELEASE);
}

void kern_late_exit(void) {   // the game ends: what is counted since the last line
    __atomic_store_n(&frame_t0, 0, __ATOMIC_RELEASE);
    if (!fns) return;
    plat_mutex_lock(&late_lock);
    late_report();
    plat_mutex_unlock(&late_lock);
}
