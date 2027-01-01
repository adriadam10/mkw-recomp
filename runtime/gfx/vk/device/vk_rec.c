// The recorder thread: see vk_rec.h. One producer (the submitting thread, between rec_begin and rec_end) and one
// consumer (the recorder) share a ring of 64-bit words. A packet is a header word (op, length in words) and the
// call's arguments; its pointers point into the packet itself, so the recorder passes the payload to the driver as
// it is. A packet never wraps: one that does not fit before the end is preceded by a pad. The producer publishes head
// after each packet; the recorder makes the calls and advances tail, which the producer waits on when the ring is
// full and in rec_drain (wait_tail: it spins for a short while, then sleeps on an event). The recorder is faster than the
// producer: once it has made every packet it sleeps until WAKE_WORDS more are there, and a drain that comes first makes
// them itself (turn).
// Design: Savage Wind Recomp #189 and LAS Recomp runtime/nvn/vulkan/record.c (https://github.com/peiikai/LASRecomp
// @ a4b53a3, MIT, Copyright (c) 2026 Peiikai); the code is ours.
#define VK_REC_IMPL
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_lean.h"
#include "vk_rec_diff.h"
#include "vk_rec_int.h"
#include "vk_rec_reuse.h"
#include "platform/platform.h"

#define RING_WORDS (1u << 21)   // 16 MiB: a part of a submission is ~1-2 MiB of packets in the town
static uint64_t ring[RING_WORDS];
static volatile uint64_t head, tail;   // words published by the producer / whose calls are made
// Who makes the calls: the recorder; nobody, it sleeps on wake_ev; still nobody, it was called (wake) and has no
// processor yet; or the producer in its place (rec_drain).
enum { RECORDER, NOBODY, CALLED, PRODUCER };
static volatile int32_t turn;
static PlatEvent wake_ev;              // auto-reset
static volatile uint64_t want;         // the tail the producer sleeps for on tail_ev, 0 when it does not
static PlatEvent tail_ev;              // auto-reset
static uint64_t put_h;                 // producer: words written (published up to head)
VkCommandBuffer rec_cb;
int rec_live;
static PlatThread *rec_thread;
static uint64_t last_pk;               // producer: the header word of the last packet (MKW_REC_DIFF)
uint32_t lz[256];
int nlz;

// Producer statistics, logged by rec_stats_log.
static struct { uint64_t packets, words, waits, wait_ns, own, own_ns, fallbacks, full_waits, full_ns, parts, parts_on; } RS_;

static const char *const r_names[] = {
    "pad", "BeginQuery", "BeginRendering", "BindDescriptorSets", "BindIndexBuffer", "BindPipeline", "BindVertexBuffers2",
    "BlitImage", "ClearAttachments", "ClearColorImage", "ClearDepthStencilImage", "CopyBuffer", "CopyBufferToImage",
    "CopyImage", "CopyImageToBuffer", "Dispatch", "DispatchIndirect", "Draw", "DrawIndexed", "DrawIndexedIndirect",
    "DrawIndexedIndirectCount", "DrawIndirect", "DrawIndirectCount", "EndQuery", "EndRendering", "FillBuffer",
    "PipelineBarrier2", "PushConstants", "ResetQueryPool", "ResolveImage", "SetBlendConstants", "SetCullMode",
    "SetDepthBias", "SetDepthBiasEnable", "SetDepthCompareOp", "SetDepthTestEnable", "SetDepthWriteEnable",
    "SetFrontFace", "SetPrimitiveRestartEnable", "SetPrimitiveTopology", "SetRasterizerDiscardEnable",
    "SetScissorWithCount", "SetStencilCompareMask", "SetStencilOp", "SetStencilReference", "SetStencilTestEnable",
    "SetStencilWriteMask", "SetViewportWithCount", "WriteTimestamp", "WriteTimestamp2", "PushTpl", "Push",
    "VertexInput", "Bool", "PolygonMode", "DrawMesh", "BlendEnable", "BlendEquation", "WriteMask", "Marker", "Checkpoint", "UpdTpl",
};
_Static_assert(sizeof r_names / sizeof *r_names == R_UpdTpl + 1, "r_names follows the R_ enum");
const char *rec_op_name(uint32_t op) { return op <= R_UpdTpl ? r_names[op] : "?"; }

static uint64_t now_ns(void) { return plat_now_ns(); }

// ---- consumer

