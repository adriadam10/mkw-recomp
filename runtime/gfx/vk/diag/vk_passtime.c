// MKW_PASS_TIMING=1: where the GPU's time goes, phase by phase, while the game records and submits as it always does.
// Every breadcrumb (vk_crumbs.c: a render pass, a dispatch, a clear, a copy, an upload batch, the present) gets a GPU
// timestamp at its start and one at its end, from the thread that records it. Both wait for all the work before them,
// so on the graphics queue the marks follow one another: a mark's time is what the GPU still needed for it once everything
// before was done, and the marks of a frame in the order of their starts are its timeline. Of two marks open at once (a
// clear made under a barrier's mark, a copy that ends the pass it comes in) the one begun last has the time.
//
// Two things are left between marks. "Idle until the next part" is the GPU with nothing to do: the first mark of a
// command buffer has a third timestamp that waits for no work, and what it says past the end of the marks before is the
// time that command buffer came late. A barrier before it does hold it up, so work without a mark at the end of a command
// buffer would count as idle: that is why the VRAM mirrors' write-backs have marks. "Between marks" is the rest: barriers,
// and what nobody marks.
//
// Why not marks of its own, as it had until 30/12/2026: they belonged to the replay thread, so the timer kept the
// recording serial. The game records in chunks on several threads, and with them off the frame it measured was another:
// the GPU got its work later and in other parts. Now no thread waits for another here. A mark takes a slot of a ring, a
// thread of the lowest priority reads the slots the GPU is done with, puts each frame in order and adds it up. A chunk
// recorded twice leaves marks that never run: they are skipped.
//
// The log has two lines every 600 frames, in ms per frame: passes by size, dispatches by program and the other marks by
// name, then the time outside them. MKW_PASS_TIMING=draw also times each draw of a pass up to the next one, and names
// the 40 costliest programs by their cache keys (build/spirv/<key>.glsl). =ab times in the B blocks of MKW_AB only: its
// own cost.
//
// MKW_GPU_PHASES=<file> (turns the timer on by itself) writes every mark of every frame, for tools/run/gpuphases.py.
// A phase is what marks alike in kind, size, formats and program have in common; a pass has a program when all its
// draws had the same. A line "P <id> <what it is>" before its first use, then a line a frame, tab-separated:
//   F <frame> <host ms, plat_now_ns's clock, where its first gap begins> <mark> <mark>...
// a mark being "phase,ns,draws,gap ns,idle ns" without the zeros at its end; a draw's (=draw) follows its pass's, whose
// time contains it. A capture's replay counts its own presents, 1, 2, 3... A frame is written out as soon as it is whole:
// few ends of the process come through vk_pt_release.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "vk.h"
#include "vk_crumbs.h"
#include "vk_dump_internal.h"   // fmt_name
#include "platform/platform.h"

enum {
    SLOTS = 32768,     // marks waiting to be read: a race frame makes ~400, ~3 700 with =draw
    BATCH = 256,       // slots read with one call
    PHASES = 4096,     // a power of two
    LAG = 4,           // a frame is added up when a mark this many frames newer was read
    HELD = 4,          // command buffers a thread remembers
    LOG_FRAMES = 600,
};
enum { Q_FRONT, Q_BEGIN, Q_END, Q_N };    // a slot's timestamps
enum { S_OPEN = 1, S_ENDED, S_DRAW };     // a slot's state, in the low bits of its number

typedef struct {   // compared as bytes: made with memset
    const char *what;
    uint32_t w, h, layers;
    VkFormat color[8], depth;
    uint8_t kind, ncolor;
    uint8_t keys;   // how many of key are set: a compute program or a vertex stage alone 1, with a fragment stage 2
    uint8_t key[2][32];
} Phase;

typedef struct {
    uint64_t state;   // number << 2 | S_*, stored last
    uint64_t fence;   // once this value is done its command buffer has run, or never will
    uint64_t frame;
    uint32_t draws;
    uint8_t front;    // Q_FRONT is written
    Phase what;
} Slot;

static int mode, by_draw;             // MKW_PASS_TIMING: rt_knob's answer, =draw
static VkQueryPool pool;
static Slot *slot;
static uint64_t head = 1, tail = 1;   // the numbers of the next slot to take and to read
static uint32_t dropped;              // marks that found the ring full, since the last log line
static PlatThread *thread;
static PlatEvent stop;

