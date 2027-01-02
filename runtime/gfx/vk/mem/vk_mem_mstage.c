// ---------------------------------------------------------------- the mirror's uploads copied while recording
// MKW_MIRROR_STAGE (default 0; "ab"; for MKW_FENCE_LATE). A VRAM mirror (vk_mem_mirror.c) takes what the CPU wrote with
// a copy the GPU makes from the game's memory when it runs the part. The game told a frame is done while the GPU still
// has it to run (MKW_FENCE_LATE) writes the next frame's bytes there first, and the part draws with them. Here the bytes
// are copied to staging by the thread that records the part, before the game is let on (its wait lasts until the
// submission is recorded), and the GPU copies them from there. totk-pc-recomp's staged mirror syncs (MIT,
// runtime/vk_memory.c stage_ranges @ 4d502eaa) do the same.
// Not the bytes that an earlier submission still writes back into (pend): the game's memory lacks those words until the
// GPU gets there, and a copy made now would put the older ones over the mirror's. They keep the GPU's copy, which runs
// after that write-back, and the game is let on once the part with it is done (vk_mem_stage_wait). By the bytes of the
// bindings, not their pages: on a GTX 1050 Ti 10 to 23 ranges of a page or two were left in a frame.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_mem_internal.h"

#define STAGE_MAX (16ull << 20)   // bytes of one staging buffer

typedef struct { const PoolRec *r; uint64_t lo, hi, fence; } Pend;   // bytes of r, from import_lo
typedef struct { VkBuffer b; VmaAllocation a; } Stage;

// All of it: the thread recording the submission (under the submission lock)
static int mode = -1;
static Pend *pend;
static int npend, cpend;
static MRange *now;            // the ranges copied here
static int nnow, cnow;
static VkBufferCopy *regions;
static int cregions;
static uint64_t left_part;     // the newest part with a copy left to the GPU; read by the game's wait
static uint64_t st_bytes, st_ranges, st_left, st_left_ranges, st_ns, st_subs;

int mstage_on(void) {
    if (mode < 0) {
        mode = rt_knob("MIRROR_STAGE", rt_ahead());
        if (mode) rt_log("mem: the mirrors' uploads are copied while recording%s (MKW_MIRROR_STAGE)", mode == 2 ? " in the B blocks" : "");
    }
    return RT_KNOB_ON(mode);
}

void mstage_wrote(PoolRec *r, uint64_t off, uint64_t size, uint64_t fence) {
    if (!mode) return;   // "ab": noted in the A blocks too, for the first parts of a B block
    uint64_t lo = off, hi = off + size;
    r->aw_fence = fence;
    for (int i = npend - 1; i >= 0 && i >= npend - 4; i--)   // neighbours of one pool come together
        if (pend[i].r == r && pend[i].fence == fence && lo <= pend[i].hi && hi >= pend[i].lo) {
            if (lo < pend[i].lo) pend[i].lo = lo;
            if (hi > pend[i].hi) pend[i].hi = hi;
            return;
        }
    if (npend == cpend) vk_mem_grow((void **)&pend, &cpend, sizeof *pend);
    pend[npend++] = (Pend){r, lo, hi, fence};
}

static void prune(uint64_t done) {
    int k = 0;
    for (int i = 0; i < npend; i++)
        if (pend[i].fence > done) pend[k++] = pend[i];
    npend = k;
}

static void put(MRange **a, int *n, int *cap, PoolRec *r, uint64_t lo, uint64_t hi) {
    if (*n == *cap) vk_mem_grow((void **)a, cap, sizeof **a);
    (*a)[(*n)++] = (MRange){r, lo, hi - lo};
}

// a[0..n) in order, without overlaps; split into what is copied now and, back in *left, what an unfinished submission
// writes back into.
static void split(const MRange *a, int n, uint64_t done, MRange **left, int *nleft, int *cleft) {
    nnow = *nleft = 0;
    for (int i = 0; i < n; i++) {
        PoolRec *r = a[i].r;
        uint64_t at = a[i].off, end = at + a[i].size;
        while (at < end) {
            uint64_t lo = end, hi = end;   // the first pending write at or after at
            for (int j = 0; r->aw_fence > done && j < npend; j++) {
                if (pend[j].r != r || pend[j].hi <= at || pend[j].lo >= end) continue;
                uint64_t l = pend[j].lo > at ? pend[j].lo : at;
                if (l < lo) lo = l, hi = pend[j].hi < end ? pend[j].hi : end;
                else if (l == lo && pend[j].hi > hi) hi = pend[j].hi < end ? pend[j].hi : end;
            }
            if (lo > at) put(&now, &nnow, &cnow, r, at, lo);
            if (hi > lo) {
                static int nlog;
                put(left, nleft, cleft, r, lo, hi), st_left += hi - lo, st_left_ranges++;
                if (nlog < 200 && ++nlog)
                    rt_log("mem: left to the GPU's copy: %#llx+%#llx, written back into by a submission "
                           "up to %llu, done %llu (MKW_MIRROR_STAGE)", (unsigned long long)(r->import_lo + lo),
                           (unsigned long long)(hi - lo),
                           (unsigned long long)r->aw_fence, (unsigned long long)done);
            }
            at = hi;
        }
    }
}

