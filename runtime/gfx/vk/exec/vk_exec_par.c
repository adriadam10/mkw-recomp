// MKW_REPLAY_PAR (default 1 with 4 or more physical cores, 0 below; "ab": in the B blocks): one submission's replay
// recorded on several threads. The game
// sends a race frame as one NVN command buffer of 2,500-3,100 draws, and one thread records it in 16-23 ms
//. Here a light walk follows the replay state through the submission's ops
// without recording (0.5 ms a race frame, walk1) and cuts them into chunks of MKW_REPLAY_PAR_DRAWS draws and
// dispatches, keeping a copy of the state (VkExec) at each cut. The chunks are recorded at once, each on a thread with
// its copy into a command buffer of its own (vk_exec_chunk_begin starts it as a split does: nothing bound), the
// replay thread taking chunks too. The replay thread sends the chunks to the queue in order as they are ready
// (vk_sync_split_with; the part before them goes with the first ones), between the chunks it records and then while it
// waits: one send at the end left the GPU idle for the whole recording, while the serial replay sends a part every
// 64 draws (pab1/pab1i: recording 20.6 -> 12.7 ms a frame, the frame +5.5 ms).
// - Texture uploads were already per submission (one check per submission against its start's snapshot of written
//   pages, make_fresh_snap): all of them before the first chunk is what the serial replay does for its first part.
// - What a draw reads of earlier ops' effects stays in order: the replay state (the walk's copies), the inline uniform
//   updates (the walk lists them; vk_exec_draw_upd_seed), the GPU-written ranges (note_written, per command buffer;
//   each reported at the fence by one thread only, vk_exec_written.c).
// - Conditional rendering is a CPU-side decision at record time (vk_exec_xfer.c): the walk decides each condition in op
//   order, with the submission's own earlier reports as pending, and the chunks use its decisions (a race frame has one).
// - Kept serial: samples-passed counters (queries and their completion order; none in a race, walk1), and every
//   diagnosis that times ops or dumps a frame.
// - The uniform snapshot drops (vk_usnap_drop, ~0.5 per submission, walk1) are made where a chunk records them: a later
//   chunk recorded first would bind the copy instead of the GPU's bytes (img-rev: whole frames black). Drops carry
//   their replay position (vk_usnap.c), and the join records again, in order, each chunk that bound a copy at a
//   position after a drop (fix_order). Dropping the recently written regions ahead instead made the draws before the
//   write read guest memory: black as well (img-rev2).
// - The walk hands each chunk out as soon as it is past its end (MKW_REPLAY_PAR_PIPE): walking the whole submission
//   first left the GPU idle for the walk (2.1 ms a race submission on the i5-8400) and the frame +0.8 ms with chunks
//   although the GPU was busy 1.6-4.5 ms less (tl60a/tl60b, GTX 1050 Ti with MKW_FPS=60). A prescan rules out first
//   the ops the walk could not leave once chunks are out (samples-passed reports and resets), keeps cuts for the
//   queue switches and lists the texture slots, all checked before the walk (MKW_REPLAY_PAR_PRECHECK).
// - A serial head (MKW_REPLAY_PAR_HEAD, 256 draws, none with 12 processors; 0 off): the replay thread records the start,
//   as the serial replay does (its first part sent after MKW_SPLIT_US), up to the first target change after that many
//   draws; the prescan and the slot check then run while the GPU works on it. Before them, the GPU waited for both
//   and for chunk 0 on another thread: it began 5.4-6.3 ms after the game's last submit against ~2.4 serial, and the
//   frame was +3.8 ms with chunks (pp63a/pp63b, GTX 1050 Ti, 1 player, MKW_FPS=60). With the head it begins 1.5-2.4
//   ms after, as serial, and the frame is +0.28 ms with the scene balanced, within noise (hd3a/hd3b).
// MKW_REPLAY_WALK=1 (diagnosis): the walk alone, timed, without chunks.
#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "prof.h"
#include "host.h"
#include "nvn_api.h"
#include "prof.h"
#include "vk.h"
#include "vk_draw_internal.h"
#include "vk_exec.h"
#include "vk_temporal.h"
#include "vk_seg.h"
#include "vk_stereo.h"
#include "platform/platform.h"
#define XXH_INLINE_ALL
#include <xxhash.h>

#define MAX_CHUNKS VK_SPLIT_EXTRA
// Draws a chunk with 8 or more physical cores (384 with fewer; MKW_REPLAY_PAR_DRAWS). A race's main pass came in chunks of
// 300-384 draws and up to 4.5 ms, and every replay over ~7.5 ms waited for one of them with the other threads idle.
// In-race A/B against 384, 24 karts, Ryzen 7 5700X3D and RX 7900 XT at 4K: frame -0.92 ms +-0.52, replay -0.73 +-0.40
// (11 pairs of 4 s, 30/12/2026). Each cut inside a pass costs GPU time (MKW_REPLAY_PAR_INPASS below); that card gains in
// all, a slow one next to such a CPU is not measured.
#define CHUNK_DRAWS_8 160
// A submission with more than 32 of those gets longer chunks, up to the 384 before (chunk_fit). Why: a four-player race
// reached MAX_CHUNKS in every one of 1,486 submissions at 160 and the rest went into one chunk of ~1,800 draws; at 384
// none did, with 55 at most, and the frame was 1.8 ms shorter (#1499, RX 7900 XT, 01/01/2027). The other chunks are cut
// at target changes and queue switches, about 26 there.
#define CHUNKS_BY_DRAWS 32
#define MAX_THREADS 16
#define DIMG_MAX 128
#define COST_CB 32       // MKW_REPLAY_PAR_COST: draws a bucket of the cost profile
#define COST_NB 512      // buckets (16,384 draws; a race submission has 2,100-3,100, ~10,500 with 4 players)
#define COST_SLOTS 4     // profiles, for submissions of different sizes in one frame

typedef VkExecPos Pos;

typedef struct {
    Pos pos;              // first op
    VkExec *ex;           // replay state at that op (the chunk's own copy, changed by its recording)
    VkExec *ex0;          // the same, kept for a second recording
    uint64_t op0;         // ops of the submission before it (its replay positions follow, vk_exec_op_pos)
    int d0;               // the walk's draws before it (MKW_TRACE=perf: draws per chunk)
    int upd0, cond0;      // inline uniform updates and conditions of the submission before it
    int dimg0;            // depth images bound before it (P.dimg; -1: more than DIMG_MAX)
    VkCommandBuffer cb;
    int bad;              // its recording failed (out of memory): cb must not be submitted
    uint64_t ns;          // its first recording's time (MKW_REPLAY_PAR_COST learns from it)
    double pred0;         // the walk's predicted cost at its start (MKW_REPLAY_PAR_COST, P.cost_run)
    uint64_t drops;       // uniform snapshot drops it made
    VkCompletionList done; // its completion callbacks, added in chunk order once every chunk is recorded
    VkExecFrame counters;  // its MKW_TRACE=gfx frame counters, summed into vk_exec_frame_all at the join
    VkUsnapLog ulog;       // the uniform snapshot regions it bound from the copy and those it dropped
    VkAliasLog alog;       // the alias copies its first recording made
    const VkExecHoist *ho;   // MKW_HOIST: it is a run of dispatches from further on, not the ops from pos
} Chunk;

typedef struct { VkCommandBuffer cb; uint64_t fence; } CbSlot;
typedef struct {
    VkCommandPool pool;   // one per thread: a pool is used by one thread at a time
    CbSlot *slot;
    int nslot, cslot;
} ThreadCbs;

// A submission left serial: a samples-passed report, reset or a conditional render (ops that must stay in order), under
// two chunks, counting on at the start.
enum { WHY_REPORT, WHY_RESET, WHY_COND, WHY_QUEUE, WHY_FEW, WHY_BUSY, WHY_TEMPORAL, WHY_N };

static struct {
    int mode, walk_diag, threads, chunk_draws, chunk_draws_b, chunk_limit, chunk_auto, inpass_mult, first_draws, reverse, warm, depth_off;
    int order[MAX_CHUNKS], norder;   // MKW_REPLAY_PAR_ORDER=a,b,c...: the first chunks taken in that order
    int cut, cut_op;                 // MKW_REPLAY_PAR_CUT, MKW_REPLAY_PAR_CUT_OP
    int oplog[2];                    // MKW_REPLAY_PAR_OPLOG
    uint64_t subs;
    // the plan of the submission being recorded
    Chunk ch[MAX_CHUNKS];
    VkExec *exbuf[MAX_CHUNKS], *exbuf0[MAX_CHUNKS];
    uint64_t plan_ops;
    int nch, plan_draws;
    int tail;                 // the walk stopped at the temporal upscaler's first draw: the rest is recorded in order
    Pos tail_pos;
    const void **upd;
    int nupd, cupd;
    VkCondPlanned *cond;  // the conditions' decisions, in op order (vk_exec_cond_plan)
    int ncond, ccond;
    VkCondPlan cplan;
    VkExec end;
    VkExecQueues wq;          // the walk's queue states (OP_QUEUE)
    uint32_t *tids;           // the texture slots the submission may sample (precheck)
    int ntid, ctid;
    VkImage dimg[DIMG_MAX];   // the depth images the walk bound, in order of first binding (vk_exec_chunk_begin)
    int ndimg, dimg_over;
    VkImage wdimg;            // the walk's current depth image
    uint32_t wdlayers;        // its layers
    VkImage dc_img;           // a layered depth image whose clears have begun and not reached every layer: no cut
    uint32_t dc_left;
    // the job
    const uint64_t *handles;
    int n;
    uint64_t fence;
    uint64_t next;        // the job's generation in the high half, the next chunk to take in the low one
    int ready[MAX_CHUNKS]; // chunk recorded (its thread is done with it)
    int sent;             // chunks sent to the queue, in order
    uint64_t part[MAX_CHUNKS];   // the part value each one went with
    uint64_t wb_fence;    // the submission recorded in chunks whose written ranges vk_exec_par_wb_early hands over, 0 none
    VkExec *ex;           // the replay thread's state: its command buffer takes the first send's part before the chunks
    uint32_t gen;
    PlatMutex lock;
    PlatCond work, finished;
    ThreadCbs tcb[MAX_THREADS + 1];   // 0: the replay thread
    // since the last perf line
    uint64_t t_job, first_ns;   // when the chunks were handed out; summed: until the first send (the GPU starts there)
    uint64_t n_tail, n_tdraws;   // submissions with a tail in order, and its draws
    uint64_t n_par, n_serial[WHY_N], n_chunks, n_draws, walk_ns, rec_ns, max_rec_ns, drops_early, w_subs, w_frames0, n_cond, n_again;
    uint64_t n_inpass;    // chunks cut inside a pass (at twice their draws without a target change)
    uint64_t n_qcut;      // chunks cut at a queue switch
    uint64_t n_pre, pre_ns;   // slots checked ahead, and the time (precheck)
    uint64_t prescan_ns, plan_ns, chunk_add_ns, set_rt_ns, usnap_join_ns;   // MKW_TRACE=perf walk breakdown
    uint64_t work_ns, max_work_ns;   // chunk_record on every thread, summed (atomic), and the longest chunk
    // per chunk index (atomic): recording time, time from the job's start to its end, chunks; and its draws (walk).
    // A Grand Prix submission's longest chunk took 4.5-6.7 ms of ~20 summed over 13 (tl-gp-1080, 27/11/2026): which
    // index it is, and whether it holds the sends back, decides between cutting it smaller and making its ops cheaper.
#define CH_STAT 24
    uint64_t ch_ns[CH_STAT], ch_rdy[CH_STAT], ch_n[CH_STAT], ch_draws[CH_STAT], ch_dr[CH_STAT];
    uint64_t n_dchold;    // in-pass cuts due (twice the chunk's draws) held by a layered depth clear (dc_img)
    // where the first send waits (summed over submissions): chunk 0's draws, walk start to its hand-out, to its record
    uint64_t t_walk, ch0_draws, ch0_pub_ns, ch0_rdy_ns;
    int wdraws;           // the walk's draws so far
    int precheck;         // MKW_REPLAY_PAR_PRECHECK (default 1)
    int inpass;           // MKW_REPLAY_PAR_INPASS (default 1): those cuts made
    int threads_a, threads_now;   // MKW_REPLAY_PAR_THREADS_B: chunk threads in the A blocks, and this job's
    int inpass_one;       // MKW_REPLAY_PAR_INPASS_ONE: a pass cut at the chunk's draws, not twice them (knob)
    // MKW_REPLAY_PAR_PIPE: chunks handed out while the walk goes on (pipe_now: in this submission)
    int pipe, pipe_now;
    int ew, ew_now;   // MKW_EARLY_WALK
    int plan_drop, plan_drop_now;   // MKW_PLAN_DROP (default 1): pre-stamp usnap drop_at during plan()
    struct { uint64_t addr, size, pos; } *pdrop;
    int npdrop, cpdrop;
    int avail;            // chunks handed out (the walk is past their end); the others wait for it
    int walking;          // the walk of the job is not done: chunks past avail may still come
    int pre_from;         // tids[] checked ahead up to here
    int qleft, qseen;     // the submission's OP_QUEUE ops the walk has not reached: cuts kept for them; those it has
    int scan, scan_now;   // MKW_REPLAY_PAR_SCAN: the prescan made on early_walk's thread while the head is recorded
    uint64_t n_pipe;      // submissions whose first chunk was handed out before the walk ended
    int head_draws;       // MKW_REPLAY_PAR_HEAD
    int head_ab;          // MKW_REPLAY_PAR_HEAD=ab[:N]: N (256) draws in the A blocks, no head in the B blocks
    int head_now;         // the walk is still in the serial head (the replay thread records each op)
    int head_at;          // the walk's draws where the head ended (chunk 0 starts there); -1: no head ended
    uint64_t n_head, head_ndraws, head_ns;   // heads ended, their draws and time
    VkExecShadow shc;     // MKW_SHADOW_DRAWS census of the walk past the head (vk_exec_shadow_walk), applied with chunks
    int pre_draws;        // the draws prescan passed (from where it began)
    // MKW_REPLAY_PAR_COST (cost_begin): the knob; this walk cuts by cost too; its profile, the predicted ns of the walk
    // past the head and a chunk's cap; ns a draw where the profile has none
    int cost, cost_now, cost_slot;
    double cost_run, cost_cap;
    float cost_mean;
    uint64_t n_costsub, n_costcut;    // since the last perf line: submissions walked with a profile, cuts made by cost
    uint64_t n_costidle;              // and those with a profile where no chunk could reach the cap (cost_begin)
    double cost_err_ns, cost_meas_ns; // and their chunks' predicted cost against the measured: |difference|, measured
    struct { int draws; uint64_t used; float ns[COST_NB]; } cost_prof[COST_SLOTS];
} P;