static _Thread_local struct {
    struct { VkCommandBuffer cb; uint64_t value; } seen[HELD];
    int nseen, away;
    const uint8_t *vs, *fs;           // the open pass: its first draw's program,
    uint32_t draws, others;           // its draws, and those with another program
} T;

// ---- marks, on the threads that record

int vk_pt_asked(void) {
    static int asked = -1;
    if (asked >= 0) return asked;
    const char *path = cfg_get("MKW_GPU_PHASES"), *how = cfg_get("MKW_PASS_TIMING");
    by_draw = how && !strcmp(how, "draw");
    return asked = by_draw ? 1 : rt_knob("PASS_TIMING", path && *path ? "1" : "0");
}

int vk_pt_enabled(void) { return RT_KNOB_ON(mode); }

int vk_pt_draw_mode(void) { return by_draw && vk_pt_enabled(); }

static uint64_t take(void) {   // a slot's number; 0 when the reader is a whole ring behind
    uint64_t n = __atomic_load_n(&head, __ATOMIC_RELAXED);
    do {
        if (n - __atomic_load_n(&tail, __ATOMIC_ACQUIRE) < SLOTS) continue;
        __atomic_add_fetch(&dropped, 1, __ATOMIC_RELAXED);
        return 0;
    } while (!__atomic_compare_exchange_n(&head, &n, n + 1, 1, __ATOMIC_ACQ_REL, __ATOMIC_RELAXED));
    return n;
}

static void stamp(VkCommandBuffer cb, uint64_t n, int q) {
    vkCmdWriteTimestamp2(cb, q == Q_FRONT ? VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT : VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, pool,
                         (uint32_t)(n % SLOTS) * Q_N + (uint32_t)q);
}

static int first_in(VkCommandBuffer cb, uint64_t value) {   // this thread's first mark in cb
    for (int i = 0; i < HELD; i++)
        if (T.seen[i].cb == cb && T.seen[i].value == value) return 0;
    T.seen[T.nseen].cb = cb, T.seen[T.nseen].value = value;
    T.nseen = (T.nseen + 1) % HELD;
    return 1;
}

// While on, what this thread marks goes to another queue, whose order and values are not those of the game's: no times.
void vk_pt_away(int on) {
    static int said;
    T.away = on;
    if (on && slot && !__atomic_exchange_n(&said, 1, __ATOMIC_RELAXED))
        rt_log("vk: MKW_PASS_TIMING: frame generation and its presents have a queue of their own: they are not timed");
}

uint64_t vk_pt_begin(VkCommandBuffer cb, const Mark *m) {
    uint64_t n = T.away ? 0 : take(), value = vk_sync_issued();
    if (!n) return 0;
    Slot *s = &slot[n % SLOTS];
    // what is being recorded goes with value + 1, an upload begun now with that or the next; 1 more to be sure
    s->fence = value + 3, s->draws = 0;
    s->front = (uint8_t)(m->kind == VK_CRUMB_UPLOAD || first_in(cb, value));   // (an upload has a command buffer to itself)
    if (s->front) stamp(cb, n, Q_FRONT);
    stamp(cb, n, Q_BEGIN);
    __atomic_store_n(&s->state, n << 2 | S_OPEN, __ATOMIC_RELEASE);
    if (m->kind == VK_CRUMB_PASS) T.draws = T.others = 0;
    return n;
}

static void keys_set(Phase *p, const uint8_t *a, const uint8_t *b) {
    p->keys = b ? 2 : 1;
    memcpy(p->key[0], a, sizeof p->key[0]);
    if (b) memcpy(p->key[1], b, sizeof p->key[1]);
}

// The frame a mark belongs to, as frames.tsv numbers it: the present counts its frame, then makes its own marks
static uint64_t frame_of(const Mark *m) {
    return m->frame + !(m->kind == VK_CRUMB_OP && m->what && !strncmp(m->what, "present", 7));
}

