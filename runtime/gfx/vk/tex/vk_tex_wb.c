// CPU reads of GPU-written storage: mirrored textures the GPU rendered into, written back to their storage when the
// CPU reads it (an invalidate, a memcpy, ReadTexels) or waits for their fence (the small ones). From vk_tex_texel.c.
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "nvn_tex.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

// ---------------------------------------------------------------- CPU reads of GPU-written storage
// A mirrored texture the GPU rendered into holds its texels in its image only; its storage keeps what the CPU last put
// there. The game may still read that storage with the CPU: TotK moves its generated grass maps between pools with
// memcpy once the GPU is done, and the copy then carried zeros. Such a read writes the image back first.
//
// The images are read without the texture lock: every region's copy goes into the upload batch under it, the GPU is
// waited for once without it, and the rows go to storage under it again. Holding it through the wait (one per level
// and layer) stopped the replay's chunk threads, which look textures up under it: with the game a frame ahead
// (MKW_FENCE_AHEAD), the write-back of the small targets at each fence wait (44 a second, 2-player race) held it while
// they slept 228 ms a second on it, and they spent 24 ms a frame off the CPU in their recording (sim2-lock-ahead,
// sim2-ctr2). A hit destroyed meanwhile (no longer listed) or rewritten by the CPU is left alone. One the replay
// recorded a render into meanwhile (its gpu_seq moved) still gets the bytes read, which the CPU waited for, and stays
// dirty for that newer render, as when it was recorded after the write-back. All are checked before any is written, as each write
// is itself a CPU write to storage another hit may share. A hit stays GPU-dirty until its rows are in storage, so a
// CPU read meanwhile (vk_texture_cpu_stale, vk_texture_write_back) still sees it; wb_lock (before the texture lock)
// keeps write-backs one at a time, as the texture lock did, and the recording never takes it.
static PlatMutex wb_lock = PLAT_MUTEX_INIT;
static _Thread_local int wb_mine;
void tex_wb_enter(void) { plat_mutex_lock(&wb_lock), wb_mine = 1; }
void tex_wb_leave(void) { wb_mine = 0, plat_mutex_unlock(&wb_lock); }
int tex_wb_inside(void) { return wb_mine; }

typedef struct {
    Tex *e;
    uint64_t addr, seq;   // to know e is still listed, and whether a render was recorded into it since
    Region g;
    NVNcopyRegion r;
    TexRead rd;
    int ok;
} WbRead;

static int still_listed(const Tex *e, uint64_t addr) {
    for (int i = owned_lower(addr); i < nowned && owned[i]->pub.addr == addr; i++)
        if (owned[i] == e) return 1;
    return 0;
}

static WbRead *read_slot(WbRead **rs, int n, int *cap) {
    if (n == *cap && !(*rs = realloc(*rs, sizeof **rs * (size_t)(*cap = *cap ? 2 * *cap : 16))))
        rt_fatal("vk: out of memory for a texture write-back");
    return &(*rs)[n];
}

// Texture lock held: a copy of every level and layer of e into staging, recorded into cb (VK_NULL_HANDLE: the open
// upload batch) and added to rs[*n].
static void record_reads(Tex *e, VkCommandBuffer cb, WbRead **rs, int *n, int *cap) {
    const nvn_texdesc *d = &e->t.d;
    int first = *n;
    int linear = nvn_tex_is_linear(d), is3d = d->target == NVN_TEXTURE_TARGET_3D;
    uint32_t levels = linear ? 1 : e->pub.levels, layers = linear || is3d ? 1 : e->pub.layers;
    for (uint32_t lv = 0; lv < levels; lv++)
        for (uint32_t ly = 0; ly < layers; ly++) {
            uint32_t nl = lv + e->pub.drop;   // the NVN level of image level lv
            view_t v = {.set_levels = 1, .set_layers = 1, .base_level = (uint8_t)nl, .min_layer = (uint16_t)ly};
            WbRead *w = read_slot(rs, *n, cap);
            *w = (WbRead){.e = e, .addr = e->pub.addr, .seq = e->gpu_seq};
            w->r = (NVNcopyRegion){.width = (int)mip(d->width, nl),
                                   .height = d->target == 0 || d->target == 3 ? 1 : (int)mip(d->height, nl),
                                   .depth = is3d ? (int)mip(d->depth, nl) : 1};
            if (!region_of(&e->t, &v, &w->r, 0, 0, &w->g)) continue;
            if (!cb) {
                if (image_read_record(e, &w->g, &w->r, &w->rd)) ++*n;
            } else if (image_read_prepare(e, &w->g, &w->r, &w->rd, 1)) ++*n;
            else {
                // No command yet refers to these buffers. Give them all back and let the fence read the whole image.
                while (*n > first) {
                    WbRead *unused = &(*rs)[--*n];
                    image_read_rows(&unused->g, &unused->rd, NULL);
                }
                return;
            }
        }
    if (cb) for (int i = first; i < *n; i++) {
        WbRead *w = &(*rs)[i];
        image_read_record_in(cb, e, &w->g, &w->r, &w->rd);
    }
}

