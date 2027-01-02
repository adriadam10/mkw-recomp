// MKW_HOIST (default: as MKW_GAME_AHEAD; 0, 1, "ab"): the dispatches whose results the game waits for, run as soon as what
// they read is ready instead of where the game put them. With the game a frame ahead it reads each frame a block of depth
// ranges that two dispatches at the very end of the scene write (ops 51 006 and 51 011 of 51 600 in the capture of a race),
// so it waited for nearly the whole frame of the GPU: 6.5-7.6 ms on a GTX 1050 Ti (v1b, 02/01/2027). All they read is the
// quarter-size depth, done at 41 to 67 % of the GPU's time, and a block of constants.
//
// The thread that lists a submission's writes (MKW_EARLY_WALK, vk_exec_par.c) also follows the compute stage's binds here,
// and keeps each run of dispatches that writes a page the game's early reads wait for (mem_early_part_pages): the state at
// its first one and where it is. At the submission's end it looks back for the last op that matters to the run: one that
// writes what it reads, or reads or writes what it writes. The walk that plans the chunks, at the first target change past
// that op, gives the run a chunk of its own; the dispatches are skipped at their own place, where only binds are left.
// Nothing between the two places touches the memory involved, so the bits are the same. What cannot be told (storage
// bound at the time without a later bind in its place, a range written both before and after) stays. (Conditions do not
// matter: the replay runs dispatches whatever they say.)
//
// The walk never waits for the answer: a submission whose target change comes first goes as the game recorded it.
// MKW_HOIST_PAGES=<hex,...> (diagnosis): pages taken as waited for, for a capture's replay, where no game reads. There the
// programs are translated before the walk, which is waited for (vk_exec_par.c hoist_know): a capture has a few frames, and
// what its programs write was known only after the first ones, or too late (the one-player race took none, 02/01/2027).
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "vk.h"
#include "vk_draw_internal.h"
#include "vk_exec.h"
#include "vk_stereo.h"

#define PAGE 0x1000ull
#define PAGES 32
#define RUNS 8        // the newest runs kept: the block's writers are the last of the scene, the cascades' among the first
#define MIN_GAIN 2000 // ops a run must come forward by: a chunk more ends its pass behind a full barrier
#define INPUTS 64

enum { IN = 1, OUT = 2 };
typedef struct { uint64_t lo, hi; int how; } Mem;
typedef struct {
    VkExecHoist h;
    uint64_t caller;     // of its last dispatch
    Mem mem[INPUTS];
    int nmem, closed, bad, taken;
    uint64_t from, to;   // ready at this position; once taken, the position its writes count at
    uint64_t use;        // the last draw or dispatch before it: a bind after that is its own
    int pass;            // the mark of the targets bound at its place, and the last draw or clear to them before it
    uint64_t drew;
} Run;
typedef struct { uint64_t lo, hi, first, last; } Wrote;
typedef struct { uint64_t pos, drew; const op_hdr *h; const p_set_rt *rt; } Mark;   // a target change (rt; drew: its pass's last draw or clear), or a copy
typedef struct { uint64_t pos, lo, hi; uint32_t slot; } Bound;                // storage of a waited page's, until the slot's next bind

static struct {
    int on, done, n, newest, open;   // done: the runs are final (release; acquire in the walk); open: the newest may go on
    int hit;                    // the op being looked at writes a waited page
    uint64_t pos, use, page[PAGES], plo, phi;
    int npage;
    VkExec w;
    VkExecQueues q;
    struct { uint64_t id; const p_set_rt *rt; } qrt[VK_EXEC_QUEUES];
    p_set_rt rt0;
    const p_set_rt *rt;
    Run run[RUNS];
    Wrote *wr;
    Mark *mark;
    Bound *bound, *img;
    int nwr, cwr, nmark, cmark, nbound, cbound, nimg, cimg, pass;   // pass: the mark of the targets now bound
    // MKW_TRACE=perf, over 600 submissions
    uint64_t c_sub, c_found, c_taken, c_from, c_first, c_late;
} H;