void vk_pt_end(VkCommandBuffer cb, const Mark *m) {
    uint64_t n = m->timed;
    Slot *s = &slot[n % SLOTS];
    if (__atomic_load_n(&s->state, __ATOMIC_RELAXED) != (n << 2 | S_OPEN)) return;   // given up by the reader
    Phase *p = &s->what;
    memset(p, 0, sizeof *p);
    p->kind = m->kind;
    if (m->kind == VK_CRUMB_PASS) {
        p->w = m->w, p->h = m->h, p->layers = m->d, p->ncolor = m->ncolor, p->depth = m->depth;
        memcpy(p->color, m->color, sizeof p->color);
        s->draws = T.draws;
        if (T.draws && !T.others && T.vs) keys_set(p, T.vs, T.fs);
    } else if (m->kind == VK_CRUMB_DISPATCH) {
        if (m->has_fs) keys_set(p, m->key[0], NULL);
    } else if (m->kind == VK_CRUMB_OP) {
        p->what = m->what;
        if (m->h) p->w = m->w, p->h = m->h;   // (without a height, w is a size in bytes)
    }
    s->frame = frame_of(m);
    stamp(cb, n, Q_END);
    __atomic_store_n(&s->state, n << 2 | S_ENDED, __ATOMIC_RELEASE);
}

void vk_pt_draw(VkCommandBuffer cb, const uint8_t *vs, const uint8_t *fs) {
    if (!T.draws++) T.vs = vs, T.fs = fs;
    else if (T.vs != vs || T.fs != fs) T.others++;
    uint64_t n = vs && vk_pt_draw_mode() ? take() : 0;
    if (!n) return;
    Slot *s = &slot[n % SLOTS];
    memset(&s->what, 0, sizeof s->what);
    s->what.kind = VK_CRUMB_DRAW;
    keys_set(&s->what, vs, fs);
    s->fence = vk_sync_issued() + 3, s->draws = 1, s->front = 0;
    s->frame = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED) + 1;
    stamp(cb, n, Q_BEGIN);
    __atomic_store_n(&s->state, n << 2 | S_DRAW, __ATOMIC_RELEASE);
}

// ---- the reader: everything below holds lock

typedef struct {   // a mark read, in ticks; front 0: not written
    uint64_t number, front, begin, end;
    uint64_t took, gap, idle;   // frame_close's: its own time, what lay before it
    uint32_t phase, draws;
    uint32_t under;             // 1 + the mark that was open when it began, 0 none
} Span;

static PlatMutex lock = PLAT_MUTEX_INIT;
static struct { Phase what; uint64_t ticks, n; uint8_t used, told; } *phase;   // ticks, n: since the last log line
static struct { Span *s; uint32_t n, cap; double host_ns; int64_t host_off; } frame[LAG];   // host: the calibration of its time
static uint64_t oldest;                                      // the oldest frame still open, 0 before the first
static uint64_t at;                                          // where the GPU is: the end of the last mark added up
static uint64_t idle_ticks, idle_n, gap_ticks, gap_n;        // since the last log line, as counted and late
static uint32_t counted, late, never;                        // frames added up; marks of one already added up, or not run
static uint64_t logged;                                      // frames in the lines so far
static double period;                                        // ns per tick
static uint32_t bits;                                        // of a timestamp that count
static FILE *out;
static double host_ns;                                       // the calibration: host ns = ticks * host_ns + host_off
static int64_t host_off;

// A timestamp as a count that never starts again. Past its valid bits it says nothing, and with 36 of them (Intel, 52 ns
// a tick) it is back at 0 every hour: from then on no mark ended after the one before. Those read together are close.
static uint64_t whole(uint64_t t) {
    static uint64_t last;
    if (!last) last = t & UINT64_MAX >> (64 - bits);
    return last += (uint64_t)((int64_t)((t - last) << (64 - bits)) >> (64 - bits));
}

static int calibrate(void) {
    if (!vk_tl_clock(&host_ns, &host_off)) return 0;
    uint64_t now = (uint64_t)(((double)plat_now_ns() - (double)host_off) / host_ns);   // the GPU's own count
    host_off -= (int64_t)((double)(int64_t)(whole(now) - now) * host_ns);
    return 1;
}

static uint32_t phase_of(const Phase *p) {
    uint64_t h = 0xcbf29ce484222325ull;   // FNV-1a
    for (size_t i = 0; i < sizeof *p; i++) h = (h ^ ((const uint8_t *)p)[i]) * 0x100000001b3ull;
    uint32_t i = (uint32_t)(h ^ h >> 32) % PHASES, tried = 0;
    while (phase[i].used && memcmp(&phase[i].what, p, sizeof *p) && ++tried < PHASES) i = (i + 1) % PHASES;
    if (!phase[i].used) memcpy(&phase[i].what, p, sizeof *p), phase[i].used = 1;
    return i;   // (with every place taken the time goes to a neighbour: a race has a few hundred phases)
}