static void free_stage(void *p) {
    Stage *s = p;
    vmaDestroyBuffer(vk_ctx()->vma, s->b, s->a);
    free(s);
}

// The uploads a[0..n) (sorted, clamped to their pools, without overlaps) of a part of fence: copied into staging, from
// there into the mirrors in cb. *left gets those left to the GPU. Returns their bytes.
uint64_t mstage_copy(VkCommandBuffer cb, const MRange *a, int n, uint64_t fence, MRange **left, int *nleft, int *cleft,
                     uint64_t *copies) {
    uint64_t t0 = kern_now_ns(), done = vk_sync_fence_done(), total = 0;
    prune(done);
    split(a, n, done, left, nleft, cleft);
    if (*nleft) __atomic_store_n(&left_part, vk_sync_part_next(), __ATOMIC_RELEASE);
    for (int i = 0; i < nnow; i++) total += now[i].size;
    uint64_t part = 0;   // bytes of now[i] already staged
    for (int i = 0; i < nnow;) {
        uint64_t size = 0;
        for (int j = i; j < nnow && size < STAGE_MAX; j++) size += now[j].size - (j == i ? part : 0);
        if (size > STAGE_MAX) size = STAGE_MAX;
        Stage *s = malloc(sizeof *s);
        if (!s) rt_fatal("vk: out of memory (mirror staging)");
        uint8_t *p = vk_staging(size, &s->b, &s->a);
        for (uint64_t at = 0; at < size;) {   // one copy command per pool
            PoolRec *r = now[i].r;
            int k = 0;
            while (at < size && i < nnow && now[i].r == r) {
                uint64_t len = now[i].size - part;
                if (len > size - at) len = size - at;
                mem_copy_out(p + at, r->import_lo + now[i].off + part, len);
                if (k == cregions) vk_mem_grow((void **)&regions, &cregions, sizeof *regions);
                regions[k++] = (VkBufferCopy){at, now[i].off + part, len};
                at += len, part += len;
                if (part == now[i].size) i++, part = 0;
            }
            vkCmdCopyBuffer(cb, s->b, r->mbuf, (uint32_t)k, regions);
            *copies += (uint64_t)k;
        }
        vmaFlushAllocation(vk_ctx()->vma, s->a, 0, VK_WHOLE_SIZE);
        vk_completion_add(fence, free_stage, s);
    }
    st_bytes += total, st_ranges += (uint64_t)nnow, st_subs++, st_ns += kern_now_ns() - t0;
    return total;
}

// The game goes on with a submission recorded and the GPU still at it (MKW_FENCE_LATE): not before the copies left to
// the GPU are made, which read what the game writes next.
void vk_mem_stage_wait(void) {
    uint64_t part = __atomic_load_n(&left_part, __ATOMIC_ACQUIRE);
    if (part && !vk_sync_part_wait_ns(part, 2000000000ull)) rt_log("mem: part %llu, with copies from the game's memory, did "
                                                                  "not come in 2 s (MKW_MIRROR_STAGE)", (unsigned long long)part);
}

int mstage_log(char *out, size_t n, double frames) {
    if (mode <= 0) return out[0] = 0;
    double f = frames, M = 1048576.0;
    int k = snprintf(out, n, "; copied while recording %.3f MiB in %.1f ranges, %.3f ms in %.2f prologues; left to the GPU, "
                     "which an earlier submission still writes back into: %.3f MiB in %.1f ranges (MKW_MIRROR_STAGE)",
                     (double)st_bytes / f / M, (double)st_ranges / f, (double)st_ns / f / 1e6, (double)st_subs / f,
                     (double)st_left / f / M, (double)st_left_ranges / f);
    st_bytes = st_ranges = st_left = st_left_ranges = st_ns = st_subs = 0;
    return k;
}