static int hoist_on(void) {
    static int on = -1;
    if (on < 0) {
        on = rt_knob("HOIST", rt_ahead());
        if (on) rt_log("vk: the dispatches the game waits for run as soon as their inputs are ready%s (MKW_HOIST)", on == 2 ? " in the B blocks" : "");
    }
    return RT_KNOB_ON(on);
}

static void *room(void *v, int n, int *cap, size_t each) {
    if (n < *cap) return v;
    *cap = *cap ? 2 * *cap : 256;
    if (!(v = realloc(v, each * (size_t)*cap))) rt_fatal("vk: out of memory (dispatches brought forward)");
    return v;
}
#define ADD(list, n, cap) (H.list = room(H.list, H.n, &H.cap, sizeof *H.list), &H.list[H.n++])

static int waited(uint64_t lo, uint64_t hi) {   // part of a page the game waits for
    if (hi <= H.plo || lo >= H.phi) return 0;
    for (int i = 0; i < H.npage; i++)
        if (lo < H.page[i] + PAGE && hi > H.page[i]) return 1;
    return 0;
}

// A bind in a slot ends what was there (bound_end looks for the next of its slot), so every bind counts once one of a
// waited page was there; the others cost one comparison.
static uint64_t watched_slot[NVN_BIND_STAGES + 1];   // bit: storage slots 0-15, uniform slots 16-33; the last: vertex buffers
static void bind_note(int stage, int bit, uint64_t addr, uint64_t size) {
    int w = addr && waited(addr, addr + (size ? size : PAGE));
    if (!w && !(watched_slot[stage] >> bit & 1)) return;
    if (w) watched_slot[stage] |= 1ull << bit;
    *ADD(bound, nbound, cbound) = (Bound){H.pos, w ? addr : 0, w ? addr + (size ? size : PAGE) : 0, (uint32_t)(stage << 8 | bit)};
}

static void page_add(uint64_t p) {
    if (H.npage == PAGES) return;
    H.page[H.npage++] = p;
    if (p < H.plo) H.plo = p;
    if (p + PAGE > H.phi) H.phi = p + PAGE;
}

static void perf_line(void) {
    if (!(rt_trace & RT_TRACE_PERF) || ++H.c_sub < 600) return;
    rt_log("perf: dispatches brought forward over 600 submissions: %llu of %llu runs, from op %.0f to %.0f; %llu known too late "
           "(MKW_HOIST)", (unsigned long long)H.c_taken, (unsigned long long)H.c_found,
           H.c_taken ? (double)H.c_first / (double)H.c_taken : 0.0, H.c_taken ? (double)H.c_from / (double)H.c_taken : 0.0,
           (unsigned long long)H.c_late);
    H.c_sub = H.c_found = H.c_taken = H.c_from = H.c_first = H.c_late = 0;
}

void vk_exec_hoist_reset(void) { H.on = 0, H.n = 0, __atomic_store_n(&H.done, 0, __ATOMIC_RELEASE); }

// The replay thread, before the walk of its own thread starts.
void vk_exec_hoist_begin(const VkExec *ex0) {
    vk_exec_hoist_reset();
    if (!hoist_on() || vk_st_planned()) return;
    perf_line();
    uint64_t pages[PAGES];
    H.npage = 0, H.plo = UINT64_MAX, H.phi = 0;
    for (int i = 0, n = mem_early_part_pages(pages, PAGES, ex0->fence); i < n; i++) page_add(pages[i]);
    for (const char *p = cfg_get("MKW_HOIST_PAGES"); p && *p; p = strchr(p, ',') ? strchr(p, ',') + 1 : NULL)
        page_add(strtoull(p, NULL, 16) & ~(PAGE - 1));
    if (!H.npage) return;
    H.on = 1, H.newest = RUNS - 1, H.open = 0, H.hit = 0, H.pos = H.use = 0;
    H.nwr = H.nmark = H.nbound = H.nimg = H.pass = 0;
    memset(watched_slot, 0, sizeof watched_slot), memset(H.qrt, 0, sizeof H.qrt);
    H.w = *ex0, H.q.n = 0, H.q.cur = 0;
    H.rt0 = ex0->rt, H.rt = &H.rt0;
    *ADD(mark, nmark, cmark) = (Mark){0, 0, NULL, H.rt};
    for (int st = 0; st < NVN_BIND_STAGES; st++) {
        for (int i = 0; i < 16; i++) bind_note(st, i, ex0->ssbo[st][i].addr, ex0->ssbo[st][i].size);
        for (int i = 0; i < 18; i++) bind_note(st, 16 + i, ex0->ubo[st][i].addr, ex0->ubo[st][i].size);
        for (int i = 0; i < 32; i++)
            if (ex0->img[st][i]) *ADD(img, nimg, cimg) = (Bound){0, ex0->img[st][i], 0, (uint32_t)(st << 8 | i)};
    }
    for (int i = 0; i < 16; i++) bind_note(NVN_BIND_STAGES, i, ex0->vbuf[i].address, ex0->vbuf[i].size);
}