static void dimg_note(VkImage img) {
    for (int i = 0; i < P.ndimg; i++)
        if (P.dimg[i] == img) return;
    if (P.ndimg == DIMG_MAX) P.dimg_over = 1;
    else P.dimg[P.ndimg++] = img;
}

static int is_draw(uint32_t op) {
    return op == OP_DRAW || op == OP_DRAW_IDX || op == OP_DRAW_IDX_IND || op == OP_DISPATCH || op == OP_DISPATCH_IND ||
           op == OP_DRAW_MESH;
}

// Moves p to the next op that is not BEGIN, END, JUMP or CALL; 0 past the submission's last op.
int vk_exec_settle(Pos *p, const uint64_t *handles, int n) {
    for (;;) {
        const op_hdr *h = p->h;
        if (h->size < sizeof *h || (h->size & 7) || h->op >= OP_COUNT_) {
            nvn_copy_explain(h);
            rt_fatal("vk: corrupt command record at %p: op %u size %u", (const void *)h, h->op, h->size);
        }
        const p_jump *j = nvn_op_payload(h);
        switch (h->op) {
        case OP_BEGIN: p->h = nvn_op_next(h); break;
        case OP_JUMP: p->h = (const op_hdr *)(uintptr_t)j->target; break;
        case OP_CALL:
            if (p->depth >= VK_EXEC_CALL_DEPTH) rt_fatal("vk: command buffer calls nested deeper than %d", VK_EXEC_CALL_DEPTH);
            p->ret[p->depth++] = nvn_op_next(h);
            p->h = nvn_op_first(j->target);
            break;
        case OP_END:
            if (p->depth) { p->h = p->ret[--p->depth]; break; }
            if (++p->hi >= n) return 0;
            p->h = nvn_op_first(handles[p->hi]);
            break;
        default: return 1;
        }
    }
}

static inline int settle_fast(Pos *p, const uint64_t *handles, int n) {
    const op_hdr *h = p->h;
    if (__builtin_expect(h->op > OP_CALL && h->op < OP_COUNT_ && h->size >= sizeof *h && !(h->size & 7), 1))
        return 1;
    return vk_exec_settle(p, handles, n);
}

// Safe only after prescan() has already walked the exact same submission stream through settle_fast()/vk_exec_settle(),
// which validated every op's opcode range, header size, and 8-byte alignment (and would have fataled otherwise).
// Only OP_END / OP_CALL (both <= OP_CALL) still need vk_exec_settle() to step across handles or call returns.
static inline int settle_trusted(Pos *p, const uint64_t *handles, int n) {
    if (__builtin_expect(p->h->op > OP_CALL, 1)) return 1;
    return vk_exec_settle(p, handles, n);
}

// MKW_EARLY_WALK (default 1; "ab"): MKW_EARLY_PART's walk of what the submission writes (vk_exec_early.c) on its own
// thread, begun with the submission, instead of inside plan. In plan it ended with plan's walk, and every part sent
// before that (MKW_REPLAY_PAR_PIPE hands chunks out during the walk) could make no page final: the shadow cascades'
// block, written by dispatches at ops 1 142-1 394 of ~52 000 (chunk 0, ready ~1 ms in), was final only with the last
// part, plan's walk taking 8-20 ms a frame (wcasc4, GTX 1050 Ti). The writes alone take 0.74 ms a submission.
// Positions: the op's ordinal in settle's order from the first, as plan's (plan_ops + 1) and vk_exec_op_pos.
static struct {
    PlatMutex m;
    PlatCond cv;
    const uint64_t *handles;
    int n, go, busy;
    int writes;                  // MKW_EARLY_WALK's list
    int scanning;                // the prescan is not done yet: it comes first, and the head's end waits for it alone
    int scan, all, nupd, ncond, nqueue;   // MKW_REPLAY_PAR_SCAN: the prescan, and what it gave
} EW = {.m = PLAT_MUTEX_INIT, .cv = PLAT_COND_INIT};

static int prescan(const Pos *from, const uint64_t *handles, int n, int *nupd, int *ncond, int *nqueue);

static void early_walk(void *u) {
    (void)u;
    for (;;) {
        plat_mutex_lock(&EW.m);
        while (!EW.go) plat_cond_wait(&EW.cv, &EW.m);
        EW.go = 0;
        plat_mutex_unlock(&EW.m);
        vk_frame_thread();
        vk_place_helper();
        const Pos first = {0, 0, nvn_op_first(EW.handles[0]), {0}};
        if (EW.scan) {
            EW.all = prescan(&first, EW.handles, EW.n, &EW.nupd, &EW.ncond, &EW.nqueue);
            plat_mutex_lock(&EW.m);
            EW.scanning = 0;
            plat_cond_broadcast(&EW.cv);
            plat_mutex_unlock(&EW.m);
        }
        if (EW.writes) {
            Pos p = first;
            uint64_t pos = 0;
            while (settle_fast(&p, EW.handles, EW.n)) {
                const op_hdr *h = p.h;
                vk_exec_early_op(h, ++pos);
                vk_exec_hoist_op(&p, pos);
                p.h = nvn_op_next(h);
            }
            vk_exec_hoist_end();
            vk_exec_early_end();
        }
        plat_mutex_lock(&EW.m);
        EW.busy = 0;
        plat_cond_broadcast(&EW.cv);
        plat_mutex_unlock(&EW.m);
    }
}

static void early_walk_start(const VkExec *ex0, const uint64_t *handles, int n, int writes, int scan) {
    static int started;
    if (!started && !(started = plat_thread_spawn(early_walk, NULL, "mkw-early-walk", 0)))
        rt_fatal("vk: cannot start the early part's walk thread (MKW_EARLY_WALK=0 runs it in the replay's walk)");
    if (writes) vk_exec_hoist_begin(ex0), vk_exec_early_begin(ex0->fence);   // the list emptied here, on the replay thread, before the thread fills it
    plat_mutex_lock(&EW.m);
    EW.handles = handles, EW.n = n, EW.writes = writes, EW.scan = EW.scanning = scan, EW.go = 1, EW.busy = 1;
    plat_cond_broadcast(&EW.cv);
    plat_mutex_unlock(&EW.m);
}

// The head's end, for what the prescan gave. With the game a frame ahead the same thread lists the submission's writes
// next: waited for too, the replay thread stood 2.0-2.9 ms a frame here with two players (def2b, GTX 1050 Ti, 02/01/2027).
static void early_scan_join(void) {
    plat_mutex_lock(&EW.m);
    while (EW.scanning) plat_cond_wait(&EW.cv, &EW.m);
    plat_mutex_unlock(&EW.m);
}

static void early_walk_join(void) {   // before the submission's records may be reused
    plat_mutex_lock(&EW.m);
    while (EW.busy) plat_cond_wait(&EW.cv, &EW.m);
    plat_mutex_unlock(&EW.m);
}

// Before the walk, with MKW_HOIST_PAGES (a diagnosis, vk_exec_hoist.c): every program the submission binds translated, so
// that the walk knows what each writes. 1: the walk is to be waited for.
static int hoist_know(const VkExec *ex0, const uint64_t *handles, int n) {
    static VkExec w;
    if (!cfg_get("MKW_HOIST_PAGES")) return 0;
    w = *ex0;
    for (Pos p = {0, 0, nvn_op_first(handles[0]), {0}}; settle_fast(&p, handles, n); p.h = nvn_op_next(p.h)) {
        if (p.h->op != OP_BIND_PROGRAM) continue;
        int present;
        w.prog = ((const p_bind_program *)nvn_op_payload(p.h))->prog;
        for (int st = 0; st < NVN_BIND_STAGES; st++) shader_for(&w, st, &present);
    }
    return 1;
}

// Per-submission deduplication bitset for P.tids (20-bit texture slot ids): avoids pushing ~30,000 duplicate ids
// during prescan and probing vk_texture_checked 20x per unique slot in precheck. Cleared in O(P.ntid).
static uint64_t tid_seen[(1u << 20) / 64];

static void tid_reset(void) {
    for (int i = 0; i < P.ntid; i++) {
        uint32_t id = P.tids[i];
        tid_seen[id >> 6] &= ~(1ull << (id & 63));
    }
    P.ntid = P.pre_from = 0;
}

static void tid_note(const uint64_t *h, int n) {
    for (int i = 0; i < n; i++) {
        if (!h[i]) continue;
        uint32_t id = (uint32_t)(h[i] & 0xfffff);   // the slot id (vk_exec_bind.c tex_info)
        uint64_t bit = 1ull << (id & 63);
        if (tid_seen[id >> 6] & bit) continue;
        tid_seen[id >> 6] |= bit;
        if (P.ntid == P.ctid) {
            P.ctid = P.ctid ? P.ctid * 2 : 4096;
            if (!(P.tids = realloc(P.tids, sizeof *P.tids * (size_t)P.ctid))) rt_fatal("vk: out of memory (replay chunks)");
        }
        P.tids[P.ntid++] = id;
    }
}

// The once-per-submission check of every texture slot the submission may sample (vk_texture_by_id_locked: upload if
// the guest wrote it), made here under one vk_texture_lock (tex then slots) before the chunks start, instead of at
// each slot's first binding on a chunk's thread, where all of them took the lock (lpc1: 142 ms a second of waits on
// tex_lock with chunks, 5.5 serial). The check answers from the submission's write-watch snapshot, so making it
// earlier in the submission changes nothing; a slot bound and never sampled is checked as well. The chunks then find
// each slot checked (vk_texture_checked) and skip the lock. MKW_REPLAY_PAR_PRECHECK=0: as before, to measure.
// With MKW_REPLAY_PAR_PIPE, the slots noted since the last call, before the chunks holding them are handed out.
static void precheck(void) {
    if (P.pre_from >= P.ntid) return;
    uint64_t t0 = kern_now_ns();
    P.n_pre += vk_texture_precheck_batch(P.tids + P.pre_from, P.ntid - P.pre_from);
    P.pre_from = P.ntid;
    P.pre_ns += kern_now_ns() - t0;
}

static void job_start(void);
static void send_ready(int wait);

// The job: its chunks become takeable as they are handed out (P.avail), by the threads woken here.
static void job_start(void) {
    uint64_t u0 = kern_now_ns();
    vk_usnap_join();   // MKW_USNAP_SPLIT: the chunks bind from the whole snapshot
    P.usnap_join_ns += kern_now_ns() - u0;
    if (P.npdrop) {
        for (int i = 0; i < P.npdrop; i++) vk_usnap_drop_pos(P.pdrop[i].addr, P.pdrop[i].size, P.pdrop[i].pos);
        P.npdrop = 0;
    }
    P.t_job = kern_now_ns();
    for (int k = 0; k < MAX_CHUNKS; k++) __atomic_store_n(&P.ready[k], 0, __ATOMIC_RELEASE);
    plat_mutex_lock(&P.lock);
    uint32_t gen = ++P.gen;
    __atomic_store_n(&P.threads_now, P.threads_a < P.threads && !rt_ab() ? P.threads_a : P.threads, __ATOMIC_RELEASE);
    __atomic_store_n(&P.next, (uint64_t)gen << 32, __ATOMIC_RELEASE);
    P.walking = 1;
    plat_cond_broadcast(&P.work);
    plat_mutex_unlock(&P.lock);
}

// MKW_REPLAY_PAR_PIPE: chunks before `upto` are complete (the walk added the one after them): checked ahead, handed
// out to the threads, and the ready ones sent. The walk went first in full and the GPU got nothing until it ended:
// 2.1 ms a race submission on the i5-8400, the GPU idle 4.3 ms more a frame than serial (tl60a, 16/11/2026).
static void publish(int upto) {
    if (!P.pipe_now || upto <= P.avail) return;
    if (P.precheck) precheck();
    if (!P.avail) job_start(), P.ch0_pub_ns += P.t_job - P.t_walk, simtrace("c0", P.fence, 0, 0);   // chunks out
    plat_mutex_lock(&P.lock);
    __atomic_store_n(&P.avail, upto, __ATOMIC_RELEASE);
    plat_cond_broadcast(&P.work);
    plat_mutex_unlock(&P.lock);
    send_ready(0);
}

// Ops the walk cannot leave once chunks are handed out, counted first (one pass over the submission, no state): a
// samples-passed report or reset (serial), the queue switches (cuts kept for them) and the arrays' sizes (no realloc
// while threads read them); it notes the texture slots for the check ahead, too. 0: the submission stays serial.
static int prescan(const Pos *from, const uint64_t *handles, int n, int *nupd, int *ncond, int *nqueue) {
    Pos p = *from;
    *nupd = *ncond = *nqueue = 0;
    P.pre_draws = 0;
    int pre = P.precheck;
    while (settle_fast(&p, handles, n)) {
        const op_hdr *h = p.h;
        uint32_t op = h->op;
        p.h = nvn_op_next(h);
        switch (op) {
        case OP_DRAW: case OP_DRAW_IDX: case OP_DRAW_IDX_IND: case OP_DISPATCH: case OP_DISPATCH_IND: case OP_DRAW_MESH:
            P.pre_draws++;
            break;
        case OP_BIND_TEX:
            if (pre) {
                const p_bind_handles *b = nvn_op_payload(h);
                tid_note(b->h, b->n < 0 ? 0 : b->n > 32 ? 32 : b->n);
            }
            break;
        case OP_UPDATE_UB: ++*nupd; break;
        case OP_RENDER_COND: ++*ncond; break;
        case OP_QUEUE: ++*nqueue; break;
        case OP_REPORT_COUNTER:
            if (((const p_report_counter *)nvn_op_payload(h))->type == NVN_COUNTER_TYPE_SAMPLES_PASSED)
                return P.n_serial[WHY_REPORT]++, 0;
            break;
        case OP_RESET_COUNTER:
            if (((const p_reset_counter *)nvn_op_payload(h))->type == NVN_COUNTER_TYPE_SAMPLES_PASSED)
                return P.n_serial[WHY_RESET]++, 0;
            break;
        default: break;
        }
    }
    if (*nqueue > MAX_CHUNKS - 2) return P.n_serial[WHY_QUEUE]++, 0;
    return 1;
}

// The walk leaves the submission serial; never once chunks are handed out (prescan keeps those ops out of a pipelined
// walk: the chunks handed out would be recorded and the rest lost).
static int bail(int why) {
    if (P.avail) rt_fatal("vk: replay chunks: the walk left a submission serial (%d) after handing out chunks", why);
    return P.n_serial[why]++, 0;
}