// MKW_TEX_WB_PRE (default 1; 0: as before; "ab"; "check": 1, and every byte compared with a copy made as before): the
// copies of what goes back at the fence (wb_at_fence) are recorded at the end of the submission that rendered it, not
// after the fence. There the game's main thread, on the race frame's critical path, recorded them into an upload batch
// of its own, submitted it and waited for the GPU once more: 0.15-0.35 ms of every frame of a 24-kart Grand Prix (three
// textures of bone transforms per animation, #72), and with the game released before the GPU is idle that batch would
// queue behind the next submission's work. What the CPU gets are the bytes at the submission's end, as on the console;
// a texture rendered into again since (its gpu_seq moved) does not use its copy. All under the texture lock.
#define PRE_MAX 128
// cut: recorded at a fence cut; part: at the end of that part of its submission (vk_texture_wb_part), 0 otherwise
typedef struct { Tex *e; uint64_t addr, seq, fence; WbRead *rs; int n, cut; uint64_t part; } Pre;
static Pre pre[PRE_MAX];
static int npre, pre_mode = -1, pre_check;
static uint64_t pre_used, pre_late, pre_unused, pre_cmp, pre_diff;

static void pre_init(void) {
    const char *v = cfg_get("MKW_TEX_WB_PRE");
    pre_check = v && !strcmp(v, "check");
    pre_mode = pre_check ? 1 : rt_knob("TEX_WB_PRE", "1");
    rt_log("vk: the copies of textures the CPU reads at the fence are recorded %s%s (MKW_TEX_WB_PRE)",
           pre_mode ? "with their submission" : "after it", pre_mode == 2 ? " in the B blocks" : pre_check ? ", checked" : "");
}

static void pre_drop(int i) {   // its fence is done: no GPU work writes the staging
    for (int k = 0; k < pre[i].n; k++) image_read_rows(&pre[i].rs[k].g, &pre[i].rs[k].rd, NULL);
    free(pre[i].rs);
    pre[i] = pre[--npre];
}

// No following submission to retire the last unused copies. The device is idle at vk_texture_shutdown.
void tex_wb_shutdown(void) {
    tex_read_shutdown();
    while (npre) pre_drop(npre - 1);
    pre_mode = -1, pre_check = 0;
    pre_used = pre_late = pre_unused = pre_cmp = pre_diff = 0;
}

static const Pre *pre_of(const Tex *e) {   // the copy of e's newest render, or NULL
    for (int i = 0; i < npre; i++)
        if (pre[i].e == e && pre[i].addr == e->pub.addr && pre[i].seq == e->gpu_seq) return &pre[i];
    return NULL;
}

static int pre_wanted(const Tex *e, uint64_t fence, uint64_t ops) {
    return e->gpu_dirty && e->gpu_fence == fence && e->gpu_pos <= ops && wb_at_fence(&e->t.d, e->t.L.size) && !pre_of(e);
}

// MKW_FENCE_LATE: the game goes on with the GPU still at the submission it waited for, and reads these textures then.
// Their copies go with the part of the submission that holds their last render so far (its first ops operations, value
// part), so the game waits for that part alone (vk_texture_reads_wait). A later render of one in the same submission
// moves its gpu_seq and leaves that copy unused. cb VK_NULL_HANDLE: only whether there is any; else how many.
int vk_texture_wb_part(VkCommandBuffer cb, uint64_t fence, uint64_t ops, uint64_t part) {
    if (!vk_texture_small_dirty()) return 0;
    lock();
    if (pre_mode < 0) pre_init();
    int k = 0;
    plat_mutex_lock_shared(&owned_lock);
    for (int i = 0; RT_KNOB_ON(pre_mode) && i < nowned && npre < PRE_MAX && (cb || !k); i++) {
        Tex *e = owned[i];
        if (!pre_wanted(e, fence, ops)) continue;
        Pre p = {.e = e, .addr = e->pub.addr, .seq = e->gpu_seq, .fence = fence, .part = part};
        int cap = 0;
        if (cb) record_reads(e, cb, &p.rs, &p.n, &cap);
        if (p.n) pre[npre++] = p;
        else free(p.rs);
        k += !cb || p.n;
    }
    plat_mutex_unlock_shared(&owned_lock);
    unlock();
    return k;
}