// vk_exec_early.c's list: the op at pos writes [lo, hi); other: a copy, clear, counter or uniform update does.
void vk_exec_hoist_wrote(uint64_t lo, uint64_t hi, uint64_t pos, uint32_t other) {
    if (!H.on) return;
    int keep = waited(lo, hi);   // each write of a waited page apart: the frame empties the block first and fills it last
    if (!other && keep) H.hit = 1;
    for (int i = H.nwr - 1; !keep && i >= 0 && i >= H.nwr - 16; i--)
        if (H.wr[i].lo == lo && H.wr[i].hi == hi) {
            H.wr[i].last = pos;
            return;
        }
    *ADD(wr, nwr, cwr) = (Wrote){lo, hi, pos, pos};
}

static void mem_add(Run *r, uint64_t addr, uint64_t size, int how) {
    if (!addr) return;   // the replay binds a zero buffer or image
    if (!size || r->nmem == INPUTS) { r->bad = 1; return; }
    r->mem[r->nmem++] = (Mem){addr, addr + size, how};
}

static void slot_add(Run *r, uint64_t handle, int how) {
    VkTexStorage s;
    if (!handle) return;
    if (vk_texture_slot_storage(NVN_HANDLE_TEX(handle), &s)) mem_add(r, s.addr, s.size, how);
    else r->bad = 1;
}

// What the dispatch with the state w touches.
static void touches(Run *r, VkExec *w) {
    int present;
    vk_exec_draw_thread();   // the tables of programs are the thread's own
    const GfxShader *s = shader_for(w, NVN_STAGE_CS, &present);
    const GfxShaderRes *q;
    if (!s) { r->bad = 1; return; }
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_TEX, &q); i < n; i++)
        for (int k = 0; k < (q[i].count ? q[i].count : 1); k++) {
            if (q[i].slot >= 0 && q[i].slot + k < 128) slot_add(r, w->tex[NVN_STAGE_CS][q[i].slot + k], IN);
            else r->bad = 1;
        }
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_IMG, &q); i < n; i++)
        for (int k = 0; k < (q[i].count ? q[i].count : 1); k++) {
            if (q[i].slot >= 0 && q[i].slot + k < 32) slot_add(r, w->img[NVN_STAGE_CS][q[i].slot + k], q[i].flags & 4 ? IN | OUT : IN);
            else r->bad = 1;
        }
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_SSBO, &q); i < n; i++) {
        p_bind_buf b;
        if (q[i].cbuf_slot >= 3) r->bad = 1;   // an address the shader takes from a uniform block
        else if (vk_exec_ssbo_at(w, NVN_STAGE_CS, &q[i], &b)) mem_add(r, b.addr, b.size, q[i].flags & 1 ? IN | OUT : IN);
    }
    for (int i = 0, n = gfx_shader_resources(s, GFX_RES_UBO, &q); i < n; i++)
        if (q[i].slot >= 3 && q[i].slot - 3 < 18) {
            const p_bind_buf *b = &w->ubo[NVN_STAGE_CS][q[i].slot - 3];
            mem_add(r, b->addr, b->size, IN);
        }
}