static void exec_packet(uint32_t op, void *p);

// RADV writes command buffer memory (the IBs and the upload buffer) through a write-combined mapping, and x86 does not
// order write-combined stores with ordinary ones: a release store of tail (a plain MOV) can reach the replay thread
// while the last commands are still in this CPU's write-combining buffers. The replay thread then ends and submits the
// buffer, and a GPU that fetches it at once runs what that memory held before: stale packets from an earlier recording,
// sooner or later "Illegal opcode in command stream" and a GPU reset (#43, #50; #121 on AMD's Windows driver may be
// the same). SFENCE makes every earlier store globally visible before tail. Measured on an RX 9070 XT with RADV 26.3
// instrumented to check each IB at vkEndCommandBuffer: IBs invalid there turned valid ~110 us later with no write;
// without the SFENCE the game hung after 7 s, with it 4 runs of 150 s did not. On AArch64 the release store (STLR)
// already orders earlier stores of every memory type.
static inline void publish_tail(uint64_t t) {
#if defined(__x86_64__)
    __builtin_ia32_sfence();
#endif
    __atomic_store_n(&tail, t, __ATOMIC_RELEASE);
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
    uint64_t w = __atomic_load_n(&want, __ATOMIC_RELAXED);
    if (w && t >= w) plat_event_set(&tail_ev);
}

// Makes the calls of every packet up to h: whoever has the turn.
static void make_packets(uint64_t h) {
    uint64_t t = __atomic_load_n(&tail, __ATOMIC_RELAXED);
    for (int k = 0; t != h; k++) {
        uint64_t w = ring[t % RING_WORDS];
        uint32_t op = (uint32_t)(w & 0xffff), n = (uint32_t)(w >> 32);
        if (op != R_PAD) exec_packet(op, &ring[t % RING_WORDS + 1]);
        t += n;
        if ((k & 63) == 63) publish_tail(t);
    }
    publish_tail(t);
}

static int take_turn(int32_t from, int32_t to) {
    return __atomic_compare_exchange_n(&turn, &from, to, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST);
}

static int unmade(void) { return __atomic_load_n(&head, __ATOMIC_SEQ_CST) != __atomic_load_n(&tail, __ATOMIC_ACQUIRE); }

static void rec_main(void *arg) {
    (void)arg;
    for (;;) {
        vk_frame_thread();
        while (unmade()) make_packets(__atomic_load_n(&head, __ATOMIC_ACQUIRE));
        __atomic_store_n(&turn, NOBODY, __ATOMIC_SEQ_CST);
        // Until the producer calls it (wake), or takes too long to: packets are left for at most 2 ms. The first look
        // is for the one that came just before the store above, whose producer may already wait for it.
        while (!take_turn(CALLED, RECORDER) && !(unmade() && take_turn(NOBODY, RECORDER)))
            plat_event_wait_ns(&wake_ev, 2000000);
    }
}

// ---- producer

// The recorder used to spin on head for some 50 us before it slept, and a packet comes every 2 us: it never slept while
// the replay recorded, and 3.7 of its 8.7 ms of processor a frame were that spin, 6 % of all the game's on a PC with 4
// processors, whose threads waited for one (a 5900X held to 2 cores and 4 threads, 60 fps, 30/12/2026).
#define WAKE_WORDS 4096   // 32 KiB, some 300 packets: 0.2 ms of the recorder's work, twice as long to put there
static void wake(void) {
    if (take_turn(NOBODY, CALLED)) plat_event_set(&wake_ev);
}

// Waits until tail reaches at: polls for TAIL_SPIN_NS, then sleeps until publish_tail wakes it. It yielded for as long
// as the recorder took, and Windows gives a yielded processor only to a thread that waits in the same queue: at most
// four processors share one, and a thread that may not run on all of them waits in the queue of one (Windows Internals,
// 7th edition, part 1, chapter 4). With game threads on the other processors and the recorder ready behind one of them,
// the replay yielded in vain until that thread's turn ended, up to 95 ms later. A processor left idle takes a thread
// from any queue. A 5900X held to 6 processors (3 cores), 60 fps, both waits inside each of two runs, 5.6 minutes a
// side (30/12/2026): recordings held up by 25 ms or more without work of their own 22 before and 2 now, race frames
// over 50 ms 20 and 6.
#define TAIL_SPIN_NS 300000ull   // a wait takes 0.02 to 0.19 ms on average; asleep it would end some 6 us later
static void wait_tail(uint64_t at) {
    for (uint64_t t0 = now_ns(); now_ns() - t0 < TAIL_SPIN_NS;) {
        if (__atomic_load_n(&tail, __ATOMIC_ACQUIRE) >= at) return;
        plat_pause();
    }
    __atomic_store_n(&want, at, __ATOMIC_SEQ_CST);
    // no wake is missed (the fence in publish_tail): the timeout is a safety net
    while (__atomic_load_n(&tail, __ATOMIC_SEQ_CST) < at) plat_event_wait_ns(&tail_ev, 2000000);
    __atomic_store_n(&want, 0, __ATOMIC_RELAXED);
}

