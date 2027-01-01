// Texture copies into sparse textures, made ahead of the replay by vk_tex_ahead.c's threads. MKW fills its 8192x8192
// terrain arrays (the baked light) by texture copies during the race; done at the copy, reading 22 MiB of ASTC blocks
// took the replay thread 11-13 ms and converting them 15 ms of the graphics queue (tq-1, 27/12/2026, Ryzen 9 5900X, RTX
// 3080 Ti). The game records the copy one to three frames before the replay reaches it: the BC7 blocks are made then,
// into a buffer, on the texture queue (vk_upq.c), and the copy itself is a buffer to image copy.
//
// The replay owns the outcome: a copy still queued when it gets there is the replay's to make, one being made is waited
// for, one whose source was written since is thrown away and made again, as if nothing had been ahead.
#include <stdlib.h>
#include <string.h>

#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

typedef struct { uint64_t mem; uint32_t fmt, level, layer, n, x, y, w, h, sw, sh, size; } CKey;
enum { CP_GONE, CP_QUEUED, CP_MAKING, CP_MADE, CP_NOT };   // GONE: the replay had it, or no one came; NOT: could not be made
typedef struct {
    TexCopyAsk c;
    CKey k;
    uint32_t hash, prev;   // the key's; the bucket's copy before this one (its sequence number + 1)
    int st;
    uint64_t at, upq;      // recorded at; the texture queue's batch that made it
    VkBuffer buf;          // the BC7 blocks, layer after layer
    VmaAllocation alloc;
    VkDeviceSize size;
    uint32_t gen;          // the source's write-watch generation, taken before it was read
} Copy;
#define COPIES 4096
#define HEADS 1024
#define HELD_BYTES (256ull << 20)     // blocks waiting for their copies
#define HELD_NS 3000000000ull         // a recorded copy that is never submitted is let go after this
#define SOURCE_BYTES (128ull << 20)   // a source copied from its image (MKW's largest: 85 MiB)
#define POOL_BYTES (4u << 20)         // larger ones are read over the texture workers, a large part of the wait
static Copy ring[COPIES];
static uint32_t heads[HEADS], asked, next, old;   // sequence numbers: recorded, to make next, the oldest not let go
static uint64_t held;
static PlatMutex lk = PLAT_MUTEX_INIT;
static PlatCond made = PLAT_COND_INIT;
static uint64_t n_made, n_used, n_waited, n_stale, n_unused, n_missed;
static double ms_waited;

static CKey key_of(const TexCopyAsk *c) {
    CKey k;
    memset(&k, 0, sizeof k);
    k.mem = (uint64_t)(uintptr_t)c->src.mem, k.fmt = (uint32_t)c->src.d.format, k.level = c->level, k.layer = c->layer;
    k.n = c->n, k.x = c->x, k.y = c->y, k.w = c->w, k.h = c->h;
    // the layout: a copy never submitted may be followed by another texture's at its address
    k.sw = (uint32_t)c->src.d.width, k.sh = (uint32_t)c->src.d.height, k.size = (uint32_t)c->src.L.size;
    return k;
}

static uint32_t hash_of(const CKey *k) {
    uint32_t w[sizeof *k / 4], h = 2166136261u;
    memcpy(w, k, sizeof w);
    for (size_t i = 0; i < sizeof w / 4; i++) h = (h ^ w[i]) * 16777619u, h ^= h >> 15;
    return h;
}

// The copy with this key the replay is to have next, the oldest (the game may record the same one again), or the newest
// of all; lk held
static Copy *find(const CKey *k, uint32_t hash, int newest) {
    Copy *got = NULL;
    for (uint32_t s = heads[hash % HEADS]; s && asked - (s - 1) <= COPIES; s = ring[(s - 1) % COPIES].prev) {
        Copy *e = &ring[(s - 1) % COPIES];
        if (e->hash != hash || memcmp(&e->k, k, sizeof *k)) continue;
        if (newest) return e;
        if (e->st != CP_GONE) got = e;
    }
    return got;
}

// Blocks no copy took: only the texture queue may still use them.
static void free_blocks(VkBuffer b, VmaAllocation a, uint64_t batch) {
    vk_mem_defer_queue(batch);
    vk_defer_buffer(b, a);
    vk_mem_defer_queue(0);
}

static void let_go(Copy *e) {   // lk held; e not being made
    if (e->buf) free_blocks(e->buf, e->alloc, e->upq), held -= e->size, e->buf = VK_NULL_HANDLE, n_unused++;
    e->st = CP_GONE;
}

static void expire(uint64_t now) {   // lk held
    if (asked - old > COPIES) old = asked - COPIES;
    for (; old != next && now - ring[old % COPIES].at > HELD_NS && ring[old % COPIES].st != CP_MAKING; old++)
        let_go(&ring[old % COPIES]);
}

void tex_copy_expire(void) {
    plat_mutex_lock(&lk);
    expire(plat_now_ns());
    plat_mutex_unlock(&lk);
}

