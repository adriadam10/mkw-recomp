// Texture prefetch (MKW_TEX_PREFETCH): a texture is made and uploaded on a thread of its own, before any draw samples it,
// so its first use finds the image ready. =bind, the default on an NVIDIA GPU with a compute queue to spare and a VRAM
// budget of PF_AHEAD_VRAM, starts at the bind the game records and is vk_tex_ahead.c, over tex_pf_make below. The rest of
// this comment is about =1 and =create, which start when the game registers the texture in a descriptor slot.
// MKW_TEX_PREFETCH=create (or 2) makes the image ahead but leaves the upload to the first use (make_fresh uploads an
// entry not yet uploaded): no staging, no GPU batches to pace — only vkCreateImage and the allocation leave the replay
// thread, which is the burst frame's cost where new textures stream in (the shape census of storm3, vk_tex_image.c:
// create 962 ms of which vkCreateImage and binds 943, uploads 130). The full mode's menu-burst cost (#899) was its
// uploads; the create mode has none.
//
// Why: the course flyover before a Grand Prix race stuttered on the replay thread, which made and uploaded each texture
// at the first draw that sampled it: two presents of ~78 ms (frame 1478/1479 of st2, 25/11/2026, RX 6700 XT, 1.8.0,
// 2560x1440), the replay 70 ms of which 45 in textures. MKW_TEX_TIMING split one such frame (lead1, frame 1482): 784
// first uploads, 174 MiB; creation 14.9 ms (the ASTC alpha scan 12.3), upload 32.0 ms (deswizzle 13.9, the GPU ASTC
// recording 13.9). 771 of those 784 had been registered more than a second before (and 718 of 747 at frame 1650): the
// game registers a course's textures as it loads, then the flyover reveals them.
//
// How, so that the replay thread never waits for this one:
// - The game thread queues the registered texture (vk_tex_prefetch_note: a copy, no lock but the queue's).
// - This thread takes the write-watch generation of its storage first (vk_mem_changed, which records every write seen
//   until then), then makes the image (create_tex) and uploads it (vk_tex_upload.c upload) on its own: its texture jobs
//   stay off the pool the replay uses (tex_par_solo_here), its staging is its own and the upload lock is taken only to
//   record the copy or the ASTC decode (tex_pf_thread). Nothing of it is visible to the replay until then.
// - Then, under the texture lock, the entry goes into the cache as entry_of would put it, with that generation as its
//   last check: a write to the storage after it is caught at the first use, which uploads again (make_fresh_snap). If
//   the replay made an entry at that address meanwhile, or anything else is there, this one is dropped (its image goes
//   once the batch that wrote it is done).
// - Queue order: every part the replay sends sends the open upload batch first (vk_sync.c), so a part that finds the
//   entry follows its upload on the queue.
// Not prefetched: storage the CPU cannot read or that is the GPU's (GPU pools, sparse), pitch-linear textures (render
// targets the CPU reads), buffers, textures over PF_MAX_BYTES, without a write watch (the hash check would differ),
// with MKW_ASTC=check or MKW_TEXPRE, and nothing that takes more VRAM past PF_VRAM_PCT of its budget: an image made here
// that no draw samples holds memory a first use would not have taken (tex_pf_room: past it, only gaps in the blocks).
// Nothing while a race runs (race_scene_on, pf_main): the grind contends into the game thread there; loads own the
// leads.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_api.h"
#include "nvn_tex.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

_Thread_local int tex_pf_thread, tex_pf_failed, tex_pf_gaps;