static void keys_text(const Phase *p, char k[2][65]) {   // in hex, "-" for none
    strcpy(k[0], "-"), strcpy(k[1], "-");
    for (int i = 0; i < p->keys; i++)
        for (int b = 0; b < 32; b++) snprintf(k[i] + 2 * b, 3, "%02x", p->key[i][b]);
}

static void phase_text(const Phase *p, char *o, size_t size) {
    char k[2][65], tmp[16];
    keys_text(p, k);
    size_t n = 0;
    switch (p->kind) {
    case VK_CRUMB_PASS:
        n = (size_t)snprintf(o, size, "pass %ux%u layers %u colour", p->w, p->h, p->layers);
        for (int i = 0; i < p->ncolor && n < size; i++)
            n += (size_t)snprintf(o + n, size - n, "%c%s", i ? ',' : ' ', fmt_name(p->color[i], tmp));
        if (n < size) n += (size_t)snprintf(o + n, size - n, "%s depth %s", p->ncolor ? "" : " -",
                                            p->depth ? fmt_name(p->depth, tmp) : "-");
        if (n < size && p->keys) snprintf(o + n, size - n, " vs %s fs %s", k[0], k[1]);
        break;
    case VK_CRUMB_DISPATCH: snprintf(o, size, "compute %s", k[0]); break;
    case VK_CRUMB_DRAW: snprintf(o, size, "draw vs %s fs %s", k[0], k[1]); break;
    case VK_CRUMB_UPLOAD: snprintf(o, size, "uploads"); break;
    default:
        n = (size_t)snprintf(o, size, "op %s", p->what ? p->what : "?");
        if (n < size && p->h) snprintf(o + n, size - n, " %ux%u", p->w, p->h);
    }
}

static int by_begin(const void *a, const void *b) {
    const Span *x = a, *y = b;
    if (x->begin != y->begin) return x->begin < y->begin ? -1 : 1;
    return x->number < y->number ? -1 : x->number > y->number;   // a pass before its first draw
}

static unsigned long long to_ns(uint64_t ticks) { return (unsigned long long)((double)ticks * period + 0.5); }

static void span_write(const Span *s) {
    fprintf(out, "\t%u,%llu", s->phase, to_ns(s->took));
    if (s->draws || s->gap || s->idle) fprintf(out, ",%u", s->draws);
    if (s->gap || s->idle) fprintf(out, ",%llu", to_ns(s->gap));
    if (s->idle) fprintf(out, ",%llu", to_ns(s->idle));
}

static void frame_write_head(uint64_t n) {
    for (uint32_t i = 0; i < frame[n % LAG].n; i++) {
        uint32_t p = frame[n % LAG].s[i].phase;
        if (phase[p].told) continue;
        char text[512];
        phase_text(&phase[p].what, text, sizeof text);
        fprintf(out, "P\t%u\t%s\n", p, text);
        phase[p].told = 1;
    }
    fprintf(out, "F\t%llu\t%.3f", (unsigned long long)n,
            ((double)at * frame[n % LAG].host_ns + (double)frame[n % LAG].host_off) / 1e6);
}

static void log_lines(uint64_t n, uint64_t frames);

// The time from `at` to t goes to the marks open then, s[top - 1] the last begun; returns the one still open at t.
static uint32_t spend(Span *s, uint32_t top, uint64_t t) {
    for (; top; top = s[top - 1].under) {
        Span *o = &s[top - 1];
        uint64_t end = o->end < t ? o->end : t;
        if (end > at) o->took += end - at, at = end;
        if (o->end > t) break;
    }
    return top;
}

