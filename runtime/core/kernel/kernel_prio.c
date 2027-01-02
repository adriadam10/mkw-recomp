// The guest threads' priority on the host, set at a present (split from kernel_diag.c, 02/01/2027).
//
// MKW_GUEST_PRIO (default 0; "ab" in the B blocks): all of them above normal. With the game running ahead of the
// recording (MKW_FENCE_EARLY) the frame's critical path was one guest thread running (guest 0x105c in a 24-kart Grand
// Prix, 9 ms of an 18 ms frame, fe-crit 27/11/2026) while the 7 chunk threads, the replay and the driver's threads
// competed with it for 8 cores at the same priority. Applied when the switch changes and every 60 presents for threads
// made since. Off: measured worse without the game running ahead (w60gp 05/12/2026, GTX 1050 Ti on a 6-core i5-8400,
// 60 fps fixed, in-run A/B): frame +1.87 ±0.18 ms, all of it the replay (+2.05 ±0.12), whose thread the raised guest
// threads now preempt; GPU unchanged.
//
// MKW_LONG_PRIO (default 0; "ab"): only the long ones, those that ran LONG_ON % of the last 60 presents' time or more
// (and until they run less than LONG_OFF %). With the game a frame ahead of the GPU (MKW_GAME_AHEAD) the replay has a
// frame to spare and what sets the frame is one job in a row on one thread: 15.8 ms of 27.3 on that i5-8400, of which
// it had a processor for some 12 (flatcr1, 02/01/2027: 59 % of the time running, 45 % of a processor). The other job
// threads, at 8 to 18 %, keep the priority they share with the recording.
#include <stdint.h>

#include "cfg.h"
#include "kernel_int.h"
#include "platform/platform.h"

#define LONG_ON 25
#define LONG_OFF 18

// Every 60 presents: which guest threads are long now. Holding G.
static void find_long(uint64_t now) {
    static uint64_t last;
    uint64_t span = last ? now - last : 0;
    last = now;
    for (RtThread *t = g_all; t; t = t->all) {
        uint64_t c = t->tid ? plat_thread_cpu_ns(t->tid) : 0, ran = t->prio_cpu && c > t->prio_cpu ? c - t->prio_cpu : 0;
        t->prio_cpu = c;
        if (span) t->prio_long = ran * 100 >= span * (uint64_t)(t->prio_long ? LONG_OFF : LONG_ON);
    }
}

void kern_prio_frame(uint64_t frame) {   // perf_present
    static int all = -1, some;
    if (all < 0) {
        all = rt_knob("GUEST_PRIO", "0"), some = rt_knob("LONG_PRIO", "0");
        if (all) rt_log("kernel: guest threads above normal priority%s (MKW_GUEST_PRIO)", all == 2 ? " in the B blocks" : "");
        if (some) rt_log("kernel: the guest threads that run longest above normal priority%s (MKW_LONG_PRIO)", some == 2 ? " in the B blocks" : "");
    }
    if (!all && !some) return;
    static int all_was = -1, some_was = -1;
    int all_on = RT_KNOB_ON(all), some_on = RT_KNOB_ON(some);
    if (all_on == all_was && some_on == some_was && frame % 60) return;
    all_was = all_on, some_was = some_on;
    uint32_t tids[512], n = 0;
    uint8_t up[512];
    lock();
    if (some && !(frame % 60)) find_long(kern_now_ns());
    for (RtThread *t = g_all; t && n < 512; t = t->all) {
        int want = all_on || (some_on && t->prio_long);
        if (!t->tid || t->exited || want == t->prio_up) continue;
        t->prio_up = (uint8_t)want;
        tids[n] = t->tid, up[n++] = (uint8_t)want;
    }
    unlock();
    for (uint32_t i = 0; i < n; i++) plat_thread_set_priority_tid(tids[i], up[i] ? PLAT_PRIO_ABOVE_NORMAL : PLAT_PRIO_NORMAL);
    static int told;
    if (some_on && n && told++ < 6)
        for (uint32_t i = 0; i < n; i++) rt_log("kernel: frame %llu: host thread %u %s (MKW_LONG_PRIO)", (unsigned long long)frame, tids[i], up[i] ? "raised" : "back to normal");
}
