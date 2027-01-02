// MKW_FENCE_LATE_READ (default 1, only read with MKW_FENCE_LATE; 0: at the fence; "ab"): with the game a frame ahead of
// the GPU, the textures it reads in place (wb_at_fence: the water's height maps, two 16x1 targets, the poses of
// instanced characters) are waited for when it reads them, not at the fence of the frame that renders them. The game
// reads them 6-12 ms after that fence (texr2, a 2-player race), and the second view's are rendered at 95 % of the
// submission, so waiting at the fence was waiting for the whole frame.
//
// At the fence their storage is made inaccessible (core/memory/memory_read.c). The first touch waits for the part of the
// submission that renders that texture, stores the copy made with it (vk_tex_wb.c) and goes on. Only a texture whose
// copy is recorded is left so: nothing here calls the driver from a fault. Any other, or one whose pages cannot be
// shut, is waited for at the fence with all of them, as before. Their list is under the texture lock.
#include <stdlib.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

#define WAITS_MAX 64
#define CHUNK (64u << 10)   // pages opened at once while a linear texture is stored: another game thread may read there
#define FAULT_NS 2000000000ull

typedef struct { Tex *e; uint64_t addr, size, seq, fence, part; uint32_t epoch; } Waited;
static Waited waited[WAITS_MAX];
static int nwaited;
static struct { uint64_t left, filled, unread, fence, ns, part_ns, got_ns, lock_ns, judge_ns, shut_ns; } cnt[2];   // by MKW_AB block; relaxed atomics

static int over(const Waited *w, uint64_t a, uint64_t n) {   // they share a page
    return (w->addr & ~0xfffull) < a + n && ((w->addr + w->size + 0xfff) & ~0xfffull) > a;
}

int tex_read_waits(const Tex *e, uint64_t seq) {
    for (int i = 0; i < nwaited; i++)
        if (waited[i].e == e && waited[i].seq == seq) return 1;
    return 0;
}

// The pages of [a, a+n) hold what they should: the other textures waited for on them are shut again, then the watches.
static void settle(uint64_t a, uint64_t n) {
    uint64_t lo = a & ~0xfffull, hi = (a + n + 0xfff) & ~0xfffull;
    mem_read_stored(a, n);
    for (int i = 0; i < nwaited; i++)
        if (over(&waited[i], lo, hi - lo)) mem_read_arm(waited[i].addr, waited[i].size);
}

static void forget(int i) {
    Waited w = waited[i];
    waited[i] = waited[--nwaited];
    mem_read_open(w.addr, w.size);
    settle(w.addr, w.size);
}

// Texture lock held: storage_texels of a whole level and layer, into storage that may be shut.
void tex_read_store(Tex *e, const Region *g, const NVNcopyRegion *r, uint8_t *buf) {
    uint64_t a = e->pub.addr, n = e->t.L.size;
    if (!mem_read_armed(a, n)) {
        storage_texels(&e->t, g, r, buf, 1);
        return;
    }
    size_t stride = g->nz == 1 && g->hb ? n / g->hb : n, rows = CHUNK / stride;
    if (!nvn_tex_is_linear(&e->t.d) || !rows) rows = g->hb;
    for (size_t y = 0; y < g->hb; y += rows) {
        Region part = *g;
        part.y0 += y, part.hb = g->hb - y < rows ? g->hb - y : rows;
        if (rows == g->hb) mem_read_open(a, n);
        else mem_read_open(a + y * stride, part.hb * stride);
        storage_texels(&e->t, &part, r, buf + y * g->row, 1);
    }
    mem_read_open(a, n);
    for (int i = nwaited - 1; i >= 0; i--)
        if (waited[i].e == e && waited[i].addr == a) waited[i] = waited[--nwaited];
    settle(a, n);
}