// Two dispatches in a row go together when they write the same memory (the block is filled by two); one that only comes
// next to them keeps its own place: in a 1080p race the one before the block's reads the picture just drawn, and held
// them there (k1b, GTX 1050 Ti, 02/01/2027).
static int together(const Run *a, const Run *b) {
    for (int i = 0; i < a->nmem; i++)
        for (int k = 0; k < b->nmem && a->mem[i].how & OUT; k++)
            if (b->mem[k].how & OUT && a->mem[i].lo < b->mem[k].hi && b->mem[k].lo < a->mem[i].hi) return 1;
    return 0;
}

static void dispatch(const VkExecPos *at) {
    if (!H.hit) {
        H.open = 0;
        return;
    }
    static Run now;   // what this one touches
    now.nmem = now.bad = 0;
    touches(&now, &H.w);
    if (!H.open || !together(&H.run[H.newest], &now)) {
        H.newest = (H.newest + 1) % RUNS;   // the oldest gives its place
        if (H.n < RUNS) H.n++;
        Run *r = &H.run[H.newest];
        r->nmem = r->bad = r->taken = 0, r->from = r->to = 0;
        r->h.at = *at, r->h.first = H.pos, r->h.st = H.w, r->use = H.use, H.open = 1;
        r->pass = H.pass, r->drew = H.mark[H.pass].drew;
    }
    Run *r = &H.run[H.newest];
    r->h.last = H.pos, r->caller = ((const p_dispatch *)nvn_op_payload(at->h))->caller;
    r->bad |= now.bad | (r->nmem + now.nmem > INPUTS);
    for (int i = 0; i < now.nmem && r->nmem < INPUTS; i++) r->mem[r->nmem++] = now.mem[i];
}

static void handles(uint64_t *dst, int cap, const p_bind_handles *b) {
    for (int i = 0; i < b->n && i < 32; i++)
        if (b->first + i >= 0 && b->first + i < cap) dst[b->first + i] = b->h[i];
}