// MKW_TEX_PREFETCH's mode on a GPU of this vendor whose driver gives this process vram bytes of its memory at start, 0 not
// known (vk_device.c: PF_AHEAD needs a queue of its own). Unset, textures are made ahead only where that was seen to help:
// NVIDIA, from PF_AHEAD_VRAM up (RTX 3080 Ti, 27-28/12/2026: late race frames 17 -> 10 with 12 GB, 40 -> 13 with four cores,
// 22 -> 10 with a simulated 8 GB, 21 -> 15 with 6 GB; with 4 GB 21 -> 23 and the longest frame 54-63 ms, not 40-45). The
// limit is between the budgets those had at start, 3,328 MiB with 4 GB and 5,376 with 6 GB.
#define PF_AHEAD_VRAM (4608ull << 20)
int vk_tex_prefetch_mode(uint32_t vendor, uint64_t vram) {
    const char *v = cfg_get("MKW_TEX_PREFETCH");
    if (v && *v) {
        if (!strcmp(v, "create")) return PF_CREATE;
        if (!strcmp(v, "bind")) return PF_AHEAD;
        char *end;
        long n = strtol(v, &end, 10);
        if (!*end) return n == 2 ? PF_CREATE : n ? PF_REGISTERED : PF_OFF;
        rt_log("vk: MKW_TEX_PREFETCH=%s is not 0, 1, create or bind: the default is used", v);
    }
    if (vendor != 0x10de) return PF_OFF;
    if (vram >= PF_AHEAD_VRAM) return PF_AHEAD;
    rt_log("vk: textures are not made ahead of their first use: a VRAM budget of %llu MiB, under %llu (MKW_TEX_PREFETCH=bind "
           "turns it on)", (unsigned long long)(vram >> 20), PF_AHEAD_VRAM >> 20);
    return PF_OFF;
}

#define PF_QUEUE 65536                // registrations waiting; past it new ones are dropped (counted). A capture's
                                      // state registers ~43 000 at once (fly, 25/11/2026)
#define PF_SEEN 16384                 // keys already queued, direct-mapped: the game registers a texture again and again
// A texture is taken PF_DELAY_NS after its registration: the game may still be writing its storage (a load registers
// first), and the write-watch query that starts a prefetch protects the pages again, so each later write faults.
// Taken at once, the load's frame before the flyover went 48-51 -> 66-72 ms (pf*a/b, 25/11/2026) and 647 of 8302
// textures used were uploaded again. The lead is over a second for nearly all (lead1).
#define PF_DELAY_NS 300000000ull
#define PF_MAX_BYTES (32ull << 20)    // storage larger than this is left to its first use (one staging buffer each)
#define PF_VRAM_PCT 80
// Free space inside VRAM's blocks left to the draws' own textures (tex_pf_room). The course load's worst frame on an RTX
// 4050 Laptop 6 GB, second race change: 358 and 415 ms with nothing made past the limit, 187 and 146 with this. The
// price: up to 130 MiB of the draws' textures found no gap for a while and went to system memory (none before). With
// 512 MiB (1 run, before image_in_gaps asked again): 273 ms and 73 MiB.
#define PF_SPARE (300ull << 20)
// Pace: the uploads go on the queue the frames use, so a burst of them delays the frames behind it (pfl1, 25/11/2026:
// 1.26 GB made in the menus at once, then a 1265 ms frame). At most one batch of this thread's work is on the GPU: after
// PF_BATCH_TEXELS ASTC texels (decoded and re-encoded by compute) or PF_BATCH_BYTES of staging the batch is sent, and
// the next texture waits until it is done. A slower GPU gets the work slower; a fixed rate per wall time (2 M texels a
// frame, pfl2) left the course's textures waiting 32 s behind the menus'.
#define PF_BATCH_TEXELS (4ull << 20)
#define PF_BATCH_BYTES (32ull << 20)
// =create has no batches to pace against: a fixed breath after each image bounds the VMA and driver lock contention
// against the replay thread's own creates (unthrottled, a capture replay's 43k registrations ground beside its frames).
// ~5000 images/s: a storm track's wave of hundreds is made well inside its lead, a course load's thousands in seconds.
#define PF_CREATE_PACE_NS 200000ull

static struct {
    PlatOnce once;
    PlatMutex lock;
    PlatCond work;
    struct { tex_t t; uint64_t at; } *q;   // PF_QUEUE of them, made by pf_init; at: the registration's time
    uint32_t head, n;
    uint64_t seen[PF_SEEN];
    int on;                           // PF_*
    // statistics, atomic (=bind has several threads); read by the log line
    uint64_t queued, dropped, made, raced, skipped, failed, bytes, ns;
    uint64_t gaps;                      // of the made, in a gap of VRAM's blocks
    uint64_t skip_there, skip_mem, skip_vram, skip_watch, fail_create, fail_upload;
    uint64_t used, used_bytes, stale;   // first lookups by a draw (tex_lock); of them uploaded again
    uint64_t batch_texels, batch_bytes, batch_seq, paced_ns, batches;
    uint64_t race_paused_ms;            // this thread's, waiting out races (pf_main)
} PF = {PLAT_ONCE_INIT, .lock = PLAT_MUTEX_INIT, .work = PLAT_COND_INIT};