void tex_copy_stop(void) {
    plat_mutex_lock(&lk);
    for (uint32_t i = 0; i < COPIES; i++) let_go(&ring[i]);
    old = next = asked;
    plat_mutex_unlock(&lk);
}

// The game's threads, as the copy is recorded
int tex_copy_asked(const TexCopyAsk *c) {
    CKey k = key_of(c);
    uint32_t hash = hash_of(&k);
    uint64_t now = plat_now_ns();
    int took = 0;
    plat_mutex_lock(&lk);
    Copy *last = c->w ? NULL : find(&k, hash, 1), *e = &ring[asked % COPIES];
    // a source copied from its image: the copies of its levels are recorded together and need it once
    if (!(last && now - last->at < 5000000) && e->st != CP_MAKING) {
        let_go(e);
        if (asked - next >= COPIES) next = asked - COPIES + 1;   // full of copies not made yet: the oldest is the replay's
        *e = (Copy){.c = *c, .k = k, .hash = hash, .prev = heads[hash % HEADS], .st = CP_QUEUED, .at = now};
        heads[hash % HEADS] = ++asked;
        took = 1;
    }
    plat_mutex_unlock(&lk);
    return took;
}

// The blocks of c read, converted and written into a buffer; 0: not made. Its storage is held (mem_pin_read).
static int make_blocks(const TexCopyAsk *c, Copy *o) {
    const tex_t *s = &c->src;
    VkCtx *vc = vk_ctx();
    TexVkFormat f;
    if (!tex_vk_format(s->d.format, &f) || !f.astc_bw || c->x % f.astc_bw || c->y % f.astc_bh) return 0;
    uint32_t rb = (c->w + f.astc_bw - 1) / f.astc_bw * 16, rows = (c->h + f.astc_bh - 1) / f.astc_bh;
    VkDeviceSize per = (VkDeviceSize)rb * rows, size = (VkDeviceSize)((c->w + 3) / 4) * ((c->h + 3) / 4) * 16 * c->n;
    if (__atomic_load_n(&held, __ATOMIC_RELAXED) + size > HELD_BYTES ||
        vk_mem_changed((uint64_t)(uintptr_t)s->mem, s->L.size, 0, &o->gen) < 0)
        return 0;
    VkBuffer in, out = VK_NULL_HANDLE;
    VmaAllocation in_a = NULL, out_a = NULL;
    uint8_t *stg = vk_staging_try(per * c->n, &in, &in_a);
    if (!stg) return 0;
    uint32_t two[2] = {vc->gfx_family, vc->texq_family};
    VkBufferCreateInfo bi = {.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, .size = size,
                             .usage = VK_BUFFER_USAGE_TRANSFER_SRC_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                             .sharingMode = VK_SHARING_MODE_CONCURRENT, .queueFamilyIndexCount = 2, .pQueueFamilyIndices = two};
    VmaAllocationCreateInfo ai = {.usage = tex_pf_tight() ? VMA_MEMORY_USAGE_AUTO_PREFER_HOST
                                                          : VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    int ok = vmaCreateBuffer(vc->vma, &bi, &ai, &out, &out_a, NULL) == VK_SUCCESS;
    VkAstcRegion *rg = calloc(c->n, sizeof *rg);
    for (uint32_t l = 0; ok && rg && l < c->n; l++) {
        ok = vk_texture_stored_rows(s, c->level, c->layer + l, c->x / f.astc_bw * 16, c->y / f.astc_bh, rb, rows, stg + l * per);
        rg[l] = (VkAstcRegion){.src = l * per, .w = c->w, .h = c->h, .slices = 1, .layer = l};
    }
    if (ok && rg) {
        vmaFlushAllocation(vc->vma, in_a, 0, VK_WHOLE_SIZE);
        vk_upq_enter();
        VkCommandBuffer cb = vk_upload_begin();
        vk_astc_bc_readback(out);
        ok = vk_astc_record(cb, in, per * c->n, rg, (int)c->n, f.astc_bw, f.astc_bh, f.astc_srgb, VK_NULL_HANDLE,
                            VK_IMAGE_ASPECT_COLOR_BIT, 1, VK_NULL_HANDLE);
        ok = vk_astc_bc_readback_take() == size && ok;
        o->upq = vk_upq_last();
        vk_upload_end();
        vk_upq_leave();
        vk_upq_flush(1);
    }
    ok = ok && rg;
    free(rg);
    vk_defer_buffer(in, in_a);
    if (!ok && out) vk_defer_buffer(out, out_a);
    if (ok) o->buf = out, o->alloc = out_a, o->size = size;
    return ok;
}

// vk_tex_ahead.c's threads: the next recorded copy, 0 when none is left.
int tex_copy_next(void) {
    Copy *e = NULL, o = {0};
    TexCopyAsk c;
    plat_mutex_lock(&lk);
    expire(plat_now_ns());
    for (; next != asked && !e; next++)
        if (ring[next % COPIES].st == CP_QUEUED) e = &ring[next % COPIES], e->st = CP_MAKING, c = e->c;
    plat_mutex_unlock(&lk);
    if (!e) return 0;
    int ok = 0, large = c.src.L.size >= POOL_BYTES;
    int pin = c.w || tex_pf_eligible(&c.src, SOURCE_BYTES) ? mem_pin_read((uint64_t)(uintptr_t)c.src.mem, c.src.L.size) : 0;
    if (pin) {
        if (large) tex_par_solo_set(0);
        ok = c.w ? make_blocks(&c, &o) : tex_pf_make(&c.src, 1);
        if (large) tex_par_solo_set(1);
        mem_unpin_read(pin);
    }
    plat_mutex_lock(&lk);
    e->st = ok ? CP_MADE : CP_NOT;
    e->buf = o.buf, e->alloc = o.alloc, e->size = o.size, e->upq = o.upq, e->gen = o.gen, held += o.size;
    if (ok && ++n_made % 256 == 0)
        rt_log("vk: copies made ahead: %llu, %llu used, %llu waited for (%.1f ms), %llu with the source written since, %llu never "
               "used; %llu the replay made itself", (unsigned long long)n_made, (unsigned long long)n_used,
               (unsigned long long)n_waited, ms_waited, (unsigned long long)n_stale, (unsigned long long)n_unused,
               (unsigned long long)n_missed);
    plat_cond_broadcast(&made);
    plat_mutex_unlock(&lk);
    return 1;
}

static void wait_made(Copy *e) {   // lk held
    if (!e || e->st != CP_MAKING) return;
    uint64_t t0 = plat_now_ns();
    while (e->st == CP_MAKING) plat_cond_wait(&made, &lk);
    n_waited++, ms_waited += (double)(plat_now_ns() - t0) / 1e6;
}

// The replay, before a copy from src's image: src still queued is its own to make, src being made is waited for.
void vk_tex_copy_source(const tex_t *src) {
    if (!src || !__atomic_load_n(&asked, __ATOMIC_RELAXED)) return;
    CKey k = key_of(&(TexCopyAsk){.src = *src});
    plat_mutex_lock(&lk);
    Copy *e = find(&k, hash_of(&k), 1);
    wait_made(e);
    if (e) e->st = CP_GONE;   // its other levels' copies find the texture in the tables
    plat_mutex_unlock(&lk);
}

// The replay, in vk_texture_astc_copy: 1 when the blocks were there and the copy is recorded.
int tex_copy_ready(const TexCopyAsk *c, const VkTexImage *dst, VkImageAspectFlags aspect, uint32_t dlevel, uint32_t dlayer,
                   int32_t dx, int32_t dy) {
    if (!__atomic_load_n(&asked, __ATOMIC_RELAXED)) return 0;
    CKey k = key_of(c);
    Copy r = {0};
    plat_mutex_lock(&lk);
    Copy *e = find(&k, hash_of(&k), 0);
    wait_made(e);
    if (e) {
        r = *e;
        if (r.buf) held -= r.size;
        e->buf = VK_NULL_HANDLE, e->st = CP_GONE;
    }
    if (!r.buf) n_missed++;
    plat_mutex_unlock(&lk);
    if (!r.buf) return 0;
    uint32_t now;
    if (vk_mem_changed(k.mem, c->src.L.size, r.gen, &now) != 0) {
        __atomic_add_fetch(&n_stale, 1, __ATOMIC_RELAXED);
        free_blocks(r.buf, r.alloc, r.upq);
        return 0;
    }
    vk_upq_need(r.upq);
    vk_upload_after_q(r.upq);
    // whole blocks, or up to the level's edge (vk_astc.c)
    uint32_t bw = (c->w + 3) / 4 * 4, bh = (c->h + 3) / 4 * 4, lw = mip(dst->width, dlevel), lh = mip(dst->height, dlevel);
    uint32_t ex = bw > lw - (uint32_t)dx ? lw - (uint32_t)dx : bw, ey = bh > lh - (uint32_t)dy ? lh - (uint32_t)dy : bh;
    VkBufferImageCopy *rg = calloc(c->n, sizeof *rg);
    if (!rg) rt_fatal("vk: out of memory (a copy made ahead)");
    for (uint32_t l = 0; l < c->n; l++)
        rg[l] = (VkBufferImageCopy){.bufferOffset = r.size / c->n * l, .bufferRowLength = bw, .bufferImageHeight = bh,
                                    .imageSubresource = {aspect, dlevel, dlayer + l, 1}, .imageOffset = {dx, dy, 0},
                                    .imageExtent = {ex, ey, 1}};
    VkCommandBuffer cb = vk_upload_begin();
    barrier(cb, ALL_RW, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT);
    vkCmdCopyBufferToImage(cb, r.buf, dst->image, VK_IMAGE_LAYOUT_GENERAL, c->n, rg);
    barrier(cb, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT, ALL_RW);
    vk_defer_buffer(r.buf, r.alloc);
    vk_upload_end();
    free(rg);
    __atomic_add_fetch(&n_used, 1, __ATOMIC_RELAXED);
    return 1;
}