// A game thread touched a shut page at a. 1: it has its bytes, or the next touch gets them; 0: nothing to wait for there.
static int read_fault(uint64_t a) {
    if (tex_excl_depth || tex_shared_depth || tex_wb_inside()) return 0;
    uint64_t t0 = kern_now_ns(), p = a & ~0xfffull;
    Waited w = {0};
    lock();
    for (int i = 0; i < nwaited; i++)   // the oldest render first, where two share the page
        if (over(&waited[i], p, 0x1000) && (!w.e || waited[i].seq < w.seq)) w = waited[i];
    unlock();
    if (!w.e) return !mem_read_armed(p, 1);
    if (!(w.part ? vk_sync_part_wait_ns(w.part, FAULT_NS) : vk_sync_fence_wait(w.fence, FAULT_NS))) {
        static volatile int32_t n;
        log_limited(&n, "texture %#llx: its part %llu of submission %llu did not come in 2 s; the game reads its storage as it is",
                    (unsigned long long)w.addr, (unsigned long long)w.part, (unsigned long long)w.fence);
        return 0;
    }
    uint64_t t1 = kern_now_ns();
    tex_wb_enter();
    lock();
    uint64_t t2 = kern_now_ns();
    for (int i = 0; i < nwaited; i++) {
        if (waited[i].e != w.e || waited[i].seq != w.seq) continue;
        tex_wb_fill(w.e, w.addr, w.seq, w.epoch == mem_read_epoch());
        for (int k = 0; k < nwaited; k++)   // not stored (destroyed, rewritten): its pages are the game's again
            if (waited[k].e == w.e && waited[k].seq == w.seq) { forget(k); break; }
        __atomic_add_fetch(&cnt[rt_ab() != 0].filled, 1, __ATOMIC_RELAXED);
        break;
    }
    unlock();
    tex_wb_leave();
    int k = rt_ab() != 0;
    __atomic_add_fetch(&cnt[k].part_ns, t1 - t0, __ATOMIC_RELAXED);
    __atomic_add_fetch(&cnt[k].got_ns, t2 - t1, __ATOMIC_RELAXED);
    __atomic_add_fetch(&cnt[k].ns, kern_now_ns() - t0, __ATOMIC_RELAXED);
    return 1;
}

static int late_read(void) {
    static int mode = -1;
    if (mode < 0) {
        mode = rt_knob("FENCE_LATE_READ", "1");
        mem_read_hook(read_fault);
        rt_log("vk: with the game a frame ahead, the textures it reads in place are waited for %s%s (MKW_FENCE_LATE_READ)",
               mode ? "when it reads them" : "at the fence", mode == 2 ? " in the B blocks" : "");
    }
    return RT_KNOB_ON(mode);
}

static void count_log(void) {
    static uint64_t calls;
    if (++calls % 600) return;
    uint64_t loose = mem_read_loose();
    for (int k = 0; k < 2; k++) {
        uint64_t l = __atomic_exchange_n(&cnt[k].left, 0, __ATOMIC_RELAXED), f = __atomic_exchange_n(&cnt[k].filled, 0, __ATOMIC_RELAXED),
                 u = __atomic_exchange_n(&cnt[k].unread, 0, __ATOMIC_RELAXED), b = __atomic_exchange_n(&cnt[k].fence, 0, __ATOMIC_RELAXED),
                 t = __atomic_exchange_n(&cnt[k].ns, 0, __ATOMIC_RELAXED), w = __atomic_exchange_n(&cnt[k].part_ns, 0, __ATOMIC_RELAXED),
                 g = __atomic_exchange_n(&cnt[k].got_ns, 0, __ATOMIC_RELAXED);
        double at[3] = {(double)cnt[k].lock_ns, (double)cnt[k].judge_ns, (double)cnt[k].shut_ns}, per = 1e6 * (double)(l ? l : 1);
        cnt[k].lock_ns = cnt[k].judge_ns = cnt[k].shut_ns = 0;   // (texture lock)
        if (l + b)
            rt_log("vk: MKW_FENCE_LATE_READ%s: %llu textures left for when they are read, %llu read (%.3f ms each: %.3f for its part, %.3f for the "
                   "locks, the rest storing it), %llu not read by the next fence; %llu fences waited as before; %llu pages opened without their texels; "
                   "to leave each: locks %.3f ms, its storage looked at %.3f, its pages shut %.3f",
                   k ? " (B)" : "", (unsigned long long)l, (unsigned long long)f, f ? (double)t / 1e6 / (double)f : 0,
                   f ? (double)w / 1e6 / (double)f : 0, f ? (double)g / 1e6 / (double)f : 0,
                   (unsigned long long)u, (unsigned long long)b, (unsigned long long)loose, at[0] / per, at[1] / per, at[2] / per);
    }
}