// A capture replay has no game heap: its guest memory is what the capture restored (cap_mem_restore), only ever added
// to while it runs, so the platform's test answers there
static int replay_mode;
void vk_tex_prefetch_replay(void) { replay_mode = 1; }

static int readable(uint64_t a, uint64_t n) { return replay_mode ? plat_mem_readable(a, n) : mem_guest_heap_readable(a, n); }

static uint64_t key_hash(const TexKey *k) {
    const uint8_t *p = (const uint8_t *)k;
    uint64_t h = 0xcbf29ce484222325ull;
    for (size_t i = 0; i < sizeof *k; i++) h = (h ^ p[i]) * 0x100000001b3ull;
    return h ? h : 1;
}

// Worth making here: storage of at most max bytes the CPU reads, a texture (no buffer, render target or sparse image).
int tex_pf_eligible(const tex_t *t, uint64_t max) {
    const nvn_texdesc *d = &t->d;
    int bw, bh;
    return t->mem && d->target != NVN_TEXTURE_TARGET_BUFFER && !(d->flags & NVN_TEXTURE_FLAGS_SPARSE) &&
           d->samples <= 1 && !nvn_tex_is_linear(d) && t->L.size && t->L.size <= max &&
           nvn_fmt_bpb(d->format, &bw, &bh) && !nvn_gpu_only((uintptr_t)t->mem) && tex_mirrored(t);
}

// VRAM's entry of b (the largest device-local heap), NULL when its budget is not known.
static const VmaBudget *vram_budget(VmaBudget b[VK_MAX_MEMORY_HEAPS]) {
    VkCtx *c = vk_ctx();
    vmaGetHeapBudgets(c->vma, b);
    uint32_t v = VK_MAX_MEMORY_HEAPS;
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++)
        if (c->mem_props.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT &&
            (v == VK_MAX_MEMORY_HEAPS || c->mem_props.memoryHeaps[h].size > c->mem_props.memoryHeaps[v].size))
            v = h;
    return v == VK_MAX_MEMORY_HEAPS || !b[v].budget ? NULL : &b[v];
}

// 1: VRAM is under PF_VRAM_PCT of its budget. 2: past it, but its blocks have more than PF_SPARE free beside this
// texture, which goes into one of their gaps or is left to its first use (tex_pf_gaps). 0: neither.
// The use counts whole blocks, and VMA keeps those a course leaves half empty: a 6 GB card stood at 4.6 GB from the
// first race on, over the limit, with 500-800 MiB free inside. size is the storage's here, a first sieve: image_in_gaps
// asks again with the image placed.
int tex_pf_room(uint64_t size) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    const VmaBudget *v = vram_budget(b);
    if (!v || v->usage < v->budget / 100 * PF_VRAM_PCT) return 1;
    const VmaStatistics *s = &v->statistics;
    return s->blockBytes >= s->allocationBytes + PF_SPARE + size ? 2 : 0;
}

// VRAM nearly full: what =bind makes takes only room already held (vk_tex_image.c), or waits in system memory
// (vk_tex_copyahead.c). Near the budget a new block makes Windows move others out: at a simulated 4 GB (p4-1..4,
// 27/12/2026) what was made ahead doubled VMA's blocks (120 -> 270) and the late race frames (13 -> 27 a run).
#define PF_TIGHT_PCT 90
int tex_pf_tight(void) {
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    const VmaBudget *v = vram_budget(b);
    return v && v->usage >= v->budget / 100 * PF_TIGHT_PCT;
}

// An entry at k's address already (made by the replay, or by an earlier registration).
static int present_at(const TexKey *k) {
    return nvn_hm_get(&by_key, k) || nvn_hm_get(&by_addr, &k->addr);
}

// Before a texture: the batch sent last is done on the GPU. After it: its work counted, and the batch sent once full.
static void pace_wait(void) {
    if (!PF.batch_seq) return;
    uint64_t t0 = plat_now_ns();
    while (!vk_upload_done(PF.batch_seq)) plat_sleep_ns(500000);
    PF.batch_seq = 0;
    PF.paced_ns += plat_now_ns() - t0;
}

