// Part of the kernel (kernel.c). The log's `stop:` lines: a frame that has not ended after STOP_NS, and what every thread
// that could end it is doing at that moment.
//
// A player's "it freezes sometimes" left frames of 1 to 3 s in the log with nothing built, uploaded, replayed or waited for
// on the GPU, and the `late:` lines said only that no thread was in the game's code: 28 of the 236 logs of 0.1.27 to 0.1.30
// with frame times had some in mid-session (tools/github/stalls.py, 02/01/2027). The thread that presents waits for another,
// that one for a third; the one at the end is the cause, and it may be a host thread inside the driver. So one line follows
// the waits from the thread that presents (a lock's owner; for the other waits, who ended that thread's last one), then names
// the game's threads that wait for nothing, and another has what the system says of the threads of this process.
// kernel_late.c's watch calls it, which also tells when the watch itself was stopped: then it was the whole game.
#include <stdio.h>
#include <string.h>

#include "cpu/dispatch.h"
#include "kernel_int.h"
#include "platform/platform.h"

#define HOPS 5        // waits followed from the thread that presents
#define OTHERS 8      // threads that wait for nothing, named
#define LINES 20      // of a run
#define EVERY_NS 5000000000ull

// "main+0x1234<sdk+0x5678": where its guest code is, its return address and its caller's.
static void stop_where(const RtThread *t, char *out, size_t cap) {
    const uint64_t base = 0x7000000000ull, end = base + 0x10000000ull;
    const Cpu *c = t->cur ? t->cur : t->cpu;
    uint64_t at[2] = {c->x[30], 0}, fp = c->x[29];
    if (fp && !(fp & 7) && fp + 16 <= t->stack_top && fp + 0x1000000 > t->stack_top)
        at[1] = ((const uint64_t *)(uintptr_t)fp)[1];
    size_t n = 0;
    out[0] = 0;
    for (int i = 0; i < 2 && n < cap; i++) {
        if (at[i] < base || at[i] >= end || (i && at[i] == at[0])) continue;
        char name[64];
        const char *s = rt_guest_name(at[i], name, sizeof name), *p = strchr(s, '(');   // "0x7000001234 (main+0x1234)"
        n += (size_t)snprintf(out + n, cap - n, "%s%.*s", n ? "<" : " at ", p ? (int)strcspn(p + 1, ")") : (int)strlen(s), p ? p + 1 : s);
    }
}

// "a; b; a; a" to "a x3; b", in place: thirty threads named guest run or wait alike.
static void fold(char *s) {
    char in[2048];
    size_t n = 0, cap = strlen(s) + 1;
    snprintf(in, sizeof in, "%s", s);
    s[0] = 0;
    for (char *a = in, *next; a && *a && n < cap; a = next) {
        if ((next = strstr(a, "; ")) != NULL) *next = 0, next += 2;
        int same = 1;
        for (char *b = next, *bn; b && *b; b = bn) {
            size_t len = strcspn(b, ";");
            bn = b[len] ? b + len + 2 : NULL;
            if (*b == '\a' || len != strlen(a) || strncmp(a, b, len)) continue;
            same++, *b = '\a';   // counted here: not again when its turn comes
        }
        if (*a == '\a') continue;
        n += (size_t)snprintf(s + n, cap - n, "%s%s", n ? "; " : "", a);
        if (same > 1 && n < cap) n += (size_t)snprintf(s + n, cap - n, " x%d", same);
    }
}

static int ready(const RtThread *t) {   // it waits for a virtual core
    for (const RtThread *w = g_core_wait; w; w = w->cnext)
        if (w == t) return 1;
    return 0;
}

// What t does, and in *next the thread its wait depends on (0: it waits for none, or nobody knows).
static void stop_state(const RtThread *t, char *out, size_t cap, uint32_t *next) {
    static const char *const on[] = {"", "a lock", "a condition variable", "an address", "an event"};
    char where[64];
    stop_where(t, where, sizeof where);
    *next = 0;
    if (t->wkind == W_LOCK) {
        *next = ld32(t->waddr) & ~WAITERS_BIT;
        snprintf(out, cap, "%#x waits for a lock of %#x%s", t->handle, *next, where);
    } else if (t->wkind > W_NONE && t->wkind <= W_SYNC) {
        *next = t->by;
        int n = snprintf(out, cap, "%#x waits for %s%s", t->handle, on[t->wkind], where);
        if (t->by && n > 0 && (size_t)n < cap) snprintf(out + n, cap - (size_t)n, ", last woken by %#x", t->by);
    } else
        snprintf(out, cap, "%#x %s%s", t->handle, ready(t) ? "waits for a core"
                 : __atomic_load_n(&t->host_depth, __ATOMIC_RELAXED) > 0 ? "in a host call" : "in the game's code", where);
}

static const RtThread *by_handle(uint32_t h) {
    for (const RtThread *t = g_all; t; t = t->all)
        if (t->handle == h && !t->exited) return t;
    return NULL;
}

// The chain from the thread that presents, then the threads that wait for nothing. Holding G.
static void stop_threads(uint32_t presents, char *chain, size_t ccap, char *others, size_t ocap) {
    uint32_t seen[HOPS], next = presents;
    char one[192];
    size_t n = 0;
    int hops = 0, more = 0, shown = 0;
    chain[0] = others[0] = 0;
    for (const RtThread *t; hops < HOPS && next && (t = by_handle(next)) != NULL;) {
        int again = 0;
        for (int i = 0; i < hops; i++) again |= seen[i] == next;
        if (again) break;
        seen[hops++] = next;
        stop_state(t, one, sizeof one, &next);
        if (n < ccap) n += (size_t)snprintf(chain + n, ccap - n, "%s%s", n ? "; " : "", one);
    }
    n = 0;
    for (const RtThread *t = g_all; t; t = t->all) {
        int in_chain = 0;
        for (int i = 0; i < hops; i++) in_chain |= seen[i] == t->handle;
        if (in_chain || t->exited || !t->started || t->wkind != W_NONE) continue;
        if (shown == OTHERS) { more++; continue; }
        uint32_t none;
        stop_state(t, one, sizeof one, &none);
        if (n < ocap) n += (size_t)snprintf(others + n, ocap - n, "%s%s", shown ? "; " : "", one), shown++;
    }
    if (more && n < ocap) snprintf(others + n, ocap - n, "; and %d more", more);
}

// A frame in progress for ms; presents: the handle of the thread that presents (0: a host thread).
void kern_stop_line(uint32_t frame, double ms, uint32_t presents) {
    static int lines;
    static uint64_t last;
    uint64_t now = kern_now_ns();
    if (lines >= LINES || (last && now - last < EVERY_NS)) return;
    lines++, last = now;
    char chain[HOPS * 128], others[OTHERS * 96], host[2048];
    lock();
    stop_threads(presents, chain, sizeof chain, others, sizeof others);
    unlock();
    rt_log("stop: frame %u has taken %.0f ms; the thread that presents: %s. The game's threads that wait for nothing: %s",
           frame, ms, *chain ? chain : "not one of the game's", *others ? others : "none");
    if (!plat_threads_doing(host, sizeof host)) return;
    fold(host);
    rt_log("stop: frame %u: by the system: %s", frame, host);
}
