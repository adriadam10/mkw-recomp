// MKW_EARLY_PART (core/memory/memory_early_sub.c): which ranges of a submission's guest memory are final once the part
// holding its first N ops is done. The replay's walk of the submission (vk_exec_par.c plan) lists every range a draw,
// dispatch, copy, clear, counter or uniform update writes, at its op's position, as nvn_subw.c works them out at the
// game's submit. Positions are the submission's own (vk_exec_op_pos): the game's submits held for another queue's
// event (nvn_qorder.c) reach the replay as one stream behind OP_QUEUE marks, where a submit's own count does not
// hold (w60ep4: a cascade page written at op 20 of its submit and at op 1100-1300 of the stream). A range is final when
// the walk ended, knew every write, and no write after op N, nor any but a draw's or dispatch's, covers it (a copy, a
// clear or a counter writes back by other ways). The parts and their write-backs are the replay thread's; the walk is
// its own thread's with MKW_EARLY_WALK (vk_exec_par.c early_walk), begun and joined by the replay thread, which reads
// the list only once done is set (release here, acquire in vk_exec_early_final).
#include <stdint.h>
#include <stdlib.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "vk.h"
#include "vk_exec.h"

typedef struct { uint64_t lo, hi, pos; uint32_t other; } EWrite;
// MKW_TRACE=perf: its cost on the replay thread, a line every 600 submissions: the walk's ops, the final tests and the
// writes they look at
static uint64_t c_subs, c_walk_ns, c_ops, c_writes, c_final, c_scan, c_final_ns;
static struct {
    int on, done;
    uint64_t fence, pos, t0;
    NvnSubw *w;
    EWrite *e;
    int n, cap;
} E;

static void sink(void *u, uint64_t a, uint64_t n, uint32_t other) {
    (void)u;
    vk_exec_hoist_wrote(a, a + n, E.pos, other);
    for (int i = E.n - 1; i >= 0 && i >= E.n - 16; i--)   // a binding used by draw after draw: its newest position
        if (E.e[i].lo == a && E.e[i].hi == a + n) {
            E.e[i].pos = E.pos, E.e[i].other |= other;
            return;
        }
    if (E.n == E.cap) {
        int c = E.cap ? 2 * E.cap : 1024;
        EWrite *x = realloc(E.e, sizeof *x * (size_t)c);
        if (!x) rt_fatal("vk: out of memory (early part writes)");
        E.e = x, E.cap = c;
    }
    E.e[E.n++] = (EWrite){a, a + n, E.pos, other};
}

void vk_exec_early_begin(uint64_t fence) {
    E.on = mem_early_part_on() > 0;
    if (E.on && (rt_trace & RT_TRACE_PERF) && ++c_subs == 600) {
        rt_log("perf: early part per submission over 600: walk %.3f ms over %.0f ops, %.0f writes listed; final tests "
               "%.1f looking at %.0f writes, %.3f ms (MKW_EARLY_PART)", c_walk_ns / 6e8, c_ops / 600.0, c_writes / 600.0,
               c_final / 600.0, c_scan / 600.0, c_final_ns / 6e8);
        c_subs = c_walk_ns = c_ops = c_writes = c_final = c_scan = c_final_ns = 0;
    }
    c_writes += (uint64_t)E.n;
    __atomic_store_n(&E.done, 0, __ATOMIC_RELEASE);
    E.n = 0, E.fence = fence;
    if (!E.on) return;
    if (!E.w) E.w = nvn_subw_new(sink, NULL);
    nvn_subw_walk_begin(E.w);
}

void vk_exec_early_op(const op_hdr *h, uint64_t pos) {
    if (!E.on) return;
    if (pos == 1) E.t0 = (rt_trace & RT_TRACE_PERF) ? kern_now_ns() : 0;   // (not per op: two clocks an op doubled the walk)
    E.pos = pos;
    nvn_subw_walk_op(E.w, h->op, nvn_op_payload(h));
}

void vk_exec_early_end(void) {
    if (E.on && E.t0) c_walk_ns += kern_now_ns() - E.t0, c_ops += E.pos, E.t0 = 0;
    __atomic_store_n(&E.done, E.on, __ATOMIC_RELEASE);
}

int vk_exec_early_wanted(void) { return mem_early_part_on() > 0; }

int vk_exec_early_final(uint64_t fence, uint64_t lo, uint64_t hi, uint64_t ops) {
    c_final++;
    if (!__atomic_load_n(&E.done, __ATOMIC_ACQUIRE) || fence != E.fence || nvn_subw_walk_unknown(E.w)) return 0;
    uint64_t t0 = (rt_trace & RT_TRACE_PERF) ? kern_now_ns() : 0;
    int ok = 1, i = 0;
    for (; i < E.n && ok; i++)
        if (E.e[i].hi > lo && E.e[i].lo < hi && (E.e[i].other || vk_exec_hoist_pos(E.e[i].pos) > ops)) ok = 0;
    c_scan += (uint64_t)i;
    if (t0) c_final_ns += kern_now_ns() - t0;
    return ok;
}