static void frame_close(void) {   // the oldest open one
    uint64_t n = oldest++;
    typeof(frame[0]) *f = &frame[n % LAG];
    if (!f->n) {
        at = 0;   // nothing timed (=ab's A blocks): what came before is not this work's gap
    } else {
        qsort(f->s, f->n, sizeof *f->s, by_begin);
        if (!at) at = f->s[0].begin;
        if (out) frame_write_head(n);
        uint64_t pass_end = 0;
        uint32_t top = 0;
        for (uint32_t i = 0; i < f->n; i++) {
            Span *s = &f->s[i];
            int kind = phase[s->phase].what.kind;
            if (kind == VK_CRUMB_DRAW) {   // up to the pass's next draw, or its end
                uint64_t end = i + 1 < f->n && s[1].begin < pass_end ? s[1].begin : pass_end;
                s->took = end > s->begin ? end - s->begin : 0;
                continue;
            }
            top = spend(f->s, top, s->begin);
            if (s->front > at) s->idle = s->front - at, at = s->front;
            if (s->begin > at) s->gap = s->begin - at, at = s->begin;
            s->under = top, top = i + 1;
            if (kind == VK_CRUMB_PASS) pass_end = s->end;
        }
        spend(f->s, top, UINT64_MAX);
        for (uint32_t i = 0; i < f->n; i++) {
            const Span *s = &f->s[i];
            phase[s->phase].ticks += s->took, phase[s->phase].n++;
            idle_ticks += s->idle, idle_n += s->idle > 0, gap_ticks += s->gap, gap_n += s->gap > 0;
            if (out) span_write(s);
        }
        if (out) fputc('\n', out), fflush(out);
        f->n = 0, counted++;
    }
    if (n % LOG_FRAMES == 0 && counted) log_lines(n, counted);
}

static void span_add(const Slot *s, const uint64_t (*q)[2]) {
    if (!s->frame) return;   // the boot's own presents, before the first frame
    if (!oldest) oldest = s->frame;
    while (s->frame >= oldest + LAG) frame_close();
    if (s->frame < oldest) {
        late++;
        return;
    }
    typeof(frame[0]) *f = &frame[s->frame % LAG];
    if (f->n == f->cap) {
        f->cap = f->cap ? f->cap * 2 : 1024;
        if (!(f->s = realloc(f->s, f->cap * sizeof *f->s))) rt_fatal("vk: out of memory (MKW_PASS_TIMING)");
    }
    if (out && !f->n) {   // by the clocks as they are now: on RADV they drifted 14 ms in 200 frames, and with "ab" the
        calibrate();      // last frames of a block are written when the next one begins
        f->host_ns = host_ns, f->host_off = host_off;
    }
    f->s[f->n++] = (Span){.number = s->state >> 2, .front = s->front ? q[Q_FRONT][0] : 0, .begin = q[Q_BEGIN][0],
                          .end = q[Q_END][0], .phase = phase_of(&s->what), .draws = s->draws};
}

// The slots recorded so far whose work is done, in the order they were taken. all: nothing else will run, so one
// without its timestamps is skipped now.
static void read_slots(int all) {
    static uint64_t got[BATCH * Q_N][2];   // each: the timestamp, and whether it was written
    VkCtx *c = vk_ctx();
    for (;;) {
        uint64_t done = vk_sync_fence_done();   // before the timestamps: a slot without them past its fence never ran
        uint32_t i = (uint32_t)(tail % SLOTS), n = 0, k = 0;
        for (; n < BATCH && i + n < SLOTS; n++) {
            uint64_t st = __atomic_load_n(&slot[i + n].state, __ATOMIC_ACQUIRE);
            if (st >> 2 != tail + n || ((st & 3) == S_OPEN && !all && done < slot[i + n].fence)) break;
        }
        if (!n) return;
        vkGetQueryPoolResults(c->device, pool, i * Q_N, n * Q_N, sizeof got, got, sizeof got[0],
                              VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT);
        for (uint32_t j = 0; j < n * Q_N; j++)
            if (got[j][1]) got[j][0] = whole(got[j][0]);
        for (; k < n; k++) {
            const Slot *s = &slot[i + k];
            const uint64_t (*q)[2] = (const uint64_t (*)[2])&got[k * Q_N];
            int st = (int)(s->state & 3);
            if (st != S_OPEN && q[Q_BEGIN][1] && (st == S_DRAW || q[Q_END][1]) && (!s->front || q[Q_FRONT][1])) span_add(s, q);
            else if (!all && done < s->fence) break;
            else never++;
        }
        if (k) vkResetQueryPool(c->device, pool, i * Q_N, k * Q_N);
        __atomic_store_n(&tail, tail + k, __ATOMIC_RELEASE);
        if (k < n) return;
    }
}

static void reader(void *arg) {
    (void)arg;
    plat_thread_background();
    plat_thread_priority(PLAT_PRIO_LOWEST);
    while (!plat_event_wait_ns(&stop, 20000000)) {
        plat_mutex_lock(&lock);
        read_slots(0);
        plat_mutex_unlock(&lock);
    }
}