static void chunk_add(const Pos *p, const VkExec *st) {
    uint64_t ca0 = kern_now_ns();
    Chunk *c = &P.ch[P.nch];
    if (!P.exbuf[P.nch] && !(P.exbuf[P.nch] = malloc(sizeof(VkExec)))) rt_fatal("vk: out of memory (replay chunks)");
    if (!P.exbuf0[P.nch] && !(P.exbuf0[P.nch] = malloc(sizeof(VkExec)))) rt_fatal("vk: out of memory (replay chunks)");
    c->ex0 = P.exbuf0[P.nch], c->op0 = P.plan_ops, c->d0 = P.wdraws;
    c->pos = *p, c->ex = P.exbuf[P.nch], c->upd0 = P.nupd, c->cond0 = P.ncond, c->cb = VK_NULL_HANDLE, c->drops = 0;
    c->ns = 0, c->pred0 = P.cost_run, c->ho = NULL;
    c->dimg0 = P.dimg_over || (P.depth_off && P.nch) ? -1 : P.ndimg;
    c->done.n = 0, c->ulog.nhit = c->ulog.nhpos = 0;
    memset(&c->counters, 0, sizeof c->counters);
    *c->ex = *st;
    if (P.nch == 1) P.ch0_draws += (uint64_t)(P.wdraws - (P.head_at > 0 ? P.head_at : 0));
    __atomic_store_n(&P.nch, P.nch + 1, __ATOMIC_RELEASE);
    publish(P.nch - 1);
    P.chunk_add_ns += kern_now_ns() - ca0;
}

// MKW_HOIST: before the op `at` (position ops + 1, a target change, the walk's state w), the runs of dispatches whose
// inputs are ready there, a chunk each; then the chunk that goes on from `at`. 0: none was due.
static int chunk_hoist(const Pos *at, const VkExec *w, uint64_t ops) {
    const VkExecHoist *ho;
    int n = 0;
    while (P.nch + P.qleft + 1 < MAX_CHUNKS && (ho = vk_exec_hoist_due(ops + 1))) {
        P.plan_ops = ops, chunk_add(at, w), n++;
        Chunk *c = &P.ch[P.nch - 1];   // (handed out with the next chunk_add)
        c->ho = ho, *c->ex = ho->st;
    }
    if (n) chunk_add(at, w);
    return n;
}

// Draws of chunk k: the first ones grow from MKW_REPLAY_PAR_FIRST (64, doubling) up to C, so the GPU starts about as
// early as with the serial replay's 64-draw parts. With C draws from the first chunk the GPU waited for the whole
// first chunk, ~3-4 ms with every thread recording (pab2/pab2i: fence wait +3.5 ms, GPU busy +0.8).
// The rest of the submission from chunk 0's start, recorded serially on the replay thread: after a serial head, when
// the rest did not go in chunks (nothing was handed out, and the replay state is the one at chunk 0's start).
static void serial_rest(void) {
    Pos p = P.ch[0].pos;
    while (vk_exec_settle(&p, P.handles, P.n)) {
        const op_hdr *h = p.h;
        p.h = nvn_op_next(h);
        if (vk_exec_op(P.ex, h)) vk_exec_drew(P.ex);
    }
}

// Ops that end the serial head: what prescan rules out (the rest then stays serial) and conditions, which the walk
// decides from the submission's earlier reports.
static int head_stop(const op_hdr *h, const void *a) {
    if (h->op == OP_RENDER_COND) return 1;
    if (h->op == OP_REPORT_COUNTER) return ((const p_report_counter *)a)->type == NVN_COUNTER_TYPE_SAMPLES_PASSED;
    if (h->op == OP_RESET_COUNTER) return ((const p_reset_counter *)a)->type == NVN_COUNTER_TYPE_SAMPLES_PASSED;
    return 0;
}

// The cost window and the walk must use the same limits, even across an A/B boundary during the prescan.
static void chunk_limits(void) {
    P.chunk_limit = P.chunk_draws_b && rt_ab() ? P.chunk_draws_b : P.chunk_draws;
    P.inpass_mult = RT_KNOB_ON(P.inpass_one) ? 1 : 2;
}

// The draws that go in chunks are known: the default limit grows so that they fit (CHUNKS_BY_DRAWS).
static void chunk_fit(int draws) {
    if (!P.chunk_auto || P.chunk_limit != P.chunk_draws) return;   // MKW_REPLAY_PAR_DRAWS (_B) as given
    int need = draws / CHUNKS_BY_DRAWS;
    if (need > 384) need = 384;
    if (P.chunk_limit < need) P.chunk_limit = need;
}

static void cost_begin(int draws, int from);   // MKW_REPLAY_PAR_COST (below)

// The serial head ends at op `at` (the replay state there is w's): chunk 0 starts there, and the prescan and slot
// check cover the rest. 0: the rest stays serial (vk_exec_par records it, serial_rest).
static int head_end(const Pos *at, const VkExec *w, int draws) {
    Chunk *c = &P.ch[0];
    c->pos = *at, c->op0 = P.plan_ops, c->upd0 = P.nupd, c->cond0 = P.ncond;
    c->dimg0 = P.dimg_over || P.depth_off ? -1 : P.ndimg;
    *c->ex = *w;
    P.head_now = 0, P.head_at = draws;
    vk_exec_shadow_walk(&P.shc, NULL, VK_SHADOW_BEGIN);   // the head's draws were counted as recorded
    P.n_head++, P.head_ndraws += (uint64_t)draws, P.head_ns += kern_now_ns() - P.t_walk;
    simtrace("he", P.fence, (uint64_t)draws, 0);   // MKW_SIMTRACE: the serial head ends (prescan and slot check next)
    int nupd, ncond, nq;
    if (!P.scan_now) {
        tid_reset();
        if (P.precheck)
            for (int s = 0; s < NVN_BIND_STAGES; s++) tid_note(w->tex[s], 128);
    }
    uint64_t ps0 = kern_now_ns();
    int all;
    if (P.scan_now) {   // the whole submission's, made while the head was recorded
        early_scan_join();
        all = EW.all, nupd = EW.nupd, ncond = EW.ncond, nq = EW.nqueue - P.qseen;
        if (P.precheck)
            for (int s = 0; s < NVN_BIND_STAGES; s++) tid_note(w->tex[s], 128);
    } else all = prescan(at, P.handles, P.n, &nupd, &ncond, &nq), P.pre_draws += draws;
    P.prescan_ns += kern_now_ns() - ps0;
    if (!all) return 0;
    chunk_fit(P.pre_draws - draws);
    cost_begin(P.pre_draws, draws);   // MKW_REPLAY_PAR_COST: the chunks start here
    c->pred0 = P.cost_run;
    if (P.precheck) precheck();
    simtrace("pk", P.fence, 0, 0);   // MKW_SIMTRACE: prescan and slot check done
    nupd += P.nupd, ncond += P.ncond;
    if (nupd > P.cupd && !(P.upd = realloc(P.upd, sizeof *P.upd * (size_t)(P.cupd = nupd + 1024))))
        rt_fatal("vk: out of memory (replay chunks)");
    if (ncond > P.ccond && !(P.cond = realloc(P.cond, sizeof *P.cond * (size_t)(P.ccond = ncond + 64))))
        rt_fatal("vk: out of memory (replay chunks)");
    P.qleft = nq;
    P.t_walk = kern_now_ns();
    return 1;
}

static int chunk_size(int k, int C) {
    if (P.first_draws <= 0) return C;
    int64_t s = (int64_t)P.first_draws << (k < 16 ? k : 16);
    return s < C ? (int)s : C;
}

// MKW_REPLAY_PAR_COST (on with 8 to 12 logical CPUs, cost_default; "ab"): chunks cut by what their draws cost as well as
// by their count. A
// race submission's draws do not cost alike: in a 1-player Grand Prix after 54431c7e, chunk 6 recorded 370 draws in
// 1.68 ms and chunk 3 324 in 0.79 (0.29 against 0.15 us an op), and chunk 6 was ready last in 66 of 181 windows,
// 0.41 ms after the one before it (median, p90 0.85; 5900X, 5 threads, ch-base-2, 08/12/2026). The submission is about
// the same from one frame to the next, so each chunk's recording time, spread over its draws (cost_learn), says what
// that stretch costs; the next walk adds up that cost draw by draw and also cuts, where the draw count allows a cut,
// once a chunk would cost more than an even share of the whole over the threads and one (cost_begin). It adds cuts
// only where a chunk is long, so the cheap chunks stay as they are. In-race A/B, a plain and an inverted run paired by
// world clock (ch-cost-60a/60b, 139 pairs, 1 player, 1440p, MKW_FPS=60, 3080 Ti): replay -0.74 ms a frame (median
// -0.80, better in 83 % of the pairs), the wait for chunks after the walk -0.69, GPU +0.03 (median -0.01), 1.3 more
// chunks a submission, the frame unchanged (held at 60). With 4 players no chunk comes near the cap (~1 ms against ~5)
// and cost_begin leaves the walk as it was (sp4-cost-a). Off elsewhere: each chunk more ends its pass behind a full
// barrier, which a slow GPU pays (+0.28 ms of GPU for 1.9 more chunks, the 3080 Ti held at 390 MHz, 02/12/2026).
// The profile of a submission of `draws` draws: the one within a quarter of its draws (the closest), else with learn
// the least recently used one, emptied; -1 when none matches and learn is 0.
static int cost_find(int draws, int learn) {
    int best = -1, lru = 0;
    for (int i = 0; i < COST_SLOTS; i++) {
        int d = P.cost_prof[i].draws, e = abs(d - draws);
        if (d && e * 4 <= draws && (best < 0 || e < abs(P.cost_prof[best].draws - draws))) best = i;
        if (P.cost_prof[i].used < P.cost_prof[lru].used) lru = i;
    }
    if (best >= 0 || !learn) return best;
    memset(&P.cost_prof[lru], 0, sizeof P.cost_prof[lru]);
    return lru;
}

// The predicted ns of draw d (the profile's bucket; its mean where the bucket has never been recorded in a chunk).
static double cost_at(int d) {
    const float *ns = P.cost_prof[P.cost_slot].ns;
    int b = d / COST_CB;
    return b < COST_NB && ns[b] > 0 ? ns[b] : P.cost_mean;
}

// The predicted ns of bucket b's draws within [from, draws) (cost_at's, a bucket at a time).
static double cost_bucket(int b, int from, int draws) {
    const float *ns = P.cost_prof[P.cost_slot].ns;
    int lo = b * COST_CB > from ? b * COST_CB : from, hi = (b + 1) * COST_CB < draws ? (b + 1) * COST_CB : draws;
    return (hi - lo) * (b < COST_NB && ns[b] > 0 ? (double)ns[b] : (double)P.cost_mean);
}

// Before the walk cuts past the head: whether it cuts by cost for a submission of `draws` draws whose chunks start at
// draw `from`, and the cap of a chunk: the predicted cost of them all over the threads and one. Not when no chunk of
// the draw rule (C draws, twice without INPASS_ONE, and a bucket more for one starting inside a bucket) is predicted to
// reach the cap: then no cut by cost can come, and the walk adds nothing up (4 players: ~37 chunks of about a
// millisecond against a cap of ~5 ms, no cut by cost in sp4-cost-a).
static void cost_begin(int draws, int from) {
    P.cost_now = 0, P.cost_run = 0;
    if (!RT_KNOB_ON(P.cost) || (P.cost_slot = cost_find(draws, 0)) < 0) return;
    const float *ns = P.cost_prof[P.cost_slot].ns;
    double sum = 0, total = 0, win = 0, top = 0;
    int nb = 0, b0 = from / COST_CB;
    int wb = (P.inpass_mult * P.chunk_limit + COST_CB - 1) / COST_CB + 1;
    for (int b = 0; b < COST_NB; b++)
        if (ns[b] > 0) sum += ns[b], nb++;
    if (!nb) return;
    P.cost_mean = (float)(sum / nb);
    for (int b = b0; b * COST_CB < draws; b++) {
        double c = cost_bucket(b, from, draws);
        total += c, win += c;
        if (b - b0 >= wb) win -= cost_bucket(b - wb, from, draws);
        if (win > top) top = win;
    }
    // Target cap when MKW_REPLAY_PAR_COST is enabled: for large submissions (>= 2200 draws), heavy tail chunks
    // (~2.5-3.3 ms) started late in the walk delay job completion past every other worker. Using 2.6x (threads + 1)
    // with a 1.2 ms floor splits those multi-millisecond tail chunks in parallel (paired A/B p7-ab-costcap, Ryzen 5
    // 5600 6C/12T 2P 1080p: replay -1.29 ms, frame -0.77 ms mean / -0.99 ms median, speed +0.030x, gpu +0.07 ms).
    double cap = total / (P.threads + 1);
    if (draws >= 2200) {
        cap = total / ((P.threads + 1) * 2.6);
        if (cap < 1.2e6) cap = 1.2e6;
    }
    P.cost_cap = cap;
    if (top < P.cost_cap) {
        P.n_costidle++;
        return;
    }
    P.cost_now = P.cost_cap > 0;
    P.n_costsub += (uint64_t)P.cost_now;
}

// The walk past chunk k's start costs more than the cap: a cut is due (with or without its draw count).
static int cost_due(void) { return P.cost_now && P.cost_run - P.ch[P.nch - 1].pred0 >= P.cost_cap; }

// Once the submission's chunks are recorded: each one's time spread evenly over its draws, into the profile of its size
// (a quarter of the new value: the race changes slowly, one chunk's time jitters). Chunk 0 starts where the head ended.
static void cost_learn(void) {
    int s = cost_find(P.plan_draws, 1);
    float *ns = P.cost_prof[s].ns;
    for (int k = 0; k < P.nch; k++) {
        int d0 = k ? P.ch[k].d0 : P.head_at > 0 ? P.head_at : 0;
        int d1 = k + 1 < P.nch ? P.ch[k + 1].d0 : P.plan_draws;
        if (d1 <= d0 || !P.ch[k].ns) continue;
        if (P.cost_now) {   // how well the walk predicted it
            double pred = (k + 1 < P.nch ? P.ch[k + 1].pred0 : P.cost_run) - P.ch[k].pred0;
            P.cost_err_ns += fabs(pred - (double)P.ch[k].ns), P.cost_meas_ns += (double)P.ch[k].ns;
        }
        float per = (float)P.ch[k].ns / (float)(d1 - d0);
        for (int b = d0 / COST_CB; b <= (d1 - 1) / COST_CB && b < COST_NB; b++)
            ns[b] = ns[b] > 0 ? ns[b] + (per - ns[b]) * 0.25f : per;
    }
    P.cost_prof[s].draws = P.plan_draws, P.cost_prof[s].used = P.subs;
}