// The next op in order, at position pos, `at` the op itself: after vk_exec_early_op, which says what it writes.
void vk_exec_hoist_op(const VkExecPos *at, uint64_t pos) {
    if (!H.on) return;
    const op_hdr *h = at->h;
    const void *a = nvn_op_payload(h);
    VkExec *w = &H.w;
    const int CS = NVN_STAGE_CS;
    H.pos = pos;
    switch (h->op) {
    case OP_BIND_UBO: case OP_BIND_SSBO: {
        const p_bind_buf *b = a;
        int ssbo = h->op == OP_BIND_SSBO;
        if ((uint32_t)b->stage >= NVN_BIND_STAGES || (uint32_t)b->index >= (ssbo ? 16u : 18u)) break;
        if (b->stage == CS) *(ssbo ? &w->ssbo[CS][b->index] : &w->ubo[CS][b->index]) = *b;
        bind_note(b->stage, b->index + (ssbo ? 0 : 16), b->addr, b->size);
        break;
    }
    case OP_BIND_TEX: if (((const p_bind_handles *)a)->stage == CS) handles(w->tex[CS], 128, a); break;
    case OP_BIND_SAMP: if (((const p_bind_handles *)a)->stage == CS) handles(w->samp[CS], 128, a); break;
    case OP_BIND_IMG: {
        const p_bind_handles *b = a;
        if (b->stage == CS) handles(w->img[CS], 32, b);
        for (int i = 0; i < b->n && i < 32; i++)
            *ADD(img, nimg, cimg) = (Bound){pos, b->h[i], 0, (uint32_t)(b->stage << 8 | (b->first + i))};
        break;
    }
    case OP_BIND_VBUF: {
        const p_bind_vbuf *b = a;
        for (int i = 0; i < b->n && b->first >= 0 && b->first + i < 16; i++)
            bind_note(NVN_BIND_STAGES, b->first + i, b->r[i].address, b->r[i].size);
        break;
    }
    case OP_BIND_PROGRAM: w->prog = ((const p_bind_program *)a)->prog, w->prog_stages = ((const p_bind_program *)a)->stages; break;
    case OP_PUSH_CONST: {
        const p_push_const *b = a;
        if (b->stage == CS && b->offset >= 0 && b->size >= 0 && (uint32_t)b->offset + (uint32_t)b->size <= NVN_C24_BYTES)
            memcpy(w->c24[1] + b->offset, b->data, (size_t)b->size);
        break;
    }
    case OP_SET_TEX_POOL: w->tex_pool = ((const p_set_pool *)a)->pool; break;
    case OP_SET_SAMP_POOL: w->samp_pool = ((const p_set_pool *)a)->pool; break;
    case OP_DISPATCH: dispatch(at); break;
    case OP_BARRIER: case OP_BIND_STATE: case OP_BIND_VATTR: case OP_BIND_VSTREAM: break;
    // ---- what ends a run
    case OP_SET_RT: H.rt = a, H.pass = H.nmark, *ADD(mark, nmark, cmark) = (Mark){pos, 0, NULL, H.rt}, H.open = 0; break;
    case OP_COPY_B2B: case OP_COPY_B2T: case OP_COPY_T2T: case OP_COPY_T2B: case OP_CLEAR_TEX:
        *ADD(mark, nmark, cmark) = (Mark){pos, 0, h, NULL}, H.open = 0;
        break;
    case OP_QUEUE: {   // each queue has its targets, as it has its binds
        uint64_t id = ((const p_queue *)a)->id;
        for (int i = 0; i < VK_EXEC_QUEUES; i++)
            if (H.qrt[i].id == H.q.cur || !H.qrt[i].rt) { H.qrt[i].id = H.q.cur, H.qrt[i].rt = H.rt; break; }
        if (vk_exec_queue_swap(&H.q, w, id) == 2)
            for (int i = 0; i < VK_EXEC_QUEUES; i++)
                if (H.qrt[i].rt && H.qrt[i].id == id) H.rt = H.qrt[i].rt;
        H.pass = H.nmark, *ADD(mark, nmark, cmark) = (Mark){pos, 0, NULL, H.rt}, H.open = 0;
        break;
    }
    case OP_DRAW_IDX: {
        uint64_t ib = ((const p_draw_idx *)a)->ibuf;
        if (waited(ib, ib + 1)) *ADD(wr, nwr, cwr) = (Wrote){ib, ib + PAGE, pos, pos};   // read: as good as a write here
        H.open = 0;
        break;
    }
    case OP_DRAW_IDX_IND: case OP_DISPATCH_IND: {
        uint64_t in = h->op == OP_DISPATCH_IND ? ((const p_dispatch_ind *)a)->ind : ((const p_draw_idx_ind *)a)->ind;
        if (waited(in, in + 20)) *ADD(wr, nwr, cwr) = (Wrote){in, in + 20, pos, pos};
        H.open = 0;
        break;
    }
    default: H.open = 0;
    }
    H.hit = 0;
    if (h->op == OP_DRAW || h->op == OP_DRAW_IDX || h->op == OP_DRAW_IDX_IND || h->op == OP_DRAW_MESH || h->op == OP_DISPATCH ||
        h->op == OP_DISPATCH_IND)
        H.use = pos;
    if (h->op == OP_DRAW || h->op == OP_DRAW_IDX || h->op == OP_DRAW_IDX_IND || h->op == OP_DRAW_MESH || h->op == OP_CLEAR_COLOR ||
        h->op == OP_CLEAR_DS || h->op == OP_STEREO)
        H.mark[H.pass].drew = pos;
}

static int over(const Mem *m, uint64_t lo, uint64_t hi) { return m->lo < hi && lo < m->hi; }

static int tex_over(const Run *r, const tex_t *t) {
    VkTexStorage s;
    if (!t || !vk_texture_storage(t, NULL, &s)) return 0;
    for (int i = 0; i < r->nmem; i++)
        if (over(&r->mem[i], s.addr, s.addr + s.size)) return 1;
    return 0;
}