// The command buffer with part's copies never reaches the GPU.
void vk_texture_wb_part_lost(uint64_t part) {
    lock();
    for (int i = npre - 1; i >= 0; i--)
        if (pre[i].part == part) pre_drop(i);
    unlock();
}

// The game waited for submission fence with the GPU still at it (the replay has recorded it all): until the textures it
// reads at a fence have their texels. 0: nothing to wait for; 1: for the parts with their copies; 2: for the submission.
int vk_texture_reads_wait(uint64_t fence) {
    if (!vk_texture_small_dirty()) return 0;
    uint64_t part = 0, whole = 0, done = vk_sync_fence_done();
    lock();
    plat_mutex_lock_shared(&owned_lock);
    for (int i = 0; i < nowned; i++) {
        const Tex *e = owned[i];
        if (!e->gpu_dirty || e->gpu_fence > fence || e->gpu_fence <= done || !wb_at_fence(&e->t.d, e->t.L.size)) continue;
        const Pre *p = pre_of(e);
        if (!p || !p->part) whole = e->gpu_fence > whole ? e->gpu_fence : whole;
        else if (p->part > part) part = p->part;
    }
    plat_mutex_unlock_shared(&owned_lock);
    unlock();
    if (whole) vk_sync_fence_wait(whole, UINT64_MAX);
    if (part && !vk_sync_part_wait_ns(part, UINT64_MAX)) rt_fatal("vk: waiting for a part of submission %llu failed", (unsigned long long)fence);
    return whole ? 2 : part != 0;
}

// The replay's thread, after the last barrier of submission fence (vk_exec_record), and before that where the game's
// fence would be cut off from the rest of it (cut_ok). Clear *cut_ok when the game needs a copy that is missing.
// Earlier commands still count toward the full submission. A render already copied is not copied again.
int vk_texture_wb_prerecord(VkCommandBuffer cb, uint64_t fence, int *cut_ok) {
    int rec = 0;
    lock();   // pre_take on the CPU also changes npre
    if (pre_mode < 0) pre_init();
    int on = RT_KNOB_ON(pre_mode);
    if (cut_ok && !on && vk_texture_small_dirty()) *cut_ok = 0;
    if (!npre && (!on || !vk_texture_small_dirty())) { unlock(); return 0; }
    uint64_t done = vk_sync_fence_done();
    for (int i = npre - 1; i >= 0; i--)   // copies nobody took and nobody can any more
        if (pre[i].fence <= done && (!still_listed(pre[i].e, pre[i].addr) || pre[i].e->gpu_seq != pre[i].seq || !pre[i].e->gpu_dirty) &&
            !tex_read_waits(pre[i].e, pre[i].seq))
            pre_drop(i), pre_unused++;
    if (on) {
        plat_mutex_lock_shared(&owned_lock);
        for (int i = 0; i < nowned; i++) {
            Tex *e = owned[i];
            if (!pre_wanted(e, fence, UINT64_MAX)) continue;
            if (npre == PRE_MAX) {
                if (cut_ok) *cut_ok = 0;
                break;
            }
            if (vk_hold_on) vk_hold_reads(e->pub.addr, fence, e->gpu_pos);
            Pre p = {.e = e, .addr = e->pub.addr, .seq = e->gpu_seq, .fence = fence, .cut = cut_ok != NULL};
            int cap = 0;
            record_reads(e, cb, &p.rs, &p.n, &cap);
            if (p.n) pre[npre++] = p, rec += 3 * p.n;
            else {
                free(p.rs);   // unsupported format or no staging
                if (cut_ok) *cut_ok = 0;
            }
        }
        plat_mutex_unlock_shared(&owned_lock);
    }
    unlock();
    return rec;
}