static void pace_count(const tex_t *t, const TexVkFormat *f) {
    if (f->astc_bw) PF.batch_texels += (uint64_t)t->d.width * t->d.height * (t->d.depth ? t->d.depth : 1) * 4 / 3;
    PF.batch_bytes += t->L.size;
    if (PF.batch_texels < PF_BATCH_TEXELS && PF.batch_bytes < PF_BATCH_BYTES) return;
    PF.batch_seq = vk_upload_flush(0);
    PF.batch_texels = PF.batch_bytes = 0;
    PF.batches++;
}

#define PF_ADD(f, n) __atomic_add_fetch(&PF.f, (uint64_t)(n), __ATOMIC_RELAXED)
static void pf_log(void);

// e, made ahead with its storage as at write generation gen, goes in the tables; 0: another entry was there first.
static int pf_put(Tex *e, const TexKey *k, int create_only) {
    lock();
    const int put = !present_at(k);
    if (put) {
        e->pf = 1;
        e->pf_init = (uint8_t)create_only;
        e->seen = submit_epoch;   // not idle yet (evict_idle)
        // A lookup of this very submission is its first use: marked as checked in it (create_tex), it went past
        // tex_pf_first_use, and was drawn without waiting for the queue that made it (validation, va-3, 28/12/2026)
        e->checked = 0;
        e->next_at = NULL;
        nvn_hm_put(&by_addr, &k->addr, e);
        nvn_hm_put(&by_key, k, e);
        tex_gen_bump(k->addr);
        tex_same_note(e);
    }
    unlock();
    return put;
}

// t's image made, uploaded and put in the tables, on a prefetch thread; 1 when it is there. whole: a copy's source
// (vk_tex_copyahead.c), on the texture queue whatever its format. With PF_AHEAD the caller holds t's storage
// (mem_pin_read) and paces nothing: the frame that needs the texture is one to three away.
int tex_pf_make(const tex_t *t, int whole) {
    const int ahead = PF.on == PF_AHEAD, create_only = PF.on == PF_CREATE;
    TexKey k;
    make_key(t, &k);
    lock();
    int there = present_at(&k);
    unlock();
    // the storage's pages may be gone by now (a registered descriptor outlives its pool) or trapped: only the game's
    // heap, read without a fault (st-pf1: a freed region's deswizzle faulted at 0x55da60000 in a capture replay)
    int room = 1;   // =bind has a rule of its own near the budget (tex_pf_tight)
    int why = there ? 1 : ahead ? 0 : !readable(k.addr, t->L.size) ? 2 : !(room = tex_pf_room(t->L.size)) ? 3 : 0;
    if (why) {
        PF_ADD(skipped, 1);
        __atomic_add_fetch(why == 1 ? &PF.skip_there : why == 2 ? &PF.skip_mem : &PF.skip_vram, 1, __ATOMIC_RELAXED);
        return there;
    }
    TexVkFormat f;
    if (!tex_vk_format(t->d.format, &f)) {
        PF_ADD(failed, 1), PF_ADD(fail_create, 1);
        return 0;
    }
    const int pace = !ahead && !create_only;   // =create: no staging and no GPU batches, no write watch needed either
    if (pace) {
        pace_wait();
        if (!(room = tex_pf_room(t->L.size))) {   // the draws took VRAM during the wait
            PF_ADD(skipped, 1), PF_ADD(skip_vram, 1);
            return 0;
        }
    }
    uint64_t t0 = plat_now_ns();
    uint32_t gen = 0;
    if (!create_only && vk_mem_changed(k.addr, t->L.size, 0, &gen) < 0) {   // no write watch: the first use decides by hash
        PF_ADD(skipped, 1), PF_ADD(skip_watch, 1);
        return 0;
    }
    tex_pf_failed = 0;
    // The conversion is what weighs on the graphics queue; a compute queue copies no depth
    const int queue = ahead && (f.astc_bw ? vk_astc_gpu() : whole && !f.depth && !f.stencil);
    if (queue) vk_upq_enter();
    // created ahead only: the first barrier too is left to the first use (tex_pf_init_first), so this thread records
    // nothing and never takes the upload lock — per-image begin/end against the replay's uploads slowed a capture
    // replay 1.9 -> 11.7 s (storm3, 01/12/2026)
    tex_pf_gaps = room == 2;
    Tex *e = create_tex(t, &k, create_only);
    tex_pf_gaps = 0;
    if (pace) pace_count(t, &f);
    if (!e) {
        if (queue) vk_upq_leave();
        if (room == 2) PF_ADD(skipped, 1), PF_ADD(skip_vram, 1);   // no gap its size, or it took the spare
        else PF_ADD(failed, 1), PF_ADD(fail_create, 1);
        return 0;
    }
    e->t = *t;
    e->wgen = gen;   // what tex_keep_read asks from
    if (!create_only && e->pub.mirrored && !e->pub.gpu_owned) upload_first(e);
    if (queue) e->upq = vk_upq_last(), vk_upq_leave(), vk_upq_flush(1);
    // created ahead only: the first use uploads it (make_fresh: an entry not yet uploaded), from the storage as it is then
    int keep = !tex_pf_failed && (create_only || e->uploaded);
    if (keep && pf_put(e, &k, create_only)) e = NULL;
    if (create_only) plat_sleep_ns(PF_CREATE_PACE_NS);
    if (e) {   // the replay was first, or the upload failed: nothing named it but the upload batch
        if (keep) PF_ADD(raced, 1);
        else PF_ADD(failed, 1), PF_ADD(fail_upload, 1);
        static volatile int32_t n_fail_log;
        if (!keep)
            log_limited(&n_fail_log, "texture prefetch: %#llx %ux%u fmt %#x levels %u: not uploaded (staging %s, "
                        "mirrored %d, gpu_owned %d, uploaded %d)", (unsigned long long)k.addr, t->d.width, t->d.height,
                        t->d.format, e->pub.levels, tex_pf_failed ? "failed" : "made", e->pub.mirrored,
                        e->pub.gpu_owned, e->uploaded);
        tex_twin_destroy(e);
        vk_defer_image(e->pub.image, e->alloc);
        free(e->gpu_base);
        free(e);
        return keep;
    }
    if (room == 2) PF_ADD(gaps, 1);
    PF_ADD(bytes, t->L.size), PF_ADD(ns, plat_now_ns() - t0);
    if (PF_ADD(made, 1) % 1024 == 0 && ahead) pf_log();
    return 1;
}
static void prefetch_one(const tex_t *t) { tex_pf_make(t, 0); }