static int buf_over(const Run *r, uint64_t lo, uint64_t hi, int how) {
    for (int i = 0; i < r->nmem; i++)
        if (r->mem[i].how & how && over(&r->mem[i], lo, hi)) return 1;
    return 0;
}

static int copy_over(const Run *r, const op_hdr *h) {
    const void *a = nvn_op_payload(h);
    switch (h->op) {
    case OP_COPY_B2B: {   // (its destination is in the list of writes)
        const p_copy_b2b *c = a;
        return buf_over(r, c->src, c->src + c->size, OUT);
    }
    case OP_COPY_B2T: {
        const p_copy_b2t *c = a;
        return tex_over(r, c->tex) || buf_over(r, c->src, c->src + 1, OUT);
    }
    case OP_COPY_T2T: return tex_over(r, ((const p_copy_t2t *)a)->src) || tex_over(r, ((const p_copy_t2t *)a)->dst);
    case OP_CLEAR_TEX: return tex_over(r, ((const p_clear_tex *)a)->tex);
    default: return 1;   // a texture to a buffer: how far it reaches is not known
    }
}

// From where no draw or dispatch before r finds what b[i] bound: the next bind in its slot, or past the last of them.
static uint64_t bound_end(const Run *r, const Bound *b, int i, int n) {
    if (b[i].pos > r->use) return 0;
    for (int k = i + 1; k < n && b[k].pos <= r->use; k++)
        if (b[k].slot == b[i].slot) return b[k].pos;
    return r->use + 1;
}

static uint64_t later(uint64_t a, uint64_t b) { return a > b ? a : b; }

// Why ready_at left the last run asked about (MKW_TRACE=perf), and the op, range or target it is for.
static const char *left;
static uint64_t left_op, left_lo;
static uint64_t leave(const char *why, uint64_t op, uint64_t lo) {
    left = why, left_op = op, left_lo = lo;
    return UINT64_MAX;
}

// The position from which r may run; UINT64_MAX when that is not before it, or not known.
static uint64_t ready_at(const Run *r) {
    uint64_t from = 1, d = r->h.first;
    if (r->bad) return leave("not all it touches is known", 0, 0);
    for (int i = 0; i < H.nwr; i++) {
        const Wrote *w = &H.wr[i];
        if (w->first > r->h.last || w->first >= d || !buf_over(r, w->lo, w->hi, IN | OUT)) continue;
        if (w->last >= d) return leave("written before and after", w->last, w->lo);   // how late before is not kept
        if (w->last + 1 > from) from = w->last + 1, leave("written", w->last, w->lo);
    }
    for (int i = 0; i < H.nmark && H.mark[i].pos < d; i++) {
        const Mark *m = &H.mark[i];
        if (m->h) {
            if (copy_over(r, m->h)) from = later(from, m->pos + 1), leave("a copy", m->pos, 0);
            continue;
        }
        uint64_t drew = i == r->pass ? r->drew : m->drew;
        if (drew < from) continue;   // targets bound and not drawn to are not written: the block's dispatches run with some
                                     // bound that share the depth's memory (a 1080p race, 02/01/2027)
        int k = i + 1;
        while (k < H.nmark && H.mark[k].h) k++;
        uint64_t end = k < H.nmark ? H.mark[k].pos : UINT64_MAX;
        int hit = tex_over(r, m->rt->depth);
        for (int c = 0; c < m->rt->n && c < 8 && !hit; c++) hit = tex_over(r, m->rt->color[c]);
        if (hit) from = later(from, end), leave("a target of the pass that ends there", end, 0);
    }
    for (int i = 0; i < H.nbound && H.bound[i].pos < d; i++)
        if (H.bound[i].hi && buf_over(r, H.bound[i].lo, H.bound[i].hi, OUT)) {
            uint64_t e = bound_end(r, H.bound, i, H.nbound);
            if (e > from) from = e, leave("bound until there", H.bound[i].pos, H.bound[i].lo);
        }
    for (int i = 0; i < H.nimg && H.img[i].pos < d; i++) {
        VkTexStorage s;
        if (!H.img[i].lo || !vk_texture_slot_storage(NVN_HANDLE_TEX(H.img[i].lo), &s)) continue;
        if (!buf_over(r, s.addr, s.addr + s.size, IN | OUT)) continue;
        uint64_t e = bound_end(r, H.img, i, H.nimg);
        if (e > from) from = e, leave("an image bound until there", H.img[i].pos, s.addr);
    }
    return from < d ? from : UINT64_MAX;
}

