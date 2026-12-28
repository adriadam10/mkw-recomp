// Textures made ahead of the replay (MKW_TEX_PREFETCH=bind, the default on an NVIDIA GPU with a compute queue to spare and
// 4.5 GiB of VRAM budget, vk_tex_prefetch_mode): made and uploaded when the game records a bind of them, converted on a queue of their own
// (vk_upq.c), so the first draw finds the image ready.
//
// Why at the bind: 92-98 % of a race's textures are registered over a second before they are drawn, but most registered
// ones never are, and making them all filled VRAM for nothing (PF_VRAM_PCT, vk_tex_prefetch.c). A bind names what will be
// drawn, 12-50 ms before the replay reaches it for 92 % of the bytes (sd-1, 26/12/2026): one to three frames.
//
// The threads: AH_THREADS, one on a CPU of four logical cores or less. Each takes the copies the game recorded first
// (vk_tex_copyahead.c: they are the larger wait), then the textures named, oldest first, and sends the texture queue's
// open batch when nothing is left. A texture whose storage is written after it was made goes up again at its first use
// (vk_tex_prefetch.c), one whose storage the game unmaps meanwhile makes the unmap wait (mem_pin_read).
#include <stdlib.h>
#include <string.h>

#include "host.h"
#include "nvn_api.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"
#include "platform/platform.h"

#define AH_QUEUE 65536               // slots named and not taken yet; past it new ones are left to the replay
#define AH_SLOTS (1u << 20)          // texture ids are 20 bits of a handle
#define AH_MAX_BYTES (32ull << 20)   // larger storage is left to its first use, as vk_tex_prefetch.c does
#define AH_THREADS 3

static struct {
    PlatMutex lock;
    PlatCond work;
    PlatThread *thr[AH_THREADS];
    int on, stop;
    int copies;               // some were recorded since a thread last looked
    uint32_t *ids, head, n;   // AH_QUEUE slot numbers, a ring
    uint8_t *named;           // per slot: named since its registration last changed
} A = {.lock = PLAT_MUTEX_INIT, .work = PLAT_COND_INIT};

static void make_slot(uint32_t id) {
    tex_t t;
    if (!tex_slot_copy((int)id, &t) || !tex_pf_eligible(&t, AH_MAX_BYTES)) return;
    int pin = mem_pin_read((uint64_t)(uintptr_t)t.mem, t.L.size);
    if (!pin) return;
    tex_pf_make(&t, 0);
    mem_unpin_read(pin);
}

static void ahead_main(void *arg) {
    (void)arg;
    plat_thread_background();   // off the frame's fast cores, as the texture workers
    tex_pf_thread = 1;
    tex_par_solo_here();
    for (;;) {
        plat_mutex_lock(&A.lock);
        if (A.stop) {
            plat_mutex_unlock(&A.lock);
            return;
        }
        if (!A.copies && !A.n) {
            plat_mutex_unlock(&A.lock);
            vk_upq_flush(0);
            tex_copy_expire();
            plat_mutex_lock(&A.lock);
            if (!A.copies && !A.n && !A.stop) plat_cond_wait_ms(&A.work, &A.lock, 10000);   // the time is for tex_copy_expire
            plat_mutex_unlock(&A.lock);
            continue;
        }
        int copies = A.copies;
        uint32_t id = 0;
        A.copies = 0;
        if (!copies) id = A.ids[A.head], A.head = (A.head + 1) % AH_QUEUE, A.n--;
        plat_mutex_unlock(&A.lock);
        if (!copies) {
            make_slot(id);
            continue;
        }
        while (!__atomic_load_n(&A.stop, __ATOMIC_RELAXED) && tex_copy_next()) {}
        vk_upq_flush(0);
    }
}

// Once, from vk_tex_prefetch.c's start: 1 when the threads run.
int tex_ahead_start(void) {
    if (!vk_upq_on()) {   // on the graphics queue the conversions stand before the frame (vk_upq.c)
        rt_log("vk: textures ahead of their first use (MKW_TEX_PREFETCH=bind) off: no compute queue to spare");
        return 0;
    }
    A.ids = malloc(sizeof *A.ids * AH_QUEUE), A.named = calloc(AH_SLOTS, 1);
    int want = plat_cpu_count() <= 4 ? 1 : AH_THREADS, n = 0;
    while (A.ids && A.named && n < want && (A.thr[n] = plat_thread_new(ahead_main, NULL, "vk tex ahead"))) n++;
    if (!n) {
        rt_log("vk: textures ahead of their first use off: the queue or a thread could not be made");
        return 0;
    }
    __atomic_store_n(&A.on, 1, __ATOMIC_RELEASE);
    rt_log("vk: textures are made ahead of their first use, when a bind names them (MKW_TEX_PREFETCH=bind), by %d threads", n);
    return 1;
}