// The game goes on with submission fence recorded and the GPU at it, and what was rendered up to done is stored. 1: what
// it reads of fence waits for its touch; 0: wait for it now (vk_texture_reads_wait), nothing is left shut.
// done is the value the caller stored up to, not the GPU's now: a render that ended between the two was neither stored nor
// left, and the game read the one before (a race: the camera's surroundings flipped for a frame every few seconds, and
// each flip started their particles again, 02/01/2027).
int vk_texture_reads_leave(uint64_t fence, uint64_t done) {
    if (!late_read()) return 0;
    int k = rt_ab() != 0, ok = 1, n = 0;
    Tex *want[WAITS_MAX];
    uint64_t t0 = kern_now_ns(), t1;
    tex_wb_enter();
    lock();
    cnt[k].lock_ns += (t1 = kern_now_ns()) - t0;
    plat_mutex_lock_shared(&owned_lock);
    for (int i = 0; ok && i < nowned; i++) {
        Tex *e = owned[i];
        uint64_t part;
        if (!e->gpu_dirty || e->gpu_fence > fence || e->gpu_fence <= done || !wb_at_fence(&e->t.d, e->t.L.size)) continue;
        ok = n < WAITS_MAX && tex_wb_copied(e, &part);
        if (ok) want[n++] = e;
    }
    plat_mutex_unlock_shared(&owned_lock);
    for (int i = nwaited - 1; i >= 0; i--) {
        int keep = 0;
        for (int j = 0; ok && j < n; j++) keep |= want[j] == waited[i].e && want[j]->gpu_seq == waited[i].seq;
        if (keep) continue;
        __atomic_add_fetch(&cnt[k].unread, 1, __ATOMIC_RELAXED);
        forget(i);
    }
    for (int i = 0; ok && i < n; i++) {
        Tex *e = want[i];
        if (tex_read_waits(e, e->gpu_seq)) continue;
        t0 = kern_now_ns();
        int rewritten = rewritten_since_gpu(e);
        cnt[k].judge_ns += (t1 = kern_now_ns()) - t0;
        if (rewritten) {
            e->gpu_dirty = 0;
            continue;
        }
        Waited w = {.e = e, .addr = e->pub.addr, .size = e->t.L.size, .seq = e->gpu_seq, .fence = e->gpu_fence, .epoch = mem_read_epoch()};
        tex_wb_copied(e, &w.part);
        waited[nwaited++] = w;   // before its pages are shut: a touch finds it
        ok = mem_read_arm(w.addr, w.size);
        cnt[k].shut_ns += kern_now_ns() - t1;
        __atomic_add_fetch(&cnt[k].left, 1, __ATOMIC_RELAXED);
    }
    while (!ok && nwaited) forget(nwaited - 1);
    if (!ok) __atomic_add_fetch(&cnt[k].fence, 1, __ATOMIC_RELAXED);
    count_log();
    unlock();
    tex_wb_leave();
    return ok;
}

void tex_read_shutdown(void) {   // texture lock held, before the copies go
    while (nwaited) forget(nwaited - 1);
}