static void wait_space(uint64_t need) {
    if (put_h + need - __atomic_load_n(&tail, __ATOMIC_ACQUIRE) <= RING_WORDS) return;
    RS_.full_waits++;
    uint64_t t0 = now_ns();
    __atomic_store_n(&head, put_h, __ATOMIC_SEQ_CST);
    wake();
    wait_tail(put_h + need - RING_WORDS);
    RS_.full_ns += now_ns() - t0;
}

void *rec_put(uint32_t op, size_t bytes) {
    uint64_t n = 1 + (bytes + 7) / 8, pos = put_h % RING_WORDS;
    if (n > RING_WORDS / 4) rt_fatal("vk_rec: a packet of %llu bytes", (unsigned long long)bytes);
    if (pos + n > RING_WORDS) {
        uint64_t pad = RING_WORDS - pos;
        wait_space(pad);
        ring[pos] = (uint64_t)R_PAD | pad << 32;
        put_h += pad, pos = 0;
    }
    wait_space(n);
    ring[pos] = (uint64_t)op | n << 32;
    // Zeroed: struct padding would carry old ring bytes, and equal calls must give equal packets (MKW_REUSE compares
    // and hashes them; check found 283 hits differing only there, ru4).
    memset(&ring[pos + 1], 0, 8 * (n - 1));
    last_pk = pos;
    put_h += n;
    RS_.packets++, RS_.words += n;
    return &ring[pos + 1];
}

void rec_pub(void) {
    if (rec_diff_on > 0) {
        uint64_t w = ring[last_pk];
        uint32_t op = (uint32_t)(w & 0xffff);
        int draw = (op >= R_Dispatch && op <= R_DrawIndirectCount) || op == R_DrawMesh;
        rec_diff_packet(op, &ring[last_pk + 1], (uint32_t)(w >> 32) - 1, draw, ring, ring + RING_WORDS, lz, nlz);
        nlz = 0;
    }
    if (rec_slots_on) rec_slot_note((uint32_t)(ring[last_pk] & 0xffff), &ring[last_pk + 1], (uint32_t)(ring[last_pk] >> 32) - 1);
    __atomic_store_n(&head, put_h, __ATOMIC_RELEASE);
    if (__atomic_load_n(&turn, __ATOMIC_RELAXED) == NOBODY && put_h - __atomic_load_n(&tail, __ATOMIC_RELAXED) >= WAKE_WORDS)
        wake();
}

void rec_drain(void) {
    if (!rec_thread || __atomic_load_n(&tail, __ATOMIC_ACQUIRE) == put_h) return;
    uint64_t t0 = now_ns();
    __atomic_store_n(&head, put_h, __ATOMIC_SEQ_CST);
    // The recorder sleeps with fewer than WAKE_WORDS left, or was called and waits for a processor: they are made here
    // before it would have one.
    if (take_turn(NOBODY, PRODUCER) || take_turn(CALLED, PRODUCER)) {
        make_packets(put_h);
        __atomic_store_n(&turn, NOBODY, __ATOMIC_SEQ_CST);
        RS_.own++, RS_.own_ns += now_ns() - t0;
    } else {
        wait_tail(put_h);
        RS_.waits++, RS_.wait_ns += now_ns() - t0;
    }
}

int rec_suspend(void) {
    int saved = rec_live | (rec_l.cb ? 2 : 0);
    rec_local_sync(), rec_drain();
    rec_live = 0;
    if (saved & 2) rec_l.held = rec_l.cb, rec_l.cb = NULL;
    return saved;
}

void rec_resume(int saved) {
    rec_live = saved & 1;
    if (saved & 2) rec_l.cb = rec_l.held;
    vk_lean.mem = 1;   // the libraries recorded past the wrappers that note copies (vk_lean.h)
}