static inline void plan_bind_handles(uint64_t *dst, int cap, const p_bind_handles *b) {
    if (__builtin_expect(b->n == 1 && (uint32_t)b->first < (uint32_t)cap, 1)) {
        dst[b->first] = b->h[0];
        return;
    }
    if (!dst || b->first < 0 || b->n <= 0 || b->n > 32 || b->first + b->n > cap) return;
    memcpy(dst + b->first, b->h, sizeof(uint64_t) * (size_t)b->n);
}

// The light walk: follows the replay state from ex0 through the submission into P.end without recording, cutting
// chunks of about chunk_size draws and dispatches (at most MAX_CHUNKS). 0 when an op that must stay in order shows up.
// A chunk is cut where the render target changes once it has its draws, as the serial replay splits only between
// passes (maybe_split): a cut inside a pass ends it and loads its targets again, with a full barrier between (pab3:
// GPU busy +2.7 ms a frame with 10 chunks); at twice its draws without a change, it is cut anyway. Not where only the
// layer of the depth image changes: the layered depth clears (vk_exec.c dc_layered, GPU -2.8 ms a frame, rt-z5) clear
// every layer of the shadow map at once only within the chunk that bound it first.
// With a serial head (P.head_now), the replay thread records each op as the walk follows it, and the head ends where a
// chunk could be cut once it has P.head_draws draws. 2: the head took the whole submission (recorded serially).
static void plan_drop(uint64_t addr, uint64_t size, uint64_t pos) {
    if (!P.plan_drop_now || !addr || !size) return;
    if (P.avail) {
        vk_usnap_drop_pos(addr, size, pos);
        return;
    }
    if (P.npdrop == P.cpdrop) {
        P.cpdrop = P.cpdrop ? P.cpdrop * 2 : 128;
        if (!(P.pdrop = realloc(P.pdrop, sizeof *P.pdrop * (size_t)P.cpdrop)))
            rt_fatal("vk: out of memory (plan drop)");
    }
    P.pdrop[P.npdrop].addr = addr, P.pdrop[P.npdrop].size = size, P.pdrop[P.npdrop].pos = pos;
    P.npdrop++;
}

static void plan_drop_stage(const VkExec *w, int st, uint64_t bits, uint64_t pos) {
    uint32_t s = (uint32_t)(bits & 0xffffu);
    while (s) {
        int i = __builtin_ctz(s);
        s &= s - 1;
        const p_bind_buf *b = &w->ssbo[st][i];
        if (b->addr && b->size) {
            uint64_t lead = nvn_subw_align ? b->addr & (nvn_subw_align - 1) : 0;
            plan_drop(b->addr - lead, b->size + lead, pos);
        }
    }
    uint32_t u = (uint32_t)((bits >> 16) & 0xffffu);
    while (u) {
        int i = __builtin_ctz(u);
        u &= u - 1;
        const p_bind_buf *b = &w->ubo[st][i];
        if (b->addr && b->size) {
            uint64_t lead = nvn_subw_align ? b->addr & (nvn_subw_align - 1) : 0;
            plan_drop(b->addr - lead, b->size + lead, pos);
        }
    }
}

static int plan(const VkExec *ex0, const uint64_t *handles, int n, int C) {
    VkExec *w = &P.end;
    *w = *ex0;
    P.nch = P.nupd = P.ncond = P.cplan.n = P.npdrop = 0;
    P.plan_drop_now = RT_KNOB_ON(P.plan_drop) && !P.head_now;
    uint64_t pd_ser = 0, pd_bits[NVN_BIND_STAGES] = {0};
    int pd_any = 0;
    P.plan_ops = 0, P.tail = 0;
    vk_exec_xfer_plan(NULL);
    if (!P.ew_now) vk_exec_early_begin(ex0->fence);   // MKW_EARLY_PART: what the submission writes, by position
    P.ndimg = P.dimg_over = 0, P.wdimg = P.dc_img = VK_NULL_HANDLE, P.wdlayers = P.dc_left = 0;
    P.wq.n = 0, P.wq.cur = 0;   // as the serial replay's, per submission (vk_exec_record)
    if (!P.pipe_now) tid_reset();   // (with it, prescan noted and checked them all)
    if (P.precheck && !P.pipe_now)
        for (int s = 0; s < NVN_BIND_STAGES; s++) tid_note(ex0->tex[s], 128);
    Pos p = {0, 0, nvn_op_first(handles[0]), {0}};
    chunk_add(&p, w);
    vk_exec_shadow_walk(&P.shc, NULL, VK_SHADOW_BEGIN);
    int draws = 0, in_chunk = 0;
    int head = P.head_now, ew = P.ew_now, pipe = P.pipe_now;
    int cut = P.cut, cut_op = P.cut_op, oplog1 = P.oplog[1];
    int trusted = pipe && !head, eyes = vk_st_planned();
    uint64_t ops = 0;
    int upscales = vk_tmp_upscales(), stay = 0;   // stay: the upscaler began in the serial head, which goes on to the end
    while (trusted ? settle_trusted(&p, handles, n) : settle_fast(&p, handles, n)) {
        const op_hdr *h = p.h;
        uint32_t op = h->op;
        const void *a = nvn_op_payload(h);
        Pos at = p;   // the op itself: a cut before it starts the next chunk there
        p.h = nvn_op_next(h);
        if (__builtin_expect(!ew, 0)) vk_exec_early_op(h, ops + 1);   // its replay position (vk_exec_op_pos)
        if (__builtin_expect(head && !stay && head_stop(h, a), 0)) {
            P.plan_ops = ops;
            if (!head_end(&at, w, draws)) return 0;
            in_chunk = 0, head = 0, trusted = pipe;
        }
        if (__builtin_expect(!head && cut_op && ops == (uint64_t)cut_op && P.nch + P.qleft < MAX_CHUNKS, 0)) {
            P.plan_ops = ops;
            in_chunk = 0, chunk_add(&at, w);
        }
        if (__builtin_expect(oplog1 && draws >= P.oplog[0] && draws <= oplog1, 0))
            rt_log("vk: par oplog: submission %llu after draw %d: op %llu %s", (unsigned long long)P.subs, draws,
                   (unsigned long long)ops, nvn_op_name(op));
        switch (op) {
        // ---- Hot bind ops (inlined here to avoid ~90,000 cross-TU calls and memcmp in bind_handles per frame)
        case OP_BIND_UBO: {
            const p_bind_buf *b = a;
            if ((uint32_t)b->stage < NVN_BIND_STAGES && (uint32_t)b->index < 18) w->ubo[b->stage][b->index] = *b;
            break;
        }
        case OP_BIND_SSBO: {
            const p_bind_buf *b = a;
            if ((uint32_t)b->stage < NVN_BIND_STAGES && (uint32_t)b->index < 16) w->ssbo[b->stage][b->index] = *b;
            break;
        }
        case OP_BIND_TEX: {
            const p_bind_handles *b = a;
            if (P.precheck && !P.pipe_now) tid_note(b->h, b->n < 0 ? 0 : b->n > 32 ? 32 : b->n);
            if ((uint32_t)b->stage < NVN_BIND_STAGES) plan_bind_handles(w->tex[b->stage], 128, b);
            w->tex_serial++;
            break;
        }
        case OP_BIND_SAMP: {
            const p_bind_handles *b = a;
            if ((uint32_t)b->stage < NVN_BIND_STAGES) plan_bind_handles(w->samp[b->stage], 128, b);
            break;
        }
        case OP_BIND_IMG: {
            const p_bind_handles *b = a;
            if ((uint32_t)b->stage < NVN_BIND_STAGES) plan_bind_handles(w->img[b->stage], 32, b);
            w->tex_serial++;
            break;
        }
        case OP_BIND_VBUF: {
            const p_bind_vbuf *b = a;
            if (b->first >= 0 && b->n >= 0 && b->first + b->n <= 16)
                memcpy(&w->vbuf[b->first], b->r, sizeof(NVNbufferRange) * (size_t)b->n);
            break;
        }
        case OP_BIND_PROGRAM: {
            const p_bind_program *b = a;
            w->prog = b->prog, w->prog_stages = b->stages;
            break;
        }
        case OP_BIND_STATE: {
            const p_bind_state *b = a;
            blend_st bs;
            switch (b->kind) {
            case 0:
                memcpy(&bs, b->bytes, sizeof bs);
                if (bs.target < 8) w->pipe.blend[bs.target] = bs;
                break;
            case 1: memcpy(&w->pipe.color, b->bytes, sizeof w->pipe.color); break;
            case 2: memcpy(&w->pipe.chmask, b->bytes, sizeof w->pipe.chmask); break;
            case 3: memcpy(&w->pipe.ms, b->bytes, sizeof w->pipe.ms); break;
            case 4: memcpy(&w->pipe.poly, b->bytes, sizeof w->pipe.poly); break;
            case 5: memcpy(&w->pipe.ds, b->bytes, sizeof w->pipe.ds); break;
            case 6: memcpy(&w->point_size, b->bytes, sizeof w->point_size); break;
            }
            break;
        }
        case OP_BIND_VATTR: {
            const p_bind_vattr *b = a;
            if (b->first >= 0 && b->n >= 0 && b->first + b->n <= 16) {
                memset(w->pipe.vattr, 0, sizeof w->pipe.vattr);
                memcpy(&w->pipe.vattr[b->first], b->st, sizeof(uint32_t) * (size_t)b->n);
            }
            break;
        }
        case OP_BIND_VSTREAM: {
            const p_bind_vstream *b = a;
            if (b->first >= 0 && b->n >= 0 && b->first + b->n <= 16) {
                memset(w->pipe.vstream, 0, sizeof w->pipe.vstream);
                memcpy(&w->pipe.vstream[b->first], b->st, sizeof(vs_st) * (size_t)b->n);
            }
            break;
        }
        case OP_PUSH_CONST: {
            const p_push_const *b = a;
            if ((uint32_t)b->stage < NVN_BIND_STAGES && b->offset >= 0 && b->size >= 0 &&
                (uint32_t)b->offset + (uint32_t)b->size <= NVN_C24_BYTES)
                memcpy(w->c24[b->stage == NVN_STAGE_CS] + b->offset, b->data, (size_t)b->size);
            break;
        }
        // ---- Hot fixed-function state ops
        case OP_VIEWPORTS: {
            const p_viewports *v = a;
            for (int i = 0; i < v->n && v->first + i < 16; i++)
                if (v->first + i >= 0) memcpy(w->vp[v->first + i], v->v[i], sizeof w->vp[0]);
            w->has_vp = 1, w->dirty |= VK_EXEC_DIRTY_VIEWPORT;
            break;
        }
        case OP_SCISSOR:
            w->scissor = *(const p_scissor *)a, w->has_scissor = 1, w->dirty |= VK_EXEC_DIRTY_SCISSOR;
            break;
        case OP_DEPTH_RANGE: {
            const p_depth_range *r = a;
            w->depth_range[0] = r->n, w->depth_range[1] = r->f, w->dirty |= VK_EXEC_DIRTY_VIEWPORT;
            break;
        }
        case OP_STENCIL: {
            const p_stencil *s = a;
            for (int f = 0; f < 2; f++) {
                if (!(s->face & (1 << f))) continue;
                if (s->which == 0) w->st_vmask[f] = (uint32_t)s->value_mask;
                else if (s->which == 1) w->st_wmask[f] = (uint32_t)s->mask;
                else w->st_ref[f] = (uint32_t)s->ref;
            }
            w->dirty |= VK_EXEC_DIRTY_STENCIL;
            break;
        }
        case OP_POLY_OFFSET:
            w->poly_offset = *(const p_poly_offset *)a, w->dirty |= VK_EXEC_DIRTY_DEPTH_BIAS;
            break;
        case OP_BLEND_COLOR:
            memcpy(w->blend_color, ((const p_blend_color *)a)->rgba, sizeof w->blend_color);
            w->dirty |= VK_EXEC_DIRTY_BLEND_CONST;
            break;
        case OP_ALPHA_REF: w->alpha_ref = ((const p_alpha_ref *)a)->ref; break;
        case OP_DEPTH_CLAMP: w->pipe.depth_clamp = ((const p_flag *)a)->value != 0; break;
        case OP_RASTER_DISCARD: w->pipe.raster_discard = ((const p_flag *)a)->value != 0; break;
        case OP_PRIM_RESTART: w->prim_restart = *(const p_prim_restart *)a; break;
        case OP_COPY_STRIDE: w->copy_stride = ((const p_copy_stride *)a)->stride; break;
        case OP_SET_TEX_POOL: w->tex_pool = ((const p_set_pool *)a)->pool, w->tex_serial++; break;
        case OP_SET_SAMP_POOL: w->samp_pool = ((const p_set_pool *)a)->pool; break;
        case OP_RENDER_ENABLE: w->render_disabled = !((const p_flag *)a)->value; break;
        // ---- Ops with no VkExec state effect during the walk
        case OP_COPY_B2B: {
            const p_copy_b2b *cb = a;
            plan_drop(cb->dst, cb->size, ops + 1);
            if (eyes) vk_st_note(w, op, a);
            break;
        }
        case OP_CLEAR_BUF: {
            const p_clear_buf *cb = a;
            plan_drop(cb->addr, cb->size, ops + 1);
            if (eyes) vk_st_note(w, op, a);
            break;
        }
        case OP_BARRIER: case OP_WAIT_EVENT: case OP_SIGNAL_EVENT: case OP_COPY_T2B: case OP_STEREO: break;
        case OP_CLEAR_COLOR: case OP_COPY_B2T: case OP_COPY_T2T: case OP_CLEAR_TEX: {
            const tex_t *t = op == OP_COPY_B2T   ? ((const p_copy_b2t *)a)->tex
                             : op == OP_COPY_T2T ? ((const p_copy_t2t *)a)->dst
                             : op == OP_CLEAR_TEX ? ((const p_clear_tex *)a)->tex : NULL;
            if (t) vk_exec_xfer_plan(t);
            if (eyes) vk_st_note(w, op, a);
            break;
        }
        // ---- Draws and dispatches
        case OP_DRAW: case OP_DRAW_IDX: case OP_DRAW_IDX_IND: case OP_DISPATCH: case OP_DISPATCH_IND: case OP_DRAW_MESH: {
            if (upscales && !stay && w->prog && op != OP_DISPATCH && op != OP_DISPATCH_IND && vk_tmp_blend_prog(w->prog)) {
                if (head) stay = 1;
                else {
                    P.plan_ops = ops, P.plan_draws = draws, P.tail = 1, P.tail_pos = at;
                    for (uint64_t k = ops + 2; !ew && settle_fast(&p, handles, n); k++)   // MKW_EARLY_PART: the rest's writes
                        h = p.h, p.h = nvn_op_next(h), vk_exec_early_op(h, k);
                    return 1;
                }
            }
            draws++, P.wdraws = draws;
            if (eyes) vk_st_note(w, op, a);
            if (P.plan_drop_now && w->prog && (op == OP_DISPATCH || op == OP_DISPATCH_IND || !w->render_disabled)) {
                if (w->prog->serial != pd_ser) {
                    pd_ser = w->prog->serial, pd_any = 0;
                    for (int st = 0; st < NVN_BIND_STAGES; st++) {
                        uint64_t bits = 0;
                        pd_bits[st] = (w->prog_stages & (1 << st)) && nvn_progw_get(pd_ser, st, &bits) ? (bits & 0xffffffffull) : 0;
                        if (pd_bits[st]) pd_any = 1;
                    }
                }
                if (pd_any) {
                    if (op == OP_DISPATCH || op == OP_DISPATCH_IND) {
                        if (pd_bits[NVN_STAGE_CS]) plan_drop_stage(w, NVN_STAGE_CS, pd_bits[NVN_STAGE_CS], ops + 1);
                    } else {
                        for (int st = 0; st < NVN_STAGE_CS; st++)
                            if (pd_bits[st]) plan_drop_stage(w, st, pd_bits[st], ops + 1);
                    }
                }
            }
            // The shadow census the chunk threads leave to the walk. Only call across TUs when entering/in a shadow run.
            if (!head && !w->render_disabled && op != OP_DISPATCH && op != OP_DISPATCH_IND &&
                ((w->rt.depth && (!w->rt.n || !w->rt.color[0])) || P.shc.was))
                vk_exec_shadow_walk(&P.shc, w, VK_SHADOW_DRAW);
            if (pipe && !(draws & 31) && P.sent < P.avail) send_ready(0);   // the chunks done meanwhile
            if (P.cost_now) P.cost_run += cost_at(draws - 1);   // MKW_REPLAY_PAR_COST (past the head only)
            int due = 0, by_cost = 0;
            if (!head && !cut_op && !cut) {
                due = (in_chunk += w->eye != 2 || vk_st_repeats(w)) >= P.inpass_mult * chunk_size(P.nch - 1, C);
                if (!due) due = by_cost = cost_due();
            }
            if (due && P.dc_img && P.inpass) P.n_dchold++;
            if (head ? 0 : cut_op ? 0 : cut ? draws == cut
                         : due && P.inpass && P.nch + P.qleft < MAX_CHUNKS && !P.dc_img) {
                P.plan_ops = ops + 1, in_chunk = 0, chunk_add(&p, w), P.n_inpass += !cut;
                P.n_costcut += (uint64_t)by_cost;
            }
            break;
        }
        case OP_SET_RT:
            if (eyes) vk_st_note(w, op, a);
            if (memcmp(&w->rt, a, sizeof w->rt)) {
                uint64_t rt0 = (rt_trace & RT_TRACE_PERF) ? kern_now_ns() : 0;
                const p_set_rt *r = a;
                const VkTexImage *di = r->depth ? vk_texture_get(r->depth) : NULL;
                if (rt0) P.set_rt_ns += kern_now_ns() - rt0;
                VkImage dimg = di ? di->image : VK_NULL_HANDLE;
                int fits = P.nch + P.qleft < MAX_CHUNKS && (P.depth_off || ((!dimg || dimg != P.wdimg) && !P.dc_img));
                if (head) {
                    if (fits && !stay && draws >= P.head_draws) {
                        P.plan_ops = ops;
                        if (!head_end(&at, w, draws)) return 0;
                        C = P.chunk_limit;   // chunk_fit
                        in_chunk = 0, head = 0, trusted = pipe;
                    }
                } else if (!cut && !cut_op && fits) {
                    int full = in_chunk >= chunk_size(P.nch - 1, C);
                    if (ew && chunk_hoist(&at, w, ops)) in_chunk = 0;
                    else if (full || cost_due()) P.plan_ops = ops, in_chunk = 0, P.n_costcut += !full, chunk_add(&at, w);
                }
                P.wdimg = dimg, P.wdlayers = di ? di->layers : 0;
                if (dimg) dimg_note(dimg);
                w->rt = *(const p_set_rt *)a, w->rt_resolved = 0;
                // The targets' images, made now as the pass would make them (vk_texture_get): a chunk recorded before
                // the one rendering a target samples it, and a target the game registers anew each frame had no image
                // yet: the title's shadow map bound as a 32x32 stand-in, Mario lit wrong (dp01/dp10, MKW_DUMP).
                uint64_t rt1 = (rt_trace & RT_TRACE_PERF) ? kern_now_ns() : 0;
                for (int i = 0; i < w->rt.n && i < 8; i++)
                    if (w->rt.color[i]) vk_texture_get(w->rt.color[i]);
                if (rt1) P.set_rt_ns += kern_now_ns() - rt1;
            }
            if (eyes) vk_st_begins(w, &P.wq, a), vk_st_hud_walk(w, a);   // 3D: an eye's part from here on, or its HUD
            break;
        case OP_CLEAR_DS:
            if (eyes) vk_st_note(w, op, a);
            // The game clears its shadow map layer by layer, a pass between (e1: 2 of 3 layers still cleared one at a
            // time with cuts only kept off where the depth image stays): no cut until each layer had its clear.
            if (P.wdimg && P.wdlayers >= 2 && !P.depth_off) {
                if (P.dc_img != P.wdimg) P.dc_img = P.wdimg, P.dc_left = P.wdlayers;
                if (!--P.dc_left) P.dc_img = VK_NULL_HANDLE;
            }
            break;
        case OP_REPORT_COUNTER:
            if (((const p_report_counter *)a)->type == NVN_COUNTER_TYPE_SAMPLES_PASSED) return bail(WHY_REPORT);
            vk_exec_cond_plan(&P.cplan, op, a);
            break;
        case OP_QUEUE:
            // The game's queues take turns in split screen (nvn_qorder.c: each view's culling on the compute queue);
            // their states swap there (vk_exec.c queue_switch). The walk swaps its own and the next chunk starts after
            // the op, which the chunk ending at it skips: that chunk's end is the switch's pass end and full barrier.
            // Serial before (16/11/2026, #449: no 2-player submission went in chunks).
            P.qseen++;
            if (P.qleft) P.qleft--;
            if (vk_exec_queue_swap(&P.wq, w, ((const p_queue *)a)->id) && !head) {
                Chunk *c = &P.ch[P.nch - 1];
                if (c->op0 == ops) {   // nothing in the chunk yet (the submission's first op): it starts after
                    c->pos = p, c->op0 = ops + 1, *c->ex = *w;
                    break;
                }
                if (P.nch >= MAX_CHUNKS) return bail(WHY_QUEUE);
                P.plan_ops = ops + 1, in_chunk = 0, chunk_add(&p, w), P.n_qcut++;
            }
            break;
        case OP_RESET_COUNTER:
            if (((const p_reset_counter *)a)->type == NVN_COUNTER_TYPE_SAMPLES_PASSED) return bail(WHY_RESET);
            break;
        case OP_RENDER_COND: {
            if (P.ncond == P.ccond) {
                P.ccond = P.ccond ? P.ccond * 2 : 64;
                if (!(P.cond = realloc(P.cond, sizeof *P.cond * (size_t)P.ccond))) rt_fatal("vk: out of memory (replay chunks)");
            }
            int on = vk_exec_cond_plan(&P.cplan, op, a);
            P.cond[P.ncond++] = (VkCondPlanned){a, on};
            w->render_cond = *(const p_render_cond *)a, w->has_render_cond = 1, w->render_disabled = !on;
            P.n_cond++;
            break;
        }
        case OP_UPDATE_UB:
            plan_drop(((const p_update_ub *)a)->dst, ((const p_update_ub *)a)->size, ops + 1);
            if (P.nupd == P.cupd) {
                P.cupd = P.cupd ? P.cupd * 2 : 1024;
                if (!(P.upd = realloc(P.upd, sizeof *P.upd * (size_t)P.cupd))) rt_fatal("vk: out of memory (replay chunks)");
            }
            P.upd[P.nupd++] = a;
            break;
        default:
            if (!vk_exec_state_op(w, op, a) && !vk_exec_bind_state(w, op, a)) vk_exec_xfer_state(w, op, a);
        }
        if (__builtin_expect(head, 0) && vk_exec_op(P.ex, h)) vk_exec_drew(P.ex);
        ops++;
    }
    P.plan_ops = ops;
    P.plan_draws = draws;
    return head ? 2 : 1;
}