// r writes a waited page last: the run that empties the block at the frame's start gains the game nothing.
static int writes_last(const Run *r) {
    for (int p = 0; p < H.npage; p++) {
        uint64_t last = 0;
        for (int i = 0; i < H.nwr; i++)
            if (H.wr[i].lo < H.page[p] + PAGE && H.wr[i].hi > H.page[p]) last = later(last, H.wr[i].last);
        if (last >= r->h.first && last <= r->h.last) return 1;
    }
    return 0;
}

void vk_exec_hoist_end(void) {
    if (!H.on) return;
    for (int i = 0; i < H.n; i++) {
        Run *r = &H.run[i];
        leave("nothing in its way", 0, 0);
        r->from = writes_last(r) ? ready_at(r) : leave("the page is written again later", 0, 0);
        uint64_t ready = r->from;
        if (r->from != UINT64_MAX && r->from + MIN_GAIN > r->h.first) r->from = UINT64_MAX;
        static int said;
        if (rt_trace & RT_TRACE_PERF && (said < 24 || (H.c_sub < 3 && said < 400)))   // and a frame of each 600 submissions
            said++, rt_log("vk: hoist: ops %llu-%llu of %llu (callers %#llx, %#llx) write a page the game waits for: %s %llu; %s (op %llu, %#llx)",
                           (unsigned long long)r->h.first, (unsigned long long)r->h.last, (unsigned long long)H.pos,
                           (unsigned long long)((const p_dispatch *)nvn_op_payload(r->h.at.h))->caller, (unsigned long long)r->caller, r->from == UINT64_MAX ? "left there" : "ready from op",
                           ready == UINT64_MAX ? 0ull : (unsigned long long)ready, left, (unsigned long long)left_op, (unsigned long long)left_lo);
    }
    __atomic_store_n(&H.done, 1, __ATOMIC_RELEASE);
}

// The walk, at a target change at position pos where a chunk may begin: a run to put there, NULL none (left).
const VkExecHoist *vk_exec_hoist_due(uint64_t pos) {
    if (!H.on || !__atomic_load_n(&H.done, __ATOMIC_ACQUIRE)) return NULL;
    for (int i = 0; i < H.n; i++) {
        Run *r = &H.run[i];
        if (r->taken || r->from > pos || r->h.first <= pos) continue;
        r->to = pos - 2, r->taken = 1;   // (the op before pos counts in the part that ends at it: vk_exec_par.c send_ready)
        H.c_taken++, H.c_from += pos, H.c_first += r->h.first;
        static int said;
        if (rt_trace & RT_TRACE_PERF && said++ < 8)
            rt_log("vk: hoist: ops %llu-%llu go before op %llu", (unsigned long long)r->h.first, (unsigned long long)r->h.last,
                   (unsigned long long)pos);
        return &r->h;
    }
    return NULL;
}

// The walk's end: for the perf line, the runs that were known too late.
void vk_exec_hoist_count(void) {
    if (!H.on || !__atomic_load_n(&H.done, __ATOMIC_ACQUIRE)) return;
    for (int i = 0; i < H.n; i++) H.c_found++, H.c_late += !H.run[i].taken && H.run[i].from != UINT64_MAX;
}

int vk_exec_hoisted(uint64_t pos) {
    for (int i = 0; i < H.n && H.on; i++)
        if (H.run[i].taken && pos >= H.run[i].h.first && pos <= H.run[i].h.last) return 1;
    return 0;
}

uint64_t vk_exec_hoist_pos(uint64_t pos) {
    for (int i = 0; i < H.n && H.on; i++)
        if (H.run[i].taken && pos >= H.run[i].h.first && pos <= H.run[i].h.last) return H.run[i].to;
    return pos;
}