// ---- MKW_REC_LOCAL: a chunk thread's packets, made into calls by itself

// Recording a draw runs our code, then the driver's, and together they do not fit the first-level instruction cache: on
// a Ryzen 7 5700X3D the chunk threads made 1.0 instructions a cycle, with nothing to run in 32 % of the cycles and 57-65
// instruction cache misses per 1000 instructions in RADV. With the calls of some tens of draws in one go each side finds
// its code there. It costs the copy into the packets, which must stay in the data caches: hence the small buffer.
_Thread_local RecLocal rec_l;

static void make_call(VkCommandBuffer cb, uint32_t op, void *p);

static void local_flush(void) {
    RecLocal *l = &rec_l;
    uint32_t n = l->n;
    l->n = 0;
    for (uint32_t t = 0; t < n;) {
        uint64_t w = l->w[t];
        make_call(l->cb, (uint32_t)(w & 0xffff), &l->w[t + 1]);
        t += (uint32_t)(w >> 32);
    }
}

void *rec_local_put(uint32_t op, size_t bytes) {
    RecLocal *l = &rec_l;
    uint64_t n = 1 + (bytes + 7) / 8;
    if (l->n + n > l->cap) {
        local_flush();
        if (n > l->cap) {   // a packet larger than the buffer: room for this one from now on
            if (n > RING_WORDS) rt_fatal("vk_rec: a packet of %llu bytes", (unsigned long long)bytes);
            free(l->w);
            l->cap = (uint32_t)n;
            if (!(l->w = malloc(n * 8))) rt_fatal("vk: out of memory (a chunk's commands)");
        }
    }
    uint64_t *w = &l->w[l->n];
    *w = (uint64_t)op | n << 32;
    l->n += (uint32_t)n;
    return w + 1;
}

static int local_mode;
static uint32_t local_words;

static void local_init(void *arg) {
    (void)arg;
    local_mode = rt_knob("REC_LOCAL", "0");
    const char *s = cfg_get("MKW_REC_LOCAL_KB");
    long kb = 32;
    if (s && *s) {
        char *end;
        kb = strtol(s, &end, 10);
        if (*end || kb < 4 || kb > 4096) {
            rt_log("vk: MKW_REC_LOCAL_KB=%s is outside 4..4096, using 32 KiB", s);
            kb = 32;
        }
    }
    local_words = (uint32_t)kb * 128;
}

void rec_local_begin(VkCommandBuffer cb) {
    static PlatOnce once = PLAT_ONCE_INIT;   // first chunks can start together, including when the option is off
    plat_once(&once, local_init, NULL);
    if (!RT_KNOB_ON(local_mode)) return;
    if (!rec_l.w) {   // never freed: the chunk threads live for the run
        rec_l.cap = local_words;
        if (!(rec_l.w = malloc((size_t)rec_l.cap * 8))) rt_fatal("vk: out of memory (a chunk's commands)");
    }
    rec_l.cb = cb, rec_l.n = 0;
}

void rec_local_sync(void) {
    if (rec_l.cb) local_flush();
}

void rec_local_end(void) {
    rec_local_sync();
    rec_l.cb = NULL;
}

PlatThread *vk_rec_thread(void) { return __atomic_load_n(&rec_thread, __ATOMIC_ACQUIRE); }

void rec_begin(VkCommandBuffer cb) {
    static int mode = -1;
    if (mode < 0) {
        mode = rt_knob("VK_RECORDER", "1");
        if (mode) {
            plat_event_init(&wake_ev, 0, 0);
            plat_event_init(&tail_ev, 0, 0);
            rec_thread = plat_thread_new(rec_main, NULL, "vk recorder");
            if (!rec_thread) {
                rt_log("vk_rec: no recorder thread: the replay makes its Vulkan calls itself");
                mode = 0;
            } else {
                rt_log("vk_rec: the replay's Vulkan commands are made by a recorder thread%s",
                       mode == 2 ? " in the B blocks (MKW_AB)" : "");
            }
        }
    }
    if (rec_diff_on < 0) rec_diff_on = rt_knob("REC_DIFF", "0");
    RS_.parts++;
    if (!RT_KNOB_ON(mode)) return;
    RS_.parts_on++;
    rec_cb = cb;   // the recorder is idle: rec_end drained it
    rec_live = 1;
    if (rec_slots_on) rec_slots_reset();
}