// Command buffers made for chunks over every thread, never freed (vk_mem_log.c).
int vk_exec_par_cb_count(void) {
    int n = 0;
    for (int t = 0; t <= MAX_THREADS; t++) n += __atomic_load_n(&P.tcb[t].nslot, __ATOMIC_RELAXED);
    return n;
}

// A begun command buffer of thread t's pool for the submission of value fence.
static VkCommandBuffer chunk_cb(int t, uint64_t fence) {
    VkCtx *c = vk_ctx();
    ThreadCbs *tc = &P.tcb[t];
    if (!tc->pool) {
        VkCommandPoolCreateInfo pi = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                      .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT,
                                      .queueFamilyIndex = c->gfx_family};
        if (vkCreateCommandPool(c->device, &pi, NULL, &tc->pool) != VK_SUCCESS) rt_fatal("vk: replay chunk command pool");
    }
    uint64_t gpu = 0;
    vkGetSemaphoreCounterValue(c->device, c->timeline, &gpu);
    CbSlot *s = NULL;
    for (int i = 0; i < tc->nslot && !s; i++)
        if (tc->slot[i].fence <= gpu) s = &tc->slot[i];
    if (!s) {
        if (tc->nslot == tc->cslot) {
            tc->cslot = tc->cslot ? tc->cslot * 2 : 16;
            if (!(tc->slot = realloc(tc->slot, sizeof *tc->slot * (size_t)tc->cslot))) rt_fatal("vk: out of memory (replay chunks)");
        }
        s = &tc->slot[tc->nslot++];
        VkCommandBufferAllocateInfo ai = {.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, .commandPool = tc->pool,
                                          .level = VK_COMMAND_BUFFER_LEVEL_PRIMARY, .commandBufferCount = 1};
        if (vkAllocateCommandBuffers(c->device, &ai, &s->cb) != VK_SUCCESS) rt_fatal("vk: replay chunk command buffer");
    }
    s->fence = fence;
    vk_cb_begin(s->cb, "a replay chunk", 1);
    if (vk_guard_on()) vk_guard_cb_begin(s->cb);
    return s->cb;
}

// MKW_SEG: segments are cut by content, as recseq.py --keyed --cdc: before an anchor draw (its payload's hash is 0
// modulo SEG_ANCHOR) once SEG_MIN_CUT draws are in, or at SEG_DRAWS. Cut by count from a chunk's first draw they moved
// with every chunk boundary and their ops were never seen again (race2pl, 28/11/2026: 7 % hits, 8459 of 13924 misses
// with ops never seen; by content sim2-keyed found 91.1 %).
#define SEG_ANCHOR 8
#define SEG_MIN_CUT 2
static int seg_anchor(const op_hdr *h) {
    return (XXH3_64bits(nvn_op_payload(h), h->size - sizeof *h) & (SEG_ANCHOR - 1)) == 0;
}

// The segment that begins at the draw at p (vk_seg.h): its draws and the state and bind ops between them, within the
// chunk's left ops, ending at its last draw. Its op count (0: fewer than SEG_MIN_DRAWS draws), its draws in *ndraws and
// the position after it in *end.
static int seg_gather(Pos p, uint64_t left, const op_hdr **ops, int *ndraws, Pos *end) {
    int n = 0, draws = 0, nlast = 0;
    while (left-- && n < SEG_OPS && vk_exec_settle(&p, P.handles, P.n)) {
        const op_hdr *h = p.h;
        if (!vk_exec_seg_op(h->op)) break;
        if ((h->op == OP_DRAW || h->op == OP_DRAW_IDX) && draws >= SEG_MIN_CUT && seg_anchor(h)) break;
        ops[n++] = h;
        p.h = nvn_op_next(h);
        if (h->op == OP_DRAW || h->op == OP_DRAW_IDX) {
            nlast = n, *end = p;
            if (++draws == SEG_DRAWS) break;
        }
    }
    *ndraws = draws;
    return draws >= SEG_MIN_DRAWS ? nlast : 0;
}