// Under tex_lock, before anything records GPU work on an entry made ahead without its first barrier
// (MKW_TEX_PREFETCH=create): the barrier goes on the replay's open upload batch, before that work.
void tex_pf_init_first(Tex *e) {
    if (!e->pf_init) return;
    e->pf_init = 0;
    init_image(e, vk_upload_begin());
    vk_upload_end();
}

// Under tex_lock: the replay's first lookup of a prefetched entry; uploaded again there when its storage changed since
void tex_pf_first_use(Tex *e, uint32_t uploads_before) {
    tex_pf_init_first(e);   // a lookup for a copy records it next, with no make_fresh before it
    e->pf = 0;
    vk_upq_need(e->upq);
    PF_ADD(used, 1), PF_ADD(used_bytes, e->t.L.size);
    if (e->n_up != uploads_before) PF_ADD(stale, 1);
}

static void pf_log(void) {
    rt_log("vk: texture prefetch: %llu made (%.1f MiB, %.0f ms on its thread; %llu in gaps near the VRAM budget), %llu made by a first use first, %llu failed "
           "(%llu image, %llu upload), %llu skipped (%llu made already, %llu storage not the heap's, %llu VRAM, %llu no "
           "write watch), %llu queued, %llu dropped (queue full); first used by a draw %llu (%.1f MiB), %llu of them "
           "uploaded %s; %llu batches, %.0f ms waiting for them; %.0f s paused during races", (unsigned long long)PF.made, PF.bytes / 1048576.0, PF.ns / 1e6, (unsigned long long)PF.gaps,
           (unsigned long long)PF.raced, (unsigned long long)PF.failed, (unsigned long long)PF.fail_create,
           (unsigned long long)PF.fail_upload, (unsigned long long)PF.skipped, (unsigned long long)PF.skip_there,
           (unsigned long long)PF.skip_mem, (unsigned long long)PF.skip_vram, (unsigned long long)PF.skip_watch,
           (unsigned long long)PF.queued, (unsigned long long)PF.dropped, (unsigned long long)PF.used,
           PF.used_bytes / 1048576.0, (unsigned long long)PF.stale, PF.on == PF_CREATE ? "there (=create: by the first use)" : "again",
           (unsigned long long)PF.batches, PF.paced_ns / 1e6, PF.race_paused_ms / 1000.0);
}