void rec_end(void) {
    if (!rec_live) return;
    rec_suspend();
}

void rec_stats_log(void) {
    if (!(rt_trace & RT_TRACE_PERF) || !RS_.parts) return;
    rt_log("vk_rec: %llu of %llu parts recorded by the recorder: %llu packets (%.1f MiB); %llu drains waited for it, "
           "%.2f ms in all, %llu made what was left themselves, %.2f ms (%llu of both for a call without a packet); ring "
           "full %llu times (%.2f ms)",
           (unsigned long long)RS_.parts_on, (unsigned long long)RS_.parts, (unsigned long long)RS_.packets,
           RS_.words * 8 / 1048576.0, (unsigned long long)RS_.waits, RS_.wait_ns / 1e6, (unsigned long long)RS_.own,
           RS_.own_ns / 1e6, (unsigned long long)RS_.fallbacks, (unsigned long long)RS_.full_waits, RS_.full_ns / 1e6);
    memset(&RS_, 0, sizeof RS_);
}

void rec_fallback(void) {
    if (rec_l.on) local_flush();
    else rec_drain(), RS_.fallbacks++, rec_cap_note_fallback();
}
uint64_t rec_put_pos(void) { return put_h; }
const uint64_t *rec_ring_word(uint64_t pos) { return &ring[pos % RING_WORDS]; }
#define put rec_any_put
#define pub rec_any_pub
#define tail_copy rec_tail_copy

void *rec_tail_copy(uint8_t **at, const void *arr, size_t bytes) {
    if (!arr || !bytes) return NULL;
    void *d = *at;
    memcpy(d, arr, bytes);
    *at += (bytes + 7) & ~(size_t)7;
    return d;
}
// ---- fixed-size commands: the arguments after cb, as a struct

#define FIXED(name, params, call_args, ...)                                                                             \
    typedef struct { __VA_ARGS__; } A_##name;                                                                          \
    void rc_vkCmd##name params {                                                                                       \
        if (!OWNED(cb)) { vkCmd##name call_args; return; }                                                             \
        A_##name *a = put(R_##name, sizeof *a);                                                                        \
        PACK_##name;                                                                                                    \
        pub();                                                                                                          \
    }

#define PACK_BeginQuery *a = (A_BeginQuery){p, q, f}
FIXED(BeginQuery, (VkCommandBuffer cb, VkQueryPool p, uint32_t q, VkQueryControlFlags f), (cb, p, q, f),
      VkQueryPool p; uint32_t q; VkQueryControlFlags f)
#define PACK_BindIndexBuffer *a = (A_BindIndexBuffer){b, o, t}
FIXED(BindIndexBuffer, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, VkIndexType t), (cb, b, o, t), VkBuffer b;
      VkDeviceSize o; VkIndexType t)
// Not FIXED: MKW_GPU_GUARD notes the bind on both paths (vk_guard.c).
void rc_vkCmdBindPipeline(VkCommandBuffer cb, VkPipelineBindPoint bp, VkPipeline p) {
    if (vk_guard_on()) vk_guard_bound_pipe(cb, bp, p);
    if (!OWNED(cb)) { vkCmdBindPipeline(cb, bp, p); return; }
    A_BindPipeline *a = put(R_BindPipeline, sizeof *a);
    *a = (A_BindPipeline){bp, p};
    pub();
}
#define PACK_Dispatch *a = (A_Dispatch){x, y, z}
FIXED(Dispatch, (VkCommandBuffer cb, uint32_t x, uint32_t y, uint32_t z), (cb, x, y, z), uint32_t x, y, z)
#define PACK_DispatchIndirect *a = (A_DispatchIndirect){b, o}
FIXED(DispatchIndirect, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o), (cb, b, o), VkBuffer b; VkDeviceSize o)
#define PACK_Draw *a = (A_Draw){n, i, f, fi}
FIXED(Draw, (VkCommandBuffer cb, uint32_t n, uint32_t i, uint32_t f, uint32_t fi), (cb, n, i, f, fi), uint32_t n, i, f, fi)
#define PACK_DrawIndexed *a = (A_DrawIndexed){n, i, f, v, fi}
FIXED(DrawIndexed, (VkCommandBuffer cb, uint32_t n, uint32_t i, uint32_t f, int32_t v, uint32_t fi), (cb, n, i, f, v, fi),
      uint32_t n, i, f; int32_t v; uint32_t fi)