// ---- the log

typedef struct { char name[80]; uint64_t ticks, n; uint8_t kind; } Group;

static int by_ticks(const void *a, const void *b) {
    uint64_t x = ((const Group *)a)->ticks, y = ((const Group *)b)->ticks;
    return x < y ? 1 : x > y ? -1 : 0;
}

static int by_phase_ticks(const void *a, const void *b) {
    uint64_t x = phase[*(const uint32_t *)a].ticks, y = phase[*(const uint32_t *)b].ticks;
    return x < y ? 1 : x > y ? -1 : 0;
}

static void log_draws(uint64_t n, uint64_t frames) {   // the programs of draws and dispatches, costliest first
    static uint32_t order[PHASES];
    uint32_t np = 0;
    double all = 0, ms = period / 1e6 / (double)frames;
    for (uint32_t i = 0; i < PHASES; i++) {
        if (!phase[i].n || (phase[i].what.kind != VK_CRUMB_DRAW && phase[i].what.kind != VK_CRUMB_DISPATCH)) continue;
        order[np++] = i, all += (double)phase[i].ticks;
    }
    qsort(order, np, sizeof order[0], by_phase_ticks);
    rt_log("vk: GPU ms per frame by program pair at frame %llu: %.2f in %u pairs", (unsigned long long)n, all * ms, np);
    for (uint32_t j = 0; j < np && j < 40; j++) {
        char k[2][65];
        keys_text(&phase[order[j]].what, k);
        rt_log("vk: pair %.3f ms %.1f draws %s %s", (double)phase[order[j]].ticks * ms,
               (double)phase[order[j]].n / (double)frames, k[0], k[1]);
    }
}

// The lines for the frames added up since the last ones, ms and marks over that many frames; then the sums start again.
// tools/run/gpucmp.py and tools/test/replay_ab.py read the first.
static void log_lines(uint64_t n, uint64_t frames) {
    static Group g[256];
    int ng = 0, len = 0;
    uint64_t all = idle_ticks + gap_ticks, cs = 0, ncs = 0;
    double ms = period / 1e6 / (double)frames;
    for (uint32_t i = 0; i < PHASES; i++) {
        const Phase *p = &phase[i].what;
        if (!phase[i].n || p->kind == VK_CRUMB_DRAW) continue;
        char name[80];
        if (p->kind == VK_CRUMB_PASS) snprintf(name, sizeof name, "%ux%u", p->w, p->h);
        else if (p->kind == VK_CRUMB_DISPATCH)
            snprintf(name, sizeof name, "compute %02x%02x%02x%02x", p->key[0][0], p->key[0][1], p->key[0][2], p->key[0][3]);
        else if (p->kind == VK_CRUMB_UPLOAD) snprintf(name, sizeof name, "uploads");
        else snprintf(name, sizeof name, "op %s", p->what ? p->what : "?");
        int j = 0;
        while (j < ng && strcmp(g[j].name, name)) j++;
        if (j == ng && ng < 256) g[ng] = (Group){.kind = p->kind}, memcpy(g[ng++].name, name, sizeof name);
        if (j == 256) j = 255;   // full: the last group takes the rest
        g[j].ticks += phase[i].ticks, g[j].n += phase[i].n;
        all += phase[i].ticks;
        if (p->kind == VK_CRUMB_DISPATCH) cs += phase[i].ticks, ncs += phase[i].n;
    }
    qsort(g, (size_t)ng, sizeof g[0], by_ticks);
    char buf[2000] = "";
    for (int j = 0; j < ng && j < 21 && len < (int)sizeof buf - 128; j++)
        len += snprintf(buf + len, sizeof buf - (size_t)len, "; %s %.2f (%.1f%s)", g[j].name, (double)g[j].ticks * ms,
                        (double)g[j].n / (double)frames, g[j].kind == VK_CRUMB_PASS ? " passes" : "");
    rt_log("vk: GPU ms per frame by pass size and compute program at frame %llu (all %.2f; compute %.2f in %.1f "
           "dispatches); outside %.2f%s", (unsigned long long)n, (double)all * ms, (double)cs * ms,
           (double)ncs / (double)frames, (double)(idle_ticks + gap_ticks) * ms, buf);
    rt_log("vk: GPU ms per frame outside passes and programs at frame %llu: idle until the next part %.2f (%.1f); between "
           "marks %.2f (%.1f)", (unsigned long long)n, (double)idle_ticks * ms, (double)idle_n / (double)frames,
           (double)gap_ticks * ms, (double)gap_n / (double)frames);
    uint32_t full = __atomic_exchange_n(&dropped, 0, __ATOMIC_RELAXED);
    if (full || late || never)
        rt_log("vk: GPU marks without a time at frame %llu: %u with the ring full, %u read after their frame was added up, "
               "%u that never ran (a chunk recorded again)", (unsigned long long)n, full, late, never);
    if (by_draw) log_draws(n, frames);
    for (uint32_t i = 0; i < PHASES; i++) phase[i].ticks = phase[i].n = 0;
    idle_ticks = idle_n = gap_ticks = gap_n = 0, counted = late = never = 0;
    logged += frames;
}