// Before anything of the device goes (vk_backend_shutdown): what a thread is making is finished, the rest is left.
void vk_tex_ahead_stop(void) {
    __atomic_store_n(&A.on, 0, __ATOMIC_RELEASE);
    plat_mutex_lock(&A.lock);
    __atomic_store_n(&A.stop, 1, __ATOMIC_RELAXED);
    plat_cond_broadcast(&A.work);
    plat_mutex_unlock(&A.lock);
    for (int i = 0; i < AH_THREADS; i++)
        if (A.thr[i]) plat_thread_join(A.thr[i]), A.thr[i] = NULL;
    tex_copy_stop();
}

static int is_on(void) { return __atomic_load_n(&A.on, __ATOMIC_ACQUIRE); }

// The game's threads: a bind of these texture handles is recorded (nvn_api_state.c)
void vk_tex_named(const uint64_t *h, int n) {
    if (!is_on()) return;
    for (int i = 0; i < n; i++) {
        uint32_t id = (uint32_t)(h[i] & (AH_SLOTS - 1));
        if (!h[i] || __atomic_load_n(&A.named[id], __ATOMIC_RELAXED)) continue;
        plat_mutex_lock(&A.lock);
        if (A.n < AH_QUEUE && !__atomic_exchange_n(&A.named[id], 1, __ATOMIC_RELAXED)) {   // full: the next bind names it
            A.ids[(A.head + A.n++) % AH_QUEUE] = id;
            plat_cond_signal(&A.work);
        }
        plat_mutex_unlock(&A.lock);
    }
}

// vk_tex_slots.c slot_write: slot id holds another texture now
void vk_tex_named_reset(int id) {
    if (is_on()) __atomic_store_n(&A.named[id], 0, __ATOMIC_RELAXED);
}

// The game's threads: a texture copy is recorded (nvn_api_state.c). Into a sparse texture only: MKW fills its terrain
// arrays so during the race. An ASTC source's blocks are made only where vk_exec_xfer.c astc_into_sparse takes them: its
// conditions, but for the destination being a Vulkan sparse image, which only the replay knows.
void vk_tex_copy_named(const tex_t *src, const tex_t *dst, const view_t *sv, int has_sv, const NVNcopyRegion *sr,
                       const view_t *dv, int has_dv, const NVNcopyRegion *dr) {
    TexVkFormat f, fd;
    if (!is_on() || !src || !dst || !src->mem || !(dst->d.flags & NVN_TEXTURE_FLAGS_SPARSE) ||
        src->d.target == NVN_TEXTURE_TARGET_3D || src->d.samples > 1 || !tex_vk_format(src->d.format, &f))
        return;
    TexCopyAsk c = {.src = *src};
    if (f.astc_bw) {   // its blocks go straight into the array; any other source is made whole, once for all its copies
        c.level = has_sv && sv->set_levels ? sv->base_level : 0;
        if (c.level >= src->d.levels) return;
        uint32_t lw = mip(src->d.width, c.level), lh = mip(src->d.height, c.level);
        c.layer = (has_sv && sv->set_layers ? sv->min_layer : 0) + (uint32_t)sr->zoffset;
        c.x = (uint32_t)sr->xoffset, c.y = (uint32_t)sr->yoffset;
        c.w = sr->width > 0 ? (uint32_t)sr->width : lw - c.x, c.h = sr->height > 0 ? (uint32_t)sr->height : lh - c.y;
        c.n = sr->depth > 0 ? (uint32_t)sr->depth : 1;
        if (c.x + c.w > lw || c.y + c.h > lh) return;
        uint32_t dl = has_dv && dv->set_levels ? dv->base_level : 0;
        if (!tex_vk_format(dst->d.format, &fd) || fd.astc_bw != f.astc_bw || fd.astc_bh != f.astc_bh || fd.astc_bc7 != 1 ||
            dl >= dst->d.levels || dr->xoffset < 0 || dr->yoffset < 0)
            return;
        uint32_t dw = mip(dst->d.width, dl), dh = mip(dst->d.height, dl), dx = (uint32_t)dr->xoffset, dy = (uint32_t)dr->yoffset;
        if ((dr->width > 0 ? (uint32_t)dr->width : dw - dx) != c.w || (dr->height > 0 ? (uint32_t)dr->height : dh - dy) != c.h ||
            (uint64_t)dx + c.w > dw || (uint64_t)dy + c.h > dh)
            return;
    }
    if (!tex_copy_asked(&c)) return;
    plat_mutex_lock(&A.lock);
    A.copies = 1, plat_cond_signal(&A.work);
    plat_mutex_unlock(&A.lock);
}