#define PACK_DrawIndexedIndirect *a = (A_DrawIndexedIndirect){b, o, n, s}
FIXED(DrawIndexedIndirect, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, uint32_t n, uint32_t s), (cb, b, o, n, s),
      VkBuffer b; VkDeviceSize o; uint32_t n, s)
// The indirect draws without the recorder ran on the guest thread into the command buffer the recorder thread was
// recording (run97/run98: SIGSEGV in RADV, validation "THREADING ERROR" and "must be issued inside a render pass").
#define PACK_DrawIndexedIndirectCount *a = (A_DrawIndexedIndirectCount){b, o, cb2, co, n, s}
FIXED(DrawIndexedIndirectCount, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, VkBuffer cb2, VkDeviceSize co, uint32_t n,
                                 uint32_t s), (cb, b, o, cb2, co, n, s),
      VkBuffer b; VkDeviceSize o; VkBuffer cb2; VkDeviceSize co; uint32_t n, s)
#define PACK_DrawIndirect *a = (A_DrawIndirect){b, o, n, s}
FIXED(DrawIndirect, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, uint32_t n, uint32_t s), (cb, b, o, n, s),
      VkBuffer b; VkDeviceSize o; uint32_t n, s)
#define PACK_DrawIndirectCount *a = (A_DrawIndirectCount){b, o, cb2, co, n, s}
FIXED(DrawIndirectCount, (VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, VkBuffer cb2, VkDeviceSize co, uint32_t n,
                          uint32_t s), (cb, b, o, cb2, co, n, s),
      VkBuffer b; VkDeviceSize o; VkBuffer cb2; VkDeviceSize co; uint32_t n, s)
#define PACK_EndQuery *a = (A_EndQuery){p, q}
FIXED(EndQuery, (VkCommandBuffer cb, VkQueryPool p, uint32_t q), (cb, p, q), VkQueryPool p; uint32_t q)
#define PACK_EndRendering (void)a
FIXED(EndRendering, (VkCommandBuffer cb), (cb), int unused)
_Thread_local VkLean vk_lean;   // MKW_BARRIER_LEAN (vk_lean.h)

// Not FIXED: it is noted for the barrier after it (vk_lean.h).
typedef struct { VkBuffer b; VkDeviceSize o, n; uint32_t v; } A_FillBuffer;
void rc_vkCmdFillBuffer(VkCommandBuffer cb, VkBuffer b, VkDeviceSize o, VkDeviceSize n, uint32_t v) {
    vk_lean_mark(&vk_lean, cb);
    if (!OWNED(cb)) { vkCmdFillBuffer(cb, b, o, n, v); return; }
    A_FillBuffer *a = put(R_FillBuffer, sizeof *a);
    *a = (A_FillBuffer){b, o, n, v};
    pub();
}
#define PACK_ResetQueryPool *a = (A_ResetQueryPool){p, f, n}
FIXED(ResetQueryPool, (VkCommandBuffer cb, VkQueryPool p, uint32_t f, uint32_t n), (cb, p, f, n), VkQueryPool p;
      uint32_t f, n)