// Texture lock held: the copy recorded with e's newest render, if the GPU made it; its reads move to rs. done: the
// submissions the GPU finished; game: those it finished up to their cut, which holds the copies recorded there only.
static int pre_take(Tex *e, uint64_t done, uint64_t game, WbRead **rs, int *n, int *cap) {
    for (int i = 0; i < npre; i++) {
        if (pre[i].e != e || pre[i].addr != e->pub.addr || pre[i].seq != e->gpu_seq) continue;
        if (pre[i].fence > (pre[i].cut ? game : done) && (!pre[i].part || pre[i].part > vk_sync_part_done())) continue;
        for (int k = 0; k < pre[i].n; k++, ++*n) *read_slot(rs, *n, cap) = pre[i].rs[k];
        free(pre[i].rs);
        pre[i] = pre[--npre];
        return 1;
    }
    return 0;
}

// MKW_TEX_WB_PRE=check: the rows of w (buf) against a copy of the image made now, unless it was rendered into since.
static void pre_compare(WbRead *w, const uint8_t *buf) {
    TexRead rd;
    if (!image_read_record(w->e, &w->g, &w->r, &rd)) return;
    uint8_t *now = malloc(w->g.img * (size_t)w->g.nz);
    if (!now) rt_fatal("vk: out of memory for a texture write-back");
    vk_upload_flush(1);
    image_read_rows(&w->g, &rd, now);
    if (w->e->gpu_seq == w->seq) {
        pre_cmp++;
        if (memcmp(now, buf, w->g.img * (size_t)w->g.nz) && ++pre_diff <= 20)
            rt_log("vk: MKW_TEX_WB_PRE=check: texture %#llx: its submission's copy differs from one made after it",
                   (unsigned long long)w->addr);
    }
    free(now);
}

// hit: oldest render first. Called holding the texture lock once (lock()), which it leaves and takes again if a copy
// has to be made now.
static void write_back_hits(Tex **hit, int k) {
    WbRead *rs = NULL;
    int n = 0, cap = 0, now = 0, taken = 0;
    uint64_t done = npre ? vk_sync_fence_done() : 0, game = npre ? vk_sync_game_done() : 0;
    for (int i = 0; i < k; i++) {
        Tex *e = hit[i];
        int n0 = n;
        if (npre && pre_take(e, done, game, &rs, &n, &cap)) {
            taken += n - n0, pre_used++;
            continue;
        }
        record_reads(e, VK_NULL_HANDLE, &rs, &n, &cap);
        if (n == n0) e->gpu_dirty = 0;   // nothing of it can be read back (ASTC, packed depth-stencil)
        else now += n - n0, pre_late++;
    }
    if (!n) {
        free(rs);
        return;
    }
    if (now) {
        unlock();
        vk_upload_flush(1);
        lock();
    }
    for (int i = 0; i < n; i++) {   // all checked first: the writes below are CPU writes to the storage
        WbRead *w = &rs[i];
        if (!still_listed(w->e, w->addr)) continue;   // destroyed meanwhile
        w->ok = !rewritten_since_gpu(w->e);
        if (w->e->gpu_seq == w->seq) w->e->gpu_dirty = 0;   // else a newer render, recorded meanwhile, goes back later
    }
    for (int i = 0; i < n; i++) {
        WbRead *w = &rs[i];
        uint8_t *buf = w->ok ? malloc(w->g.img * (size_t)w->g.nz) : NULL;
        if (w->ok && !buf) rt_fatal("vk: out of memory for a texture write-back");
        image_read_rows(&w->g, &w->rd, buf);
        if (buf && pre_check && taken && !now) pre_compare(w, buf);
        if (buf) tex_read_store(w->e, &w->g, &w->r, buf), free(buf);
    }
    // A newer render recorded meanwhile: the rows just written are no CPU write after it (none was, w->ok), or it would
    // be dropped for them.
    for (int i = 0; i < n; i++)
        if (rs[i].ok && rs[i].e->gpu_dirty) storage_rewritten(rs[i].e, 0, &rs[i].e->gpu_gen), gpu_base_note(rs[i].e);
    free(rs);
    static uint64_t calls;
    if ((rt_trace & RT_TRACE_PERF || pre_check) && ++calls % 1200 == 0) {
        rt_log("vk: textures written back at a fence: %llu copied with their submission, %llu after it, %llu copies unused%s",
               (unsigned long long)pre_used, (unsigned long long)pre_late, (unsigned long long)pre_unused,
               pre_check ? "" : " (MKW_TEX_WB_PRE)");
        if (pre_check) rt_log("vk: MKW_TEX_WB_PRE=check: %llu regions compared, %llu differ", (unsigned long long)pre_cmp,
                              (unsigned long long)pre_diff);
    }
}