static void pf_main(void *arg) {
    (void)arg;
    plat_thread_background();   // off the frame's fast cores, as the texture workers
    tex_pf_thread = 1;
    tex_par_solo_here();
    uint64_t logged = 0, logged_used = 0;
    for (;;) {
        plat_mutex_lock(&PF.lock);
        while (!PF.n) {
            // once a burst is done, and every 10 s while the draws use what was made
            uint64_t done = PF.made + PF.raced + PF.failed + PF.skipped, used = __atomic_load_n(&PF.used, __ATOMIC_RELAXED);
            if (done >= logged + 64 || (used != logged_used && done != 0)) {
                logged = done, logged_used = used;
                pf_log();
            }
            plat_cond_wait_ms(&PF.work, &PF.lock, 10000);
        }
        // Paused while a race runs: the grind contended into the 4-player game thread (its own frame
        // measure p50 36.0 -> 30.8 ms with the prefetch off, w4p 01/12/2026) and saturated the VRAM
        // gate. The measured leads are at loads, out of races, where the grind is free; mid-race
        // streaming falls back to first-use creates, which the released pool's recycler then serves
        // (MKW_TEX_RECYCLE). The queue keeps filling meanwhile (seen-deduplicated, drops counted).
        if (race_scene_on()) {
            plat_mutex_unlock(&PF.lock);
            PF.race_paused_ms += 250;
            plat_sleep_ns(250000000ull);
            continue;
        }
        uint64_t now = plat_now_ns(), due = PF.q[PF.head].at + PF_DELAY_NS;
        if (now < due) {   // in registration order: the head is the oldest
            plat_mutex_unlock(&PF.lock);
            plat_sleep_ns(due - now);
            continue;
        }
        tex_t t = PF.q[PF.head].t;
        PF.head = (PF.head + 1) % PF_QUEUE, PF.n--;
        plat_mutex_unlock(&PF.lock);
        prefetch_one(&t);
    }
}

static void pf_init(void *arg) {
    (void)arg;
    PF.on = vk_ctx()->tex_prefetch;
    if (PF.on && PF.on != PF_CREATE && (vk_astc_mode() == VK_ASTC_CHECK || vk_texpre_on())) {
        rt_log("vk: texture prefetch off: MKW_ASTC=check and MKW_TEXPRE upload on the replay thread only");
        PF.on = PF_OFF;   // =create stays: it uploads nothing, the first use uploads on the replay thread as those need
    }
    if (PF.on == PF_AHEAD && !tex_ahead_start()) PF.on = PF_OFF;
    if (PF.on == PF_OFF || PF.on == PF_AHEAD) return;
    if (!(PF.q = malloc(sizeof *PF.q * PF_QUEUE)) || !plat_thread_new(pf_main, NULL, "vk tex prefetch")) {
        rt_log("vk: texture prefetch off: its queue or thread could not be made");
        PF.on = PF_OFF;
        return;
    }
    rt_log(PF.on == PF_CREATE ? "vk: texture prefetch on (MKW_TEX_PREFETCH=create): registered textures are made ahead of "
                                "their first use, which uploads them"
                              : "vk: texture prefetch on (MKW_TEX_PREFETCH=1): registered textures are made and uploaded "
                                "ahead of their first use");
}

// The game thread, at each texture registration (vk_backend.c): queued once per key.
void vk_tex_prefetch_note(const tex_t *t) {
    plat_once(&PF.once, pf_init, NULL);
    if (PF.on == PF_OFF || PF.on == PF_AHEAD || !t || !tex_pf_eligible(t, PF_MAX_BYTES)) return;
    TexKey k;
    make_key(t, &k);
    uint64_t h = key_hash(&k);
    uint64_t *slot = &PF.seen[h % PF_SEEN];
    if (__atomic_load_n(slot, __ATOMIC_RELAXED) == h) return;
    __atomic_store_n(slot, h, __ATOMIC_RELAXED);
    plat_mutex_lock(&PF.lock);
    if (PF.n == PF_QUEUE) {
        PF.dropped++;
    } else {
        PF.q[(PF.head + PF.n) % PF_QUEUE].t = *t;
        PF.q[(PF.head + PF.n) % PF_QUEUE].at = plat_now_ns();
        PF.n++, PF.queued++;
        plat_cond_signal(&PF.work);
    }
    plat_mutex_unlock(&PF.lock);
}