#define PACK_SetBlendConstants memcpy(a->c, c, sizeof a->c)
FIXED(SetBlendConstants, (VkCommandBuffer cb, const float c[4]), (cb, c), float c[4])
#define PACK_SetCullMode a->v = m
FIXED(SetCullMode, (VkCommandBuffer cb, VkCullModeFlags m), (cb, m), VkCullModeFlags v)
#define PACK_SetDepthBias *a = (A_SetDepthBias){c, cl, s}
FIXED(SetDepthBias, (VkCommandBuffer cb, float c, float cl, float s), (cb, c, cl, s), float c, cl, s)
#define PACK_SetDepthBiasEnable a->v = v
FIXED(SetDepthBiasEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetDepthCompareOp a->v = v
FIXED(SetDepthCompareOp, (VkCommandBuffer cb, VkCompareOp v), (cb, v), VkCompareOp v)
#define PACK_SetDepthTestEnable a->v = v
FIXED(SetDepthTestEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetDepthWriteEnable a->v = v
FIXED(SetDepthWriteEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetFrontFace a->v = v
FIXED(SetFrontFace, (VkCommandBuffer cb, VkFrontFace v), (cb, v), VkFrontFace v)
#define PACK_SetPrimitiveRestartEnable a->v = v
FIXED(SetPrimitiveRestartEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetPrimitiveTopology a->v = v
FIXED(SetPrimitiveTopology, (VkCommandBuffer cb, VkPrimitiveTopology v), (cb, v), VkPrimitiveTopology v)
#define PACK_SetRasterizerDiscardEnable a->v = v
FIXED(SetRasterizerDiscardEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetStencilCompareMask *a = (A_SetStencilCompareMask){f, v}
FIXED(SetStencilCompareMask, (VkCommandBuffer cb, VkStencilFaceFlags f, uint32_t v), (cb, f, v), VkStencilFaceFlags f;
      uint32_t v)
#define PACK_SetStencilOp *a = (A_SetStencilOp){f, x, y, z, d}
FIXED(SetStencilOp, (VkCommandBuffer cb, VkStencilFaceFlags f, VkStencilOp x, VkStencilOp y, VkStencilOp z, VkCompareOp d),
      (cb, f, x, y, z, d), VkStencilFaceFlags f; VkStencilOp x, y, z; VkCompareOp d)
#define PACK_SetStencilReference *a = (A_SetStencilReference){f, v}
FIXED(SetStencilReference, (VkCommandBuffer cb, VkStencilFaceFlags f, uint32_t v), (cb, f, v), VkStencilFaceFlags f;
      uint32_t v)
#define PACK_SetStencilTestEnable a->v = v
FIXED(SetStencilTestEnable, (VkCommandBuffer cb, VkBool32 v), (cb, v), VkBool32 v)
#define PACK_SetStencilWriteMask *a = (A_SetStencilWriteMask){f, v}
FIXED(SetStencilWriteMask, (VkCommandBuffer cb, VkStencilFaceFlags f, uint32_t v), (cb, f, v), VkStencilFaceFlags f;
      uint32_t v)
#define PACK_WriteTimestamp *a = (A_WriteTimestamp){s, p, q}
FIXED(WriteTimestamp, (VkCommandBuffer cb, VkPipelineStageFlagBits s, VkQueryPool p, uint32_t q), (cb, s, p, q),
      VkPipelineStageFlagBits s; VkQueryPool p; uint32_t q)
#define PACK_WriteTimestamp2 *a = (A_WriteTimestamp2){s, p, q}
FIXED(WriteTimestamp2, (VkCommandBuffer cb, VkPipelineStageFlags2 s, VkQueryPool p, uint32_t q), (cb, s, p, q),
      VkPipelineStageFlags2 s; VkQueryPool p; uint32_t q)

// ---- the recorder's side

static void make_call(VkCommandBuffer cb, uint32_t op, void *p) {
    switch (op) {
#define F(name, ...) case R_##name: { A_##name *a = p; vkCmd##name(cb, __VA_ARGS__); break; }
    F(BeginQuery, a->p, a->q, a->f)
    F(BindIndexBuffer, a->b, a->o, a->t)
    F(BindPipeline, a->bp, a->p)
    F(Dispatch, a->x, a->y, a->z)
    F(DispatchIndirect, a->b, a->o)
    F(Draw, a->n, a->i, a->f, a->fi)
    F(DrawIndexed, a->n, a->i, a->f, a->v, a->fi)
    F(DrawIndexedIndirect, a->b, a->o, a->n, a->s)
    F(DrawIndexedIndirectCount, a->b, a->o, a->cb2, a->co, a->n, a->s)
    F(DrawIndirect, a->b, a->o, a->n, a->s)
    F(DrawIndirectCount, a->b, a->o, a->cb2, a->co, a->n, a->s)
    F(EndQuery, a->p, a->q)
    F(FillBuffer, a->b, a->o, a->n, a->v)
    F(ResetQueryPool, a->p, a->f, a->n)
    F(SetBlendConstants, a->c)
    F(SetCullMode, a->v)
    F(SetDepthBias, a->c, a->cl, a->s)
    F(SetDepthBiasEnable, a->v)
    F(SetDepthCompareOp, a->v)
    F(SetDepthTestEnable, a->v)
    F(SetDepthWriteEnable, a->v)
    F(SetFrontFace, a->v)
    F(SetPrimitiveRestartEnable, a->v)
    F(SetPrimitiveTopology, a->v)
    F(SetRasterizerDiscardEnable, a->v)
    F(SetStencilCompareMask, a->f, a->v)
    F(SetStencilOp, a->f, a->x, a->y, a->z, a->d)
    F(SetStencilReference, a->f, a->v)
    F(SetStencilTestEnable, a->v)
    F(SetStencilWriteMask, a->f, a->v)
    F(WriteTimestamp, a->s, a->p, a->q)
    F(WriteTimestamp2, a->s, a->p, a->q)
    F(SetViewportWithCount, a->n, a->v)
    F(SetScissorWithCount, a->n, a->r)
    F(BindDescriptorSets, a->bp, a->l, a->first, a->n, a->s, a->nd, a->d)
    F(BindVertexBuffers2, a->first, a->n, a->b, a->o, a->sz, a->st)
    F(ClearAttachments, a->na, a->a, a->nr, a->r)
    case R_ClearColorImage: { A_ClearImage *a = p; vkCmdClearColorImage(cb, a->i, a->l, &a->v.c, a->n, a->r); break; }
    case R_ClearDepthStencilImage: {
        A_ClearImage *a = p;
        vkCmdClearDepthStencilImage(cb, a->i, a->l, &a->v.ds, a->n, a->r);
        break;
    }
    F(PushConstants, a->l, a->st, a->o, a->n, a->v)
#undef F
    case R_EndRendering: vkCmdEndRendering(cb); break;
    case R_BlitImage: { A_Img *a = p; vkCmdBlitImage(cb, a->s, a->sl, a->d, a->dl, a->n, a->r, a->f); break; }
    case R_CopyImage: { A_Img *a = p; vkCmdCopyImage(cb, a->s, a->sl, a->d, a->dl, a->n, a->r); break; }
    case R_ResolveImage: { A_Img *a = p; vkCmdResolveImage(cb, a->s, a->sl, a->d, a->dl, a->n, a->r); break; }
    case R_CopyBuffer: { A_Xfer *a = p; vkCmdCopyBuffer(cb, (VkBuffer)a->s, (VkBuffer)a->d, a->n, a->r); break; }
    case R_CopyBufferToImage: {
        A_Xfer *a = p;
        vkCmdCopyBufferToImage(cb, (VkBuffer)a->s, (VkImage)a->d, a->l, a->n, a->r);
        break;
    }
    case R_CopyImageToBuffer: {
        A_Xfer *a = p;
        vkCmdCopyImageToBuffer(cb, (VkImage)a->s, a->l, (VkBuffer)a->d, a->n, a->r);
        break;
    }
    case R_PipelineBarrier2: vkCmdPipelineBarrier2(cb, p); break;
    case R_BeginRendering: vkCmdBeginRendering(cb, p); break;
    case R_PushTpl: { A_PushTpl *a = p; a->fn(cb, a->tpl, a->l, a->set, a->data); break; }
    case R_Push: { A_Push *a = p; a->fn(cb, a->bp, a->l, a->set, a->n, a->w); break; }
    case R_VertexInput: { A_VertexInput *a = p; a->fn(cb, a->nb, a->b, a->na, a->v); break; }
    case R_Bool: { A_Bool *a = p; a->fn(cb, a->v); break; }
    case R_PolygonMode: { A_PolygonMode *a = p; a->fn(cb, a->m); break; }
    case R_DrawMesh: { A_DrawMesh *a = p; a->fn(cb, a->x, a->y, a->z); break; }
    case R_Marker: { A_Marker *a = p; a->fn(cb, a->stage, a->b, a->o, a->v); break; }
    case R_Checkpoint: { A_Checkpoint *a = p; a->fn(cb, a->m); break; }
    case R_UpdTpl: { A_UpdTpl *a = p; a->fn(a->dev, a->set, a->tpl, a->data); break; }
    case R_BlendEnable: { A_Targets *a = p; ((PFN_vkCmdSetColorBlendEnableEXT)a->fn)(cb, a->first, a->n, a->v); break; }
    case R_BlendEquation: { A_Targets *a = p; ((PFN_vkCmdSetColorBlendEquationEXT)a->fn)(cb, a->first, a->n, a->v); break; }
    case R_WriteMask: { A_Targets *a = p; ((PFN_vkCmdSetColorWriteMaskEXT)a->fn)(cb, a->first, a->n, a->v); break; }
    default: rt_fatal("vk_rec: unknown packet %u", op);
    }
}

static void exec_packet(uint32_t op, void *p) { make_call(rec_cb, op, p); }