// vk_tex_read.c, texture lock held: whether e's newest render has its copy, and the part with it (0: its submission).
int tex_wb_copied(const Tex *e, uint64_t *part) {
    const Pre *p = pre_of(e);
    if (p) *part = p->part;
    return p != NULL;
}

// wb_lock and the texture lock held, the GPU past that copy: render seq of e goes to its storage from it, also when a
// newer one was recorded since. judged: nothing wrote the storage since it was last looked at. 0: no such copy.
int tex_wb_fill(Tex *e, uint64_t addr, uint64_t seq, int judged) {
    int i = 0;
    while (i < npre && !(pre[i].e == e && pre[i].addr == addr && pre[i].seq == seq)) i++;
    if (i == npre) return 0;
    Pre p = pre[i];
    pre[i] = pre[--npre];
    int ok = still_listed(e, addr) && e->gpu_dirty && (judged || !rewritten_since_gpu(e));
    for (int k = 0; k < p.n; k++) {
        WbRead *w = &p.rs[k];
        uint8_t *buf = ok ? malloc(w->g.img * (size_t)w->g.nz) : NULL;
        if (ok && !buf) rt_fatal("vk: out of memory for a texture write-back");
        image_read_rows(&w->g, &w->rd, buf);
        if (buf) tex_read_store(e, &w->g, &w->r, buf), free(buf);
    }
    free(p.rs);
    pre_used++;
    if (still_listed(e, addr) && e->gpu_seq == seq) e->gpu_dirty = 0;
    else if (ok) storage_rewritten(e, 0, &e->gpu_gen), gpu_base_note(e);   // as in write_back_hits
    return 1;
}

// Mirrored textures overlapping [addr, addr+size) that the GPU wrote since their last write-back.
static int owned_dirty(uint64_t addr, uint64_t size, Tex **hit) {
    int n = 0;
    for (int i = owned_lower(addr > max_owned ? addr - max_owned : 0); i < nowned && owned[i]->pub.addr < addr + size; i++) {
        Tex *e = owned[i];
        if (__atomic_load_n(&e->gpu_dirty, __ATOMIC_RELAXED) && e->pub.addr + e->t.L.size > addr) {
            if (!hit) return 1;
            hit[n++] = e;
        }
    }
    return n;
}

size_t vk_texture_texel_span(const tex_t *t, const view_t *v, const NVNcopyRegion *r, uint64_t row, uint64_t img) {
    Region g;
    if (!region_of(t, v, r, row, img, &g)) return 0;
    return (size_t)(g.nz - 1) * g.img + (g.hb - 1) * g.row + g.wb;
}

int vk_texture_cpu_stale(uint64_t addr, uint64_t size) {
    if (!size || !__atomic_load_n(&nowned, __ATOMIC_ACQUIRE)) return 0;
    plat_mutex_lock_shared(&owned_lock);
    int dirty = owned_dirty(addr, size, NULL);
    plat_mutex_unlock_shared(&owned_lock);
    return dirty;
}

// The newest submission recorded to write a GPU-written mirrored texture overlapping [addr, addr+size); 0: none.
uint64_t vk_texture_dirty_fence(uint64_t addr, uint64_t size) {
    if (!size || !__atomic_load_n(&nowned, __ATOMIC_ACQUIRE)) return 0;
    lock();
    uint64_t f = 0;
    for (int i = owned_lower(addr > max_owned ? addr - max_owned : 0); i < nowned && owned[i]->pub.addr < addr + size; i++) {
        const Tex *e = owned[i];
        if (!e->gpu_dirty || e->pub.addr + e->t.L.size <= addr) continue;
        if (e->gpu_fence > f) f = e->gpu_fence;
        if (e->wr_fence > f) f = e->wr_fence;
    }
    unlock();
    return f;
}

// The image is the newest content only while nothing wrote the storage since the GPU render: TotK finalizes grass maps,
// reuses their storage for new data and memcpys that data on, and writing the old image back first handed the copy
// a stale map or stale resource bytes (wrong textures in the distance). Every hit is checked before any is written
// back, since a write-back is itself a CPU write to storage another hit may share; the hits then go back oldest render
// first, so where two descriptors share storage the newer render wins.
void vk_texture_write_back(uint64_t addr, uint64_t size) {
    tex_wb_enter();
    lock();
    Tex **hit = malloc(sizeof *hit * (size_t)(nowned + 1));
    if (!hit) rt_fatal("vk: out of memory for a texture write-back");
    int n = owned_dirty(addr, size, hit), k = 0;   // owned[] cannot change while tex_lock is held
    for (int i = 0; i < n; i++) {
        if (rewritten_since_gpu(hit[i])) hit[i]->gpu_dirty = 0;
        else hit[k++] = hit[i];
    }
    for (int i = 1; i < k; i++)
        for (int j = i; j > 0 && hit[j - 1]->gpu_seq > hit[j]->gpu_seq; j--) {
            Tex *x = hit[j];
            hit[j] = hit[j - 1], hit[j - 1] = x;
        }
    write_back_hits(hit, k);
    for (int i = 0; i < k; i++) perf_count(PERF_CNT_WB);
    for (int i = k; i < n; i++) perf_count(PERF_CNT_WB_SKIP);
    free(hit);
    unlock();
    tex_wb_leave();
}