static void chunk_record(int k, int t, int again) {
    Chunk *c = &P.ch[k];
    VkExec *ex = c->ex;
    if (t) cpuctr_tick(CPUCTR_CHUNKS_OUT);   // MKW_CPU_COUNTERS: a chunk thread between its chunks
    uint64_t w0 = kern_now_ns();
    if (again) *ex = *c->ex0, memset(&c->counters, 0, sizeof c->counters);   // the first recording is not submitted
    else *c->ex0 = *ex;
    ex->cb = c->cb = chunk_cb(t, P.fence);
    rec_local_begin(c->cb);   // MKW_REC_LOCAL
    ex->fence = P.fence;
    vk_mem_recording(P.fence);
    vk_exec_wchunk = k;
    vk_completion_defer(&c->done);
    vk_exec_frame_cur = &c->counters;
    c->ulog.nhit = c->ulog.nhpos = 0;
    vk_usnap_log(&c->ulog);
    vk_exec_xfer_again(again);
    if (!again) vk_tex_alias_log(&c->alog);
    int redo = again && c->alog.n;   // op by op, without batches: each copy goes right before its op
    c->alog.made = 0;
    vk_exec_chunk_begin(ex, P.dimg, c->dimg0);
    uint64_t nho = c->ho ? c->ho->last - c->ho->first + 1 : 0;   // its ops count just before the op it goes before
    vk_exec_op_pos_set(nho ? c->op0 - 1 - nho : c->op0);
    vk_tmp_chunk(1);
    vk_exec_draw_upd_seed(ex, P.upd, c->upd0);
    // (a chunk handed out before the walk ended has the next one: the walk goes on adding to nch, ncond and dimg)
    int last = k == __atomic_load_n(&P.nch, __ATOMIC_ACQUIRE) - 1;
    vk_exec_cond_use(P.cond + c->cond0, (last ? P.ncond : P.ch[k + 1].cond0) - c->cond0);
    uint64_t d0 = vk_usnap_thread_drops();
    // up to the next chunk's first op, or to the tail's
    uint64_t ops = nho ? nho : !last ? P.ch[k + 1].op0 - c->op0 : P.tail ? P.plan_ops - c->op0 : UINT64_MAX;
    Pos p = nho ? c->ho->at : c->pos;
    int seg = !redo && vk_exec_seg_mode(), seg_wait = 0;   // MKW_SEG: ops left of a stretch found not to be a segment
    const op_hdr *seg_next = NULL;                // MKW_SEG: where the last segment ended: the next one may begin there
    while (ops-- && vk_exec_settle(&p, P.handles, P.n)) {
        const op_hdr *h = p.h, *next;
        if (redo) vk_tex_alias_redo(&c->alog, vk_exec_op_pos() + 1);
        int run = h->op == OP_DRAW_MESH && !redo ? vk_exec_mesh_run(ex, h, ops + 1, &next) : 0;   // MKW_MESH_BATCH
        if (run) {
            p.h = next, ops -= (uint64_t)run - 1;
            continue;
        }
        if (seg_wait) {
            seg_wait--;
        } else if (seg && (h->op == OP_DRAW || h->op == OP_DRAW_IDX) && ex->in_pass && (h == seg_next || seg_anchor(h))) {
            const op_hdr *sops[SEG_OPS];
            int nd = 0;
            Pos end = p;
            int n = seg_gather(p, ops + 1, sops, &nd, &end);
            int r = n ? vk_exec_seg_begin(ex, sops, n, nd) : SEG_NO;
            if (r == SEG_CAP) {
                for (int i = 0; i < n; i++) {
                    if (is_draw(sops[i]->op)) vk_exec_sec_draw(ex);
                    vk_exec_op(ex, sops[i]);
                }
                vk_exec_seg_end(ex);
            }
            if (n) seg_next = end.h;
            if (r != SEG_NO) {
                p = end, ops -= (uint64_t)n - 1;
                continue;
            }
            seg_wait = n ? n - 1 : 0;
        }
        p.h = nvn_op_next(h);
        if (h->op == OP_DISPATCH && vk_exec_hoisted(vk_exec_op_pos() + 1)) {   // MKW_HOIST: it went in a chunk before
            vk_exec_op_pos_set(vk_exec_op_pos() + 1);
            continue;
        }
        if (is_draw(h->op)) vk_exec_sec_draw(ex);   // MKW_SEC_DRAWS (vk_exec_sec.c)
        if (h->op != OP_QUEUE) vk_exec_op(ex, h);   // the walk made the switch (plan): it ends this chunk
    }
    vk_exec_chunk_end(ex);
    vk_tmp_chunk(0);
    rec_local_end();
    // Ended here, on the thread whose pool it comes from: the replay thread that submits it must not touch it, as this
    // thread may then be recording its next chunk from the same pool (vk_sync_split_with).
    c->bad = vkEndCommandBuffer(c->cb) != VK_SUCCESS || vk_cb_fail_now(again);
    if (t) vk_exec_draw_timing_chunk();   // MKW_REPLAY_PAR_DRAW_TIMES: its stage times, apart from the replay thread's
    vk_mem_count_flush();   // MKW_COUNT_LOCAL: this chunk's census counts
    vk_exec_cond_use(NULL, 0);
    vk_exec_wchunk = VK_WSHARE_TAIL;
    vk_completion_defer(NULL);
    vk_exec_frame_cur = &vk_exec_frame_all;
    vk_usnap_log(NULL);
    vk_tex_alias_log(NULL);
    vk_exec_xfer_again(0);
    vk_mem_recording(t == 0 ? P.fence : 0);   // the replay thread goes on recording the submission
    c->drops = vk_usnap_thread_drops() - d0;
    uint64_t w = kern_now_ns() - w0, m = __atomic_load_n(&P.max_work_ns, __ATOMIC_RELAXED);
    if (!again) c->ns = w;   // (read by the replay thread once P.ready[k] says it is recorded: cost_learn)
    __atomic_fetch_add(&P.work_ns, w, __ATOMIC_RELAXED);
    if (k < CH_STAT && !again) {   // MKW_TRACE=perf: which chunk of the submission is the long one, and when it is ready
        __atomic_fetch_add(&P.ch_ns[k], w, __ATOMIC_RELAXED);
        __atomic_fetch_add(&P.ch_rdy[k], kern_now_ns() - P.t_job, __ATOMIC_RELAXED);
        __atomic_fetch_add(&P.ch_n[k], 1, __ATOMIC_RELAXED);
    }
    while (w > m && !__atomic_compare_exchange_n(&P.max_work_ns, &m, w, 1, __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {}
    if (t) cpuctr_tick(CPUCTR_CHUNKS), cpuctr_add(CPUCTR_CHUNKS, CPUCTR_WALL, w);   // (the replay thread's own chunk
                                                                                    // is counted with its submission)
}

static void send_ready(int wait);

// Chunk k once handed out (MKW_REPLAY_PAR_PIPE: the walk may still be before its end); 0 when the job has no chunk k.
static int chunk_wait(int k, uint32_t gen) {
    // (avail first: a later job bumps gen before it hands out anything, so a late thread sees the new gen here)
    if (k < __atomic_load_n(&P.avail, __ATOMIC_ACQUIRE) && __atomic_load_n(&P.gen, __ATOMIC_ACQUIRE) == gen) return 1;
    plat_mutex_lock(&P.lock);
    while (k >= P.avail && P.walking && P.gen == gen) plat_cond_wait(&P.work, &P.lock);
    int ok = k < P.avail && P.gen == gen;
    plat_mutex_unlock(&P.lock);
    return ok;
}

// Where each chunk thread runs and how many of them take chunks (vk_exec_par_place): written by the replay thread
// between jobs, read by the threads at their next one.
static uint64_t place_mask[MAX_THREADS + 1];
static int place_active;
static uint32_t place_gen;

void vk_exec_par_place(const uint64_t *masks, int n, int active) {
    for (int t = 1; t <= MAX_THREADS; t++) __atomic_store_n(&place_mask[t], t <= n ? masks[t] : 0, __ATOMIC_RELAXED);
    __atomic_store_n(&place_active, active, __ATOMIC_RELAXED);
    __atomic_add_fetch(&place_gen, 1, __ATOMIC_RELEASE);
}

int vk_exec_par_threads(void) { return P.subs ? P.threads : 0; }

// A thread late from the previous job takes nothing of the next one: an index is claimed only while P.next still holds
// the thread's own generation. Added to it blindly and compared after, a late thread used up an index of the next job
// that nobody then recorded, and send_ready waited for it for good (04/12/2026: a capture's replay with a thread made
// late had no end after 240 s).
static void take_chunks(int t, uint32_t gen) {
    int active = __atomic_load_n(&place_active, __ATOMIC_RELAXED);
    if (t && active && t > active) return;   // MKW_REPLAY_L3: more threads than it has cores for
    for (;;) {
        uint64_t v = __atomic_load_n(&P.next, __ATOMIC_ACQUIRE);
        do
            if ((uint32_t)(v >> 32) != gen) return;
        while (!__atomic_compare_exchange_n(&P.next, &v, v + 1, 1, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE));
        int k = (int)(uint32_t)v;
        if (!chunk_wait(k, gen)) return;
        k = P.reverse ? P.nch - 1 - k : k < P.norder && P.order[k] < P.nch ? P.order[k] : k;
        chunk_record(k, t, 0);
        plat_mutex_lock(&P.lock);   // the replay thread may wait for this chunk to send it (send_ready)
        if (!k) P.ch0_rdy_ns += kern_now_ns() - P.t_job;
        __atomic_store_n(&P.ready[k], 1, __ATOMIC_RELEASE);
        plat_cond_broadcast(&P.finished);
        plat_mutex_unlock(&P.lock);
        if (!t) send_ready(0);
    }
}

static void worker_main(void *arg) {
    int t = (int)(intptr_t)arg;
    uint32_t seen = 0, placed = 0;
    for (;;) {
        plat_mutex_lock(&P.lock);
        while (P.gen == seen) plat_cond_wait(&P.work, &P.lock);
        seen = P.gen;
        plat_mutex_unlock(&P.lock);
        uint32_t pg = __atomic_load_n(&place_gen, __ATOMIC_ACQUIRE);
        if (pg != placed) {
            uint64_t m = __atomic_load_n(&place_mask[t], __ATOMIC_RELAXED);
            if (m) plat_thread_affinity(NULL, m);
            placed = pg;
        }
        vk_frame_thread();
        if (t <= __atomic_load_n(&P.threads_now, __ATOMIC_ACQUIRE)) take_chunks(t, seen);
    }
}

// Threads that record chunks, besides the replay thread, by logical CPUs (MKW_REPLAY_PAR_THREADS).
// 5 from 12: in a 2-player race the replay waited 6.3 ms a frame for its chunks with the 3 threads busy 6.4 ms each
// (off-CPU profile, sim2-off2); with 5 its median went from 15.4-15.9 ms to 13.9 and the frame from 22.1-22.9 to 21.1
// (Ryzen 5 7535HS, 6 cores and 12 threads, simulated GPU; sim2-t5b against sim2-t3b, sim2-tr and sim2-notr).
// 4 from 8 (3 before): the same wait with 1 player, 7.4-8.2 ms a frame with the 3 threads busy 7-8 ms each. MKW_AB with
// 3 and 4 threads, 4 runs of 2 races at 150cc: replay -0.87 to -1.52 ms, stutters 51 -> 43 a minute, GPU the same
// (p2thr, 25/12/2026: a 5900X held to 4 cores and 8 threads at 60 % of its clock, RTX 3080 Ti, 1080 lines). Not
// measured on a Steam Deck (4 cores and 8 threads too, its CPU and GPU on one power budget).
static int chunk_threads(uint32_t cpus) { return cpus >= 12 ? 5 : cpus >= 8 ? 4 : cpus >= 4 ? 2 : 1; }

// MKW_REPLAY_PAR_COST by logical CPUs: on where the replay waits for full chunk threads. MKW_AB, 4 runs of 2 races each,
// chunk_threads' setup: with 3 threads, stutters 45 -> 36 a minute and replay -0.15 to -0.67 ms (p2cost); with 4 and the
// GPU held at 500 MHz, replay -0.74 to -1.01 ms, GPU +0.16, stutters 45 -> 43 (p2both). Both changes against neither, the
// same GPU clock: replay -1.62 to -1.99 ms, frame -0.7 to -1.2, GPU +0.26, stutters 44 -> 42 (p2fin). With 24 logical CPUs
// at 1440 lines the replay took 3.6 ms instead of 3.9 and the frame, stutters and GPU stayed the same (4 runs a side,
// p2all, 26/12/2026). With 12 a four-player race waits for the heavy chunk of each view (384 draws in 3-4 ms, where others
// take 0.3-1.5): MKW_AB and its inverted twin, twice each, 60 s of race, 1440 lines, MKW_FPS=60, Ryzen 5 5600X and RX 7800
// XT held to 2.1 GHz: frame -1.0 ms (27/12/2026). Off above 12, where a slow GPU would pay
// the barriers for nothing. Under 8 it is not measured.
static const char *cost_default(uint32_t cpus) { return cpus >= 8 && cpus <= 12 ? "1" : "0"; }

static int draw_limit(const char *name, int fallback) {
    const char *s = cfg_get(name);
    if (!s || !*s || !strcmp(s, "0")) return fallback;
    char *end;
    long long n = strtoll(s, &end, 10);
    // A pass may take twice the limit, rounded up to a cost bucket.
    if (!*end && n > 0 && n <= (INT32_MAX - COST_CB) / 2) return (int)n;
    rt_log("vk: invalid %s=%s, using %d", name, s, fallback);
    return fallback;
}

static int chunk_default(int cores) { return cores >= 8 ? CHUNK_DRAWS_8 : 384; }

static void setup(void) {
    // On by default with 4+ physical cores: with the serial head it is neutral where the GPU sets the frame, with 1
    // player (hd3a/hd3b: +0.28 ms) and 2 (hd4a/hd4b: +0.50 ms, the recording 34 -> 30 ms), i5-8400 with 6 cores and
    // a GTX 1050 Ti; it gains where the recording sets it, as in split screen on 4 cores: a Ryzen 9 5900X held to
    // cores 0-3 by its affinity, RTX 3080 Ti, 1440p, MKW_REPLAY_PAR=ab and its inverted twin, windows paired by world
    // clock (08/12/2026). With their SMT siblings (3 chunk threads) 4 players -8.97 ms a frame (33.9 -> 25.0, game
    // speed 0.45x -> 0.63x), 2 players -1.24 and -1.74 in two pairs (18.8 -> 17.6, at the 60 fps cap), 1 player at
    // the cap either way but at full speed (0.97-0.99x -> 1.00x; the replay -2.30 ms, the GPU +0.23); without them
    // (2 threads) 4 players' game speed 0.32x -> 0.45x. From 6 cores before: on a Steam Deck's 4 the chunk threads
    // took the game's CPU, 2 players 25.4 -> 22 fps (#449), before the head. Not measured on a Deck since, where the
    // APU's CPU and GPU share one power budget that a desktop CPU cannot show. 0 when the core count is unknown.
    uint64_t all, first;
    int cores = plat_cpu_cores(&all, &first);
    P.mode = rt_knob("REPLAY_PAR", cores >= 4 ? "1" : "0");
    const char *e = cfg_get("MKW_REPLAY_WALK");
    P.walk_diag = e && atoi(e) > 0;
    P.chunk_draws = draw_limit("MKW_REPLAY_PAR_DRAWS", 0);
    P.chunk_auto = !P.chunk_draws;
    if (P.chunk_auto) P.chunk_draws = chunk_default(cores);
    // MKW_REPLAY_PAR_DRAWS_B=N (with MKW_AB, a measurement): N draws a chunk in the B blocks. Why: on a Radeon 660M
    // two 384-draw chunks of ~14 us a draw (5-5.5 ms each, the others 0.2-2 ms) are what the heavy part of the
    // frame's GPU work waits for (pt9, hd660tl), and each cut inside a pass costs GPU time, so only an A/B decides.
    P.chunk_draws_b = draw_limit("MKW_REPLAY_PAR_DRAWS_B", 0);
    if (P.chunk_draws_b) rt_log("vk: replay chunks: %d draws a chunk in the A blocks, %d in the B blocks (MKW_REPLAY_PAR_DRAWS_B)", P.chunk_draws, P.chunk_draws_b);
    // MKW_REPLAY_PAR_WARM (120): submissions replayed serially first, so the lazily set up switches and caches settle.
    // mkw --replay sets 0: a capture holds 12-16 submissions, and with 120 none was ever recorded in chunks.
    e = cfg_get("MKW_REPLAY_PAR_WARM");
    P.warm = e ? atoi(e) : 120;
    e = cfg_get("MKW_REPLAY_PAR_FIRST");   // the first chunk's draws, doubling up to MKW_REPLAY_PAR_DRAWS; 0: all equal
    P.first_draws = e ? atoi(e) : 64;
    // MKW_REPLAY_PAR_INPASS=0 (a measurement): no cut inside a pass, only where the target changes. Those cuts store
    // and load the pass's targets again behind a full barrier (pab3); with them the GPU went +1.6-1.9 ms a frame on the
    // 660M (cut2) and +3 on the GTX 1050 Ti (wpar1).
    P.inpass = rt_knob("REPLAY_PAR_INPASS", "1") != 0;
    // MKW_REPLAY_PAR_INPASS_ONE ("ab" in the B blocks): a long pass is cut once it has the chunk's draws, not twice
    // them. Why (w60b, GTX 1050 Ti, 1 player, MKW_FPS=60): the race submission's long pass made a 768-draw chunk of
    // ~9 us a draw, 6.7-7.1 ms recording against 0.2-1.9 for every other chunk, ready 9-9.4 ms after the job began
    // while the rest were by 5.6: the replay's tail after the game's last submit waited for it alone. A/B w60ab (same
    // card, 120 pairs of 1 s blocks): frame -0.89 ms +-0.29, replay -0.96 +-0.20, fence wait unchanged. On by default.
    P.inpass_one = rt_knob("REPLAY_PAR_INPASS_ONE", "1");
    uint32_t cpus = plat_cpu_count();
    // ("ab": by cost in the B blocks; the profile is learned in both)
    P.cost = rt_knob("REPLAY_PAR_COST", cost_default(cpus));
    P.precheck = rt_knob("REPLAY_PAR_PRECHECK", "1") != 0;
    P.plan_drop = rt_knob("PLAN_DROP", "1");
    // MKW_REPLAY_PAR_PIPE (default 1; "ab"; 0: the walk in full first, as before 16/11/2026): each chunk handed out
    // to the threads, and sent when ready, as soon as the walk is past its end (publish).
    P.pipe = rt_knob("REPLAY_PAR_PIPE", "1");
    P.ew = rt_knob("EARLY_WALK", "1");   // (early_walk)
    P.scan = rt_knob("REPLAY_PAR_SCAN", "1");
    // draws of the serial head (with PIPE and threads); 0: none; "ab[:N]": N in the A blocks, none in the B blocks
    e = cfg_get("MKW_REPLAY_PAR_HEAD");
    P.head_ab = e && !strncmp(e, "ab", 2);
    if (P.head_ab) e = e[2] == ':' ? e + 3 : NULL;
    // No head by default with 12 processors and more: the replay thread spent 2.1-2.7 ms on its 350-530 draws while the
    // chunk threads had room, and nothing else began before its end. A/B in a run, Ryzen 5 5600X and RX 7800 XT, plain
    // and inverted (27/12/2026): -1.19 ms a frame with 4 players, -0.24 with 2 (at the 60 fps cap most of the time).
    P.head_draws = e ? atoi(e) : cpus >= 12 && !P.head_ab ? 0 : 256;
    e = cfg_get("MKW_REPLAY_PAR_THREADS");   // threads besides the replay thread
    P.threads = e ? atoi(e) : chunk_threads(cpus);
    if (P.threads < 0) P.threads = 0;   // 0: the chunks in order on the replay thread (a check of the chunking alone)
    // MKW_REPLAY_PAR_DEPTH=0 (a measurement): as before 07/11/2026, chunks after the first clear depth layer by layer
    // and are cut between the layers of one depth image.
    e = cfg_get("MKW_REPLAY_PAR_DEPTH");
    P.depth_off = e && !atoi(e);
    // MKW_REPLAY_PAR_ORDER=reverse (diagnosis): chunks taken last first; with no threads, out of order without any
    // concurrency: whether a fault comes from the order chunks are recorded in or from threads racing.
    e = cfg_get("MKW_REPLAY_PAR_ORDER");
    P.reverse = e && !strcmp(e, "reverse");
    // MKW_REPLAY_PAR_CUT=X (diagnosis): two chunks, cut after the submission's X-th draw. With ORDER=1,0 and no threads
    // a fault from the recording order shows for X between the op that changes some state and the one reading it:
    // two searches over X find both.
    // MKW_REPLAY_PAR_OPLOG=from,to (diagnosis): the walk logs every op after draw `from` up to draw `to`.
    e = cfg_get("MKW_REPLAY_PAR_OPLOG");
    if (e) P.oplog[0] = atoi(e), P.oplog[1] = strchr(e, ',') ? atoi(strchr(e, ',') + 1) : P.oplog[0];
    e = cfg_get("MKW_REPLAY_PAR_CUT");
    P.cut = e ? atoi(e) : 0;
    // MKW_REPLAY_PAR_CUT_OP=X (diagnosis): as CUT, cut before the submission's X-th op (OPLOG numbers them): the op that
    // changes some state and the one that reads it, not just their draws.
    e = cfg_get("MKW_REPLAY_PAR_CUT_OP");
    P.cut_op = e ? atoi(e) : 0;
    e = cfg_get("MKW_REPLAY_PAR_ORDER");
    // MKW_REPLAY_PAR_ORDER=1,0,2 (diagnosis): the first chunks of each submission taken in that order, the rest in
    // order; with no threads it tells which pair of chunks a fault from the recording order lies in.
    for (const char *s = e; s && !P.reverse && *s && P.norder < MAX_CHUNKS; s += strcspn(s, ","), s += *s == ',')
        P.order[P.norder++] = atoi(s);
    // MKW_REPLAY_PAR_THREADS_B=N (with MKW_AB, a measurement): N chunk threads in the B blocks, the default in the A
    // blocks; all N are made and placed, the extra ones idle in A.
    e = cfg_get("MKW_REPLAY_PAR_THREADS_B");
    P.threads_a = P.threads;
    if (e && atoi(e) > P.threads) P.threads = atoi(e);
    if (P.threads > MAX_THREADS) P.threads = MAX_THREADS;
    if (P.threads_a > P.threads) P.threads_a = P.threads;
    P.threads_now = P.threads;
    if (P.threads_a < P.threads) rt_log("vk: replay chunks: %d threads in the A blocks, %d in the B blocks (MKW_REPLAY_PAR_THREADS_B)", P.threads_a, P.threads);
    if (P.walk_diag) rt_log("vk: light walk of each submission before its replay (MKW_REPLAY_WALK, a measurement)");
    if (!P.mode) return;
    plat_cond_init(&P.work), plat_cond_init(&P.finished);
    for (int t = 1; t <= P.threads; t++)
        if (!plat_thread_spawn(worker_main, (void *)(intptr_t)t, "vk chunks", 0)) rt_fatal("vk: cannot start a replay chunk thread");
    rt_log("vk: replay in chunks of %d draws on %d threads besides the replay thread%s (MKW_REPLAY_PAR)", P.chunk_draws,
           P.threads, P.mode == 2 ? ", in the B blocks" : "");
}

// A chunk that bound a uniform snapshot copy at a position after a GPU write into that region (made by an earlier
// chunk that recorded later) has to bind guest memory there: the chunk records again, now that every drop position
// is known. Its first command buffer is ended and left unsubmitted; its callbacks stay queued (they free what it used).
static int wrong_hits(const Chunk *c) {
    for (int i = 0; i < c->ulog.nhit; i++)
        if (vk_usnap_drop_at(c->ulog.hit[i]) <= (uint64_t)(uint32_t)c->ulog.hpos[i]) return 1;
    return 0;
}

// A chunk whose recording ran out of memory (Pit Stop b2cc2e7b, MIT: vk_sync.c vk_cb_begin) records again on this thread
// once memory is freed; failing again, it is left out: a frame lacks its draws.
static void chunk_failed(int k, const Chunk *c) {
    static int n;
    if (++n <= 32 || !(n & (n - 1)))
        rt_log("vk: replay chunk %d of %d: recording failed, %s (%d so far)", k, P.nch,
               c->bad ? "again too: its draws are left out" : "recorded again", n);
}

// Chunks from the next unsent one while they are ready, then sent together; wait: until every chunk is sent. A chunk's
// wrong_hits is known once the chunks up to it are recorded: a drop is kept at its lowest position (vk_usnap_drop),
// and later chunks only drop at positions after its own.
// Only the chunks handed out (P.avail): during a pipelined walk, the later ones are not planned yet.
static void send_ready(int wait) {
    while (P.sent < P.avail) {
        int from = P.sent;
        for (int k = from; k < P.avail; k++) {
            if (!__atomic_load_n(&P.ready[k], __ATOMIC_ACQUIRE)) {
                if (!wait || k > from) break;
                uint64_t q0 = kern_now_ns();
                plat_mutex_lock(&P.lock);
                while (!__atomic_load_n(&P.ready[k], __ATOMIC_ACQUIRE)) plat_cond_wait(&P.finished, &P.lock);
                plat_mutex_unlock(&P.lock);
                cpuctr_add(CPUCTR_REPLAY, CPUCTR_WAIT, kern_now_ns() - q0);   // MKW_CPU_COUNTERS: waiting for a chunk
            }
            Chunk *c = &P.ch[k];
            // the first recording was ended by its thread (chunk_record); the second is on this thread's pool
            int failed = c->bad;
            if (failed) vk_mem_relieve_back(16ull << 20, "a replay chunk");
            if (failed || (vk_usnap_regions() && wrong_hits(c))) chunk_record(k, 0, 1), P.n_again++;
            if (failed || c->bad) chunk_failed(k, c);
            vk_exec_frame_add(&c->counters);
            for (int i = 0; i < c->done.n; i++) vk_completion_ent(c->done.e[i]);
            if (c->drops && k < P.nch - 1) P.drops_early += c->drops;
            P.sent = k + 1;
        }
        if (P.sent == from) return;
        VkCommandBuffer cbs[MAX_CHUNKS];
        int ncb = 0;
        for (int k = from; k < P.sent; k++)
            if (!P.ch[k].bad) cbs[ncb++] = P.ch[k].cb;
        // The part before ends outside a pass, and with its feedback-layout targets back in GENERAL: the chunks begin
        // with none (vk_exec_chunk_begin), so a depth target the head left in ATTACHMENT_FEEDBACK_LOOP_OPTIMAL_EXT was
        // attached by chunk 0 in GENERAL (the validation layer at vkQueueSubmit2: expects GENERAL, current layout
        // ATTACHMENT_FEEDBACK_LOOP_OPTIMAL_EXT, depth and stencil aspects, val1 17/11/2026).
        if (!from) {
            if (P.ex->nfbl || P.ex->dopt_img) vk_exec_barrier_whole(P.ex);
            else vk_exec_pass_end(P.ex);
            P.first_ns += kern_now_ns() - P.t_job;
        }
        // MKW_EARLY_PART: the ops before the next chunk are in the part (its start is known once it is handed out; one
        // less: an op cut at a chunk's start counts in it; two before a run brought forward, whose writes count there)
        int nx = P.sent < __atomic_load_n(&P.avail, __ATOMIC_ACQUIRE);
        uint64_t before = nx ? P.ch[P.sent].op0 : 0, less = nx && P.ch[P.sent].ho ? 2 : 1;
        vk_sync_split_cover(before > less ? before - less : 0);
        P.ex->cb = vk_sync_split_with(cbs, ncb);
        for (int k = from; k < P.sent; k++) P.part[k] = vk_sync_part_next() - 1;
        if (!wait) return;
    }
}

static int par_run(VkExec *ex, const uint64_t *handles, int n, int diag) {
    if (P.walk_diag && !P.mode) {   // the walk alone
        P.pipe_now = 0;
        uint64_t t0 = kern_now_ns();
        plan(ex, handles, n, 256);
        P.n_draws += (uint64_t)P.plan_draws;
        uint64_t d = kern_now_ns() - t0;
        P.walk_ns += d, P.w_subs++;
        if (d > P.max_rec_ns) P.max_rec_ns = d;
        return 0;
    }
    // A frame dump (MKW_DUMP) records its copies into the command buffer being recorded: with chunk threads that is
    // several at once, so it stays serial; with none (MKW_REPLAY_PAR_THREADS=0) the chunks may be dumped, in their order
    // (diag, which a dump also sets, still keeps them serial: the next step for the title's order fault).
    if (!P.mode || !RT_KNOB_ON(P.mode) || diag || (vk_dump_armed && P.threads) || P.subs <= (uint64_t)P.warm) return 0;
    if (vk_exec_oq_busy()) return P.n_serial[WHY_BUSY]++, 0;
    // DLSS / FSR 3.1 (vk_temporal.c): the upscaler's hooks keep state from one draw to the next of the frame (the
    // jitter of the scene's draws, the SMAA blend's output for the upscale dispatch, the picture before the HUD for the
    // last pass), which chunks recorded out of order on other threads would mix up. The scene before its first draw may
    // go in chunks (plan stops there, vk_exec_par_tail); the submissions after it in the frame, 3D and frames that are
    // not known to have an upscale stay serial. In a 2-player race it rests.
    if (vk_tmp_in_order() || (vk_tmp_upscales() && vk_st_planned())) return P.n_serial[WHY_TEMPORAL]++, 0;
    uint64_t t0 = kern_now_ns();
    chunk_limits();
    P.cost_now = 0, P.cost_run = 0;   // MKW_REPLAY_PAR_COST: set by cost_begin once a prescan knows the draws
    P.ew_now = RT_KNOB_ON(P.ew) && vk_exec_early_wanted();
    P.handles = handles, P.n = n, P.fence = ex->fence, P.ex = ex, P.sent = 0, P.avail = 0, P.qleft = 0;
    vk_exec_written_share(ex);   // before the head: the chunk threads and this one note at the same fence
    // MKW_REPLAY_PAR_PIPE: chunks handed out from the walk (publish) once prescan rules out an op it could not leave;
    // the diagnoses that pick the chunks' order need them all first
    P.pipe_now = RT_KNOB_ON(P.pipe) && !P.reverse && !P.norder;
    P.head_now = P.pipe_now && P.threads && P.head_draws > 0 && !(P.head_ab && rt_ab()), P.head_at = -1;
    P.scan_now = P.head_now && RT_KNOB_ON(P.scan), P.qseen = 0;
    if (P.scan_now) tid_reset();
    int know = P.ew_now && hoist_know(ex, handles, n);
    if (P.ew_now || P.scan_now) early_walk_start(ex, handles, n, P.ew_now, P.scan_now);
    if (know) early_walk_join();
    if (P.pipe_now && !P.head_now) {
        int nupd, ncond, nq;
        uint64_t ps0 = kern_now_ns();
        tid_reset();
        if (P.precheck)
            for (int s = 0; s < NVN_BIND_STAGES; s++) tid_note(ex->tex[s], 128);
        Pos p0 = {0, 0, nvn_op_first(handles[0]), {0}};
        if (!prescan(&p0, handles, n, &nupd, &ncond, &nq)) return 0;
        P.prescan_ns += kern_now_ns() - ps0;
        chunk_fit(P.pre_draws);
        cost_begin(P.pre_draws, 0);   // MKW_REPLAY_PAR_COST (without a head the chunks start at the first op)
        // Every slot checked here in one batch before plan() hands out chunk 0 (at ~0.05 ms), so workers start
        // recording immediately during plan() without contending on tex_lock.
        if (P.precheck) precheck();
        if (nupd > P.cupd && !(P.upd = realloc(P.upd, sizeof *P.upd * (size_t)(P.cupd = nupd + 1024))))
            rt_fatal("vk: out of memory (replay chunks)");
        if (ncond > P.ccond && !(P.cond = realloc(P.cond, sizeof *P.cond * (size_t)(P.ccond = ncond + 64))))
            rt_fatal("vk: out of memory (replay chunks)");
        P.qleft = nq;
    }
    P.t_walk = kern_now_ns(), P.wdraws = 0;
    int r = plan(ex, handles, n, P.chunk_limit);
    P.plan_ns += kern_now_ns() - P.t_walk;
    if (r == 2) return P.n_serial[WHY_FEW]++, 2;   // the head took it all
    if (!r || P.nch < 2) {
        if (P.nch < 2) P.n_serial[WHY_FEW]++;   // (bail already stops when chunks are out)
        if (P.head_at < 0) return 0;
        serial_rest();   // the head was recorded: the rest from where it ended
        return 2;
    }
    vk_exec_shadow_walk(&P.shc, NULL, VK_SHADOW_COMMIT);   // in chunks: the walk's census is the frame's
    if (!P.avail) P.ch0_pub_ns += kern_now_ns() - P.t_walk;   // (handed out below)
    if (P.precheck) precheck();
    if (!P.avail) job_start();
    else P.n_pipe++;
    plat_mutex_lock(&P.lock);   // the walk is done: every chunk handed out
    __atomic_store_n(&P.avail, P.nch, __ATOMIC_RELEASE);
    P.walking = 0;
    if (!P.ew_now) vk_exec_early_end();
    plat_cond_broadcast(&P.work);
    plat_mutex_unlock(&P.lock);
    uint64_t t1 = kern_now_ns();
    // With the walk handing chunks out, the threads have the first ones recorded by now: this thread only sends, in
    // order as they are ready. Taking a chunk too, it sent the ready ones only after recording its own (a 384-768 draw
    // one, 3-4 ms): first send 4.6 ms after the chunks began against 1.3, the GPU starting 7-12 ms after the game's last
    // submit against 2-4 serial (pp60a, 16/11/2026).
    if (!P.pipe_now || !P.threads) take_chunks(0, P.gen);
    send_ready(1);
    uint64_t t2 = kern_now_ns();
    for (int k = 0; k < P.nch && k < CH_STAT; k++) {   // ops and draws; the last chunk runs to the walk's end
        int last = k + 1 == P.nch;
        P.ch_draws[k] += (last ? P.plan_ops : P.ch[k + 1].op0) - P.ch[k].op0;
        P.ch_dr[k] += (uint64_t)((last ? P.plan_draws : P.ch[k + 1].d0) - P.ch[k].d0);
    }
    if (P.cost) cost_learn();   // MKW_REPLAY_PAR_COST: every chunk is recorded (send_ready waited for them)
    // The rest of the submission continues from the state after its last op, in the command buffer of the last send.
    VkExec keep = *ex;
    *ex = P.end;
    ex->cb = keep.cb, ex->fence = keep.fence, ex->recorded = keep.recorded;
    ex->views = keep.views, ex->nviews = keep.nviews, ex->cap_views = keep.cap_views;
    ex->in_pass = 0, ex->rt_resolved = 0, ex->dirty = VK_EXEC_DIRTY_ALL, ex->barrier_at = ex->last_dispatch = ex->clear_run_at = -1;
    ex->nfbl = 0, ex->fbl_mask = 0, ex->fb_dirty = 0, ex->fb_fs = NULL, ex->dopt_img = VK_NULL_HANDLE;
    vk_exec_draw_new_cb();
    P.n_par++, P.n_chunks += (uint64_t)P.nch, P.n_draws += (uint64_t)P.plan_draws, P.walk_ns += t1 - t0, P.rec_ns += t2 - t1;
    if (t2 - t1 > P.max_rec_ns) P.max_rec_ns = t2 - t1;
    P.wb_fence = ex->fence;
    return 1;
}

void vk_exec_par_wb_early(uint64_t fence) {
    if (P.wb_fence != fence || !vk_wb_early_on()) return;
    VkWbItem *it;
    int n = vk_exec_wshare_take(fence, P.part, P.nch, &it);
    vk_wb_early_push(fence, it, n);
}

// After a submission in chunks: what the walk left from the temporal upscaler's first draw on (plan), recorded in order
// on the replay thread with every chunk before it recorded and sent.
void vk_exec_par_tail(VkExec *ex) {
    if (!P.tail) return;
    P.tail = 0, P.n_tail++;
    vk_exec_fence_cut(ex);   // MKW_FENCE_CUT: what the game waits for ends here
    vk_exec_queues_set(&P.wq);
    vk_exec_op_pos_set(P.plan_ops);
    vk_exec_draw_upd_seed(ex, P.upd, P.nupd);
    Pos p = P.tail_pos;
    while (vk_exec_settle(&p, P.handles, P.n)) {
        const op_hdr *h = p.h;
        p.h = nvn_op_next(h);
        if (h->op == OP_DISPATCH && vk_exec_hoisted(vk_exec_op_pos() + 1)) vk_exec_op_pos_set(vk_exec_op_pos() + 1);
        else if (vk_exec_op(ex, h)) vk_exec_drew(ex), P.n_tdraws++;
    }
}

int vk_exec_par(VkExec *ex, const uint64_t *handles, int n, int diag) {
    if (!P.subs++) setup();
    P.ew_now = P.scan_now = 0;
    vk_exec_hoist_reset();
    int r = par_run(ex, handles, n, diag);
    if (P.ew_now || P.scan_now) early_walk_join();
    vk_exec_hoist_count();
    return r;
}

void vk_exec_par_log(void) {
    vk_exec_sec_log();   // MKW_SEC_DRAWS (vk_exec_sec.c)
    vk_exec_seg_log();   // MKW_SEG (vk_exec_seg.c)
    uint64_t frames = __atomic_load_n(&gfx_counters.frames, __ATOMIC_RELAXED), nf = frames - P.w_frames0;
    if (!nf && P.n_par) nf = 1;   // mkw --replay's closing line: its presents may not count as frames
    P.w_frames0 = frames;
    if (P.walk_diag && !P.mode && P.w_subs && nf)
        rt_log("perf: light walk %.3f ms per frame (%llu frames, %llu submissions, max %.3f ms each; %.0f draws per frame)",
               (double)P.walk_ns / 1e6 / (double)nf, (unsigned long long)nf, (unsigned long long)P.w_subs,
               (double)P.max_rec_ns / 1e6, (double)P.n_draws / (double)nf);
    else if (P.mode && nf)
        rt_log("perf: replay in chunks: %llu submissions (%.1f chunks, %.0f draws each), serial %llu (in-order op) %llu "
               "(under 2 chunks) %llu (counting on) %llu (temporal upscaler); in-order ops: report %llu reset %llu cond %llu queues %llu; per frame walk %.3f ms, chunks %.3f ms (max %.3f a submission); "
               "first send %.2f ms after the chunks start (a submission); "
               "uniform snapshot drops before the last chunk %llu, chunks recorded again for them %llu; conditions decided by the walk %llu; "
               "cuts inside a pass %.1f, at a queue switch %.1f a submission (MKW_REPLAY_PAR_INPASS); "
               "slots checked ahead %.0f per frame in %.3f ms (MKW_REPLAY_PAR_PRECHECK); "
               "chunks handed out during the walk in %llu submissions (MKW_REPLAY_PAR_PIPE); first chunk %.0f draws, "
               "handed out %.2f ms after the walk began and recorded %.2f ms after that; "
               "serial heads %llu of %.0f draws in %.2f ms (MKW_REPLAY_PAR_HEAD); "
               "the chunks' recording %.3f ms per frame summed over the threads, the longest chunk %.2f ms",
               (unsigned long long)P.n_par,
               P.n_par ? (double)P.n_chunks / (double)P.n_par : 0, P.n_par ? (double)P.n_draws / (double)P.n_par : 0,
               (unsigned long long)(P.n_serial[WHY_REPORT] + P.n_serial[WHY_RESET] + P.n_serial[WHY_COND] +
                                    P.n_serial[WHY_QUEUE]),
               (unsigned long long)P.n_serial[WHY_FEW], (unsigned long long)P.n_serial[WHY_BUSY],
               (unsigned long long)P.n_serial[WHY_TEMPORAL],
               (unsigned long long)P.n_serial[WHY_REPORT], (unsigned long long)P.n_serial[WHY_RESET],
               (unsigned long long)P.n_serial[WHY_COND], (unsigned long long)P.n_serial[WHY_QUEUE], (double)P.walk_ns / 1e6 / (double)nf,
               (double)P.rec_ns / 1e6 / (double)nf, (double)P.max_rec_ns / 1e6,
               P.n_par ? (double)P.first_ns / 1e6 / (double)P.n_par : 0, (unsigned long long)P.drops_early, (unsigned long long)P.n_again,
               (unsigned long long)P.n_cond, P.n_par ? (double)P.n_inpass / (double)P.n_par : 0,
               P.n_par ? (double)P.n_qcut / (double)P.n_par : 0, (double)P.n_pre / (double)nf, (double)P.pre_ns / 1e6 / (double)nf,
               (unsigned long long)P.n_pipe, P.n_par ? (double)P.ch0_draws / (double)P.n_par : 0,
               P.n_par ? (double)P.ch0_pub_ns / 1e6 / (double)P.n_par : 0, P.n_par ? (double)P.ch0_rdy_ns / 1e6 / (double)P.n_par : 0,
               (unsigned long long)P.n_head, P.n_head ? (double)P.head_ndraws / (double)P.n_head : 0,
               P.n_head ? (double)P.head_ns / 1e6 / (double)P.n_head : 0,
               (double)__atomic_load_n(&P.work_ns, __ATOMIC_RELAXED) / 1e6 / (double)nf,
               (double)__atomic_load_n(&P.max_work_ns, __ATOMIC_RELAXED) / 1e6);
    __atomic_store_n(&P.work_ns, 0, __ATOMIC_RELAXED), __atomic_store_n(&P.max_work_ns, 0, __ATOMIC_RELAXED);
    if (P.n_tail)
        rt_log("perf: replay in chunks up to the temporal upscaler: %llu submissions, %.0f draws after it in order each (MKW_TEMPORAL_PAR)",
               (unsigned long long)P.n_tail, (double)P.n_tdraws / (double)P.n_tail);
    P.n_tail = P.n_tdraws = 0;
    if (P.mode && nf && (rt_trace & RT_TRACE_PERF)) {
        char b[1400];
        int o = 0;
        for (int k = 0; k < CH_STAT && o < (int)sizeof b - 64; k++) {
            uint64_t n = __atomic_exchange_n(&P.ch_n[k], 0, __ATOMIC_RELAXED);
            uint64_t ns = __atomic_exchange_n(&P.ch_ns[k], 0, __ATOMIC_RELAXED), rdy = __atomic_exchange_n(&P.ch_rdy[k], 0, __ATOMIC_RELAXED);
            uint64_t ops = P.ch_draws[k], dr = P.ch_dr[k];
            P.ch_draws[k] = P.ch_dr[k] = 0;
            if (n) o += snprintf(b + o, sizeof b - (size_t)o, " %d:%.2f@%.2f/%llu/%llu", k, ns / 1e6 / (double)n, rdy / 1e6 / (double)n,
                                 (unsigned long long)(ops / n), (unsigned long long)(dr / n));
        }
        if (o) rt_log("perf: replay chunks by index (ms recording @ ms ready after the job began / ops / draws):%s; "
                      "draws past a due in-pass cut held by a layered depth clear %llu", b, (unsigned long long)P.n_dchold);
        rt_log("perf: walk breakdown per frame: prescan %.3f ms, precheck %.3f ms, plan %.3f ms (chunk_add %.3f, set_rt %.3f, usnap_join %.3f)",
               (double)P.prescan_ns / 1e6 / (double)nf, (double)P.pre_ns / 1e6 / (double)nf,
               (double)P.plan_ns / 1e6 / (double)nf, (double)P.chunk_add_ns / 1e6 / (double)nf,
               (double)P.set_rt_ns / 1e6 / (double)nf, (double)P.usnap_join_ns / 1e6 / (double)nf);
        P.n_dchold = 0;
    }
    P.prescan_ns = P.plan_ns = P.chunk_add_ns = P.set_rt_ns = P.usnap_join_ns = 0;
    P.walk_ns = P.rec_ns = P.max_rec_ns = P.first_ns = P.n_par = P.n_chunks = P.n_draws = P.drops_early = P.w_subs = P.n_cond = P.n_again = 0;
    P.n_inpass = P.n_qcut = P.n_pre = P.pre_ns = P.n_pipe = P.ch0_draws = P.ch0_pub_ns = P.ch0_rdy_ns = 0;
    P.n_head = P.head_ndraws = P.head_ns = 0;
    memset(P.n_serial, 0, sizeof P.n_serial);
    if (P.cost && nf)
        rt_log("perf: replay chunks by cost (MKW_REPLAY_PAR_COST): %llu submissions walked with a profile, %.2f cuts "
               "by cost in each, their chunks' predicted cost off the recorded one by %.0f%%; %llu where no chunk "
               "could reach the cap",
               (unsigned long long)P.n_costsub, P.n_costsub ? (double)P.n_costcut / (double)P.n_costsub : 0.0,
               P.cost_meas_ns > 0 ? 100.0 * P.cost_err_ns / P.cost_meas_ns : 0.0, (unsigned long long)P.n_costidle);
    P.n_costsub = P.n_costcut = P.n_costidle = 0, P.cost_err_ns = P.cost_meas_ns = 0;
}