static void close_all(void) {
    read_slots(1);
    for (int i = 0; oldest && i < LAG; i++) frame_close();
    oldest = 0, at = 0;
}

// A capture's replay (cap_replay.c) has a few presents, seldom one at a multiple of 600: after a drain, a line for the
// frames up to here that no line has had, so two replays of one capture compare the GPU time of the same frames.
void vk_pt_flush(uint64_t n, uint64_t frames) {
    if (!slot) return;
    plat_mutex_lock(&lock);
    close_all();
    if (frames > logged) log_lines(n, frames - logged);
    plat_mutex_unlock(&lock);
}

// ---- start and end

int vk_pt_init(void) {
    if (!vk_pt_asked()) return 0;
    VkCtx *c = vk_ctx();
    // vk_device.c enables every feature the device reports, so supported means enabled. The reader resets the timestamps
    // it has read: a reset command cannot go inside a pass, nor before work of another thread
    VkPhysicalDeviceVulkan12Features f12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
    VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &f12};
    vkGetPhysicalDeviceFeatures2(c->phys, &f2);
    VkQueryPoolCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, .queryType = VK_QUERY_TYPE_TIMESTAMP,
                                .queryCount = SLOTS * Q_N};
    period = c->props.limits.timestampPeriod, bits = vk_ts_bits();
    if (!bits || period <= 0 || !f12.hostQueryReset || vkCreateQueryPool(c->device, &qi, NULL, &pool) != VK_SUCCESS) {
        rt_log("vk: MKW_PASS_TIMING: this device has no timestamps, or no reset of them from the host: nothing is timed");
        return 0;
    }
    vkResetQueryPool(c->device, pool, 0, SLOTS * Q_N);
    slot = calloc(SLOTS, sizeof *slot), phase = calloc(PHASES, sizeof *phase);
    if (!slot || !phase) rt_fatal("vk: out of memory (MKW_PASS_TIMING)");
    const char *path = cfg_get("MKW_GPU_PHASES");
    if (path && *path && !calibrate())
        rt_log("vk: MKW_GPU_PHASES: no VK_KHR_calibrated_timestamps: its times are the GPU's own"), host_ns = period;
    if (path && *path && !(out = fopen(path, "w"))) rt_log("vk: MKW_GPU_PHASES: cannot write %s", path);
    if (out) setvbuf(out, NULL, _IOFBF, 1 << 18);
    plat_event_init(&stop, 1, 0);
    thread = plat_thread_new(reader, NULL, "vk gpu times");
    if (!thread) rt_fatal("vk: cannot start the thread of MKW_PASS_TIMING");
    mode = vk_pt_asked();
    rt_log("vk: MKW_PASS_TIMING: the GPU's time by phase%s, a line every %d frames%s%s", by_draw ? " and program" : "",
           LOG_FRAMES, out ? ", every mark in " : "", out ? path : "");
    return 1;
}

void vk_pt_release(void) {
    if (!slot) return;
    mode = 0;
    plat_event_set(&stop);
    plat_thread_join(thread);
    plat_mutex_lock(&lock);
    close_all();
    if (out) fclose(out), out = NULL;
    vkDestroyQueryPool(vk_ctx()->device, pool, NULL);
    free(slot), free(phase), slot = NULL, phase = NULL;
    for (int i = 0; i < LAG; i++) free(frame[i].s), memset(&frame[i], 0, sizeof frame[i]);
    plat_mutex_unlock(&lock);
}