// TotK's grass system renders a 128x128 RGBA8 map of cut and trampled grass into a CPU-cached pool every frame and its
// CPU code reads the pool bytes without nvnMemoryPoolInvalidateMappedRange (cut reactions: blades, insects, the cut
// itself). On the Switch the bytes are there once the frame's fence has passed. So when the
// CPU waits for a fence, mirrored targets up to WB_SMALL bytes rendered by work up to that fence go back to their
// storage, unless the CPU rewrote it since. Larger targets still go back on an invalidate, memcpy or ReadTexels.
// Pitch textures go back at the fence whatever their size (wb_at_fence). MKW fills, on the GPU, three pitch RGBA16F
// textures for each animation of its instanced characters (scale, rotation, translation: 8x1218 texels, 0x80 bytes a
// row, 152 KiB each) and its CPU code reads the pool bytes with plain loads, every frame, for each bone (1.8.0:
// main+0x42bea0). Left on the GPU, the storage stayed as the heap had it: zeros gave the bones scale 0 and stale bytes
// gave huge matrices, the giant triangles over Shy Guy Bazaar (#72; free roam there, the same drive: 17 of 600 frames
// wrong, then 0).
int vk_texture_small_dirty(void) { return __atomic_load_n(&small_pending, __ATOMIC_ACQUIRE); }

void vk_texture_write_back_small(uint64_t fence) {
    tex_wb_enter();
    lock();
    __atomic_store_n(&small_pending, 0, __ATOMIC_RELAXED);
    plat_mutex_lock_shared(&owned_lock);
    int n = 0, later = 0;
    for (int i = 0; i < nowned; i++) n += owned[i]->gpu_dirty && wb_at_fence(&owned[i]->t.d, owned[i]->t.L.size);
    Tex **hit = n ? malloc(sizeof *hit * (size_t)n) : NULL;
    if (n && !hit) rt_fatal("vk: out of memory for a texture write-back");
    n = 0;
    for (int i = 0; i < nowned; i++) {
        Tex *e = owned[i];
        if (!e->gpu_dirty || !wb_at_fence(&e->t.d, e->t.L.size)) continue;
        if (e->gpu_fence > fence) later = 1;
        else hit[n++] = e;
    }
    plat_mutex_unlock_shared(&owned_lock);
    if (later) __atomic_store_n(&small_pending, 1, __ATOMIC_RELEASE);
    int k = 0;
    for (int i = 0; i < n; i++) {
        if (rewritten_since_gpu(hit[i])) hit[i]->gpu_dirty = 0;
        else hit[k++] = hit[i];
    }
    for (int i = 1; i < k; i++)
        for (int j = i; j > 0 && hit[j - 1]->gpu_seq > hit[j]->gpu_seq; j--) {
            Tex *x = hit[j];
            hit[j] = hit[j - 1], hit[j - 1] = x;
        }
    static volatile int32_t n_pitch;   // (before the write-back, which leaves the lock: a hit may be gone after it)
    for (int i = 0; i < k; i++)
        if (hit[i]->t.L.size > WB_SMALL)
            log_limited(&n_pitch, "pitch texture %#llx %ux%u format %#x (%llu bytes) written back to its storage at fence %llu",
                        (unsigned long long)hit[i]->pub.addr, hit[i]->t.d.width, hit[i]->t.d.height, hit[i]->t.d.format,
                        (unsigned long long)hit[i]->t.L.size, (unsigned long long)fence);
    write_back_hits(hit, k);
    for (int i = 0; i < k; i++) perf_count(PERF_CNT_WB);
    for (int i = k; i < n; i++) perf_count(PERF_CNT_WB_SKIP);
    free(hit);
    unlock();
    tex_wb_leave();
}

