// NVN front end, texture pins (split from nvn_api_cmd.c). Recordings refer to textures by pointer, but the game may
// finalize or reuse an NVNtexture after recording and before the submit (NVN itself captured only GPU state). Records
// therefore point at an immutable host copy per texture initialization (tex_t.serial), swept once nothing refers to it.
//
// The sweep: MKW initializes 11 textures again every frame, each with a pin of its own that lived for the run: 72,456 by
// frame 8,400 (wcap5), some 400 MiB an hour at 60 fps with their index. After MacNativeGames' hle_nvn.c @ b75be8cf
// (MIT, Copyright (c) 2026 jhaizhou) and Pit Stop (github.com/exploitizm/mkw-pit-stop b14b93b4, 2b65c664 and 4df5f371,
// MIT), whose port of it moved the sweep to a thread of its own. Its recording-copy marks are not taken: here copies are
// released with the command memory they were recorded in and level off (17 MiB after 68,000 submits, p1381).
//
// Every PIN_SWEEP_SUBMITS the replay thread, between submissions, copies the few pins its own state keeps
// (vk_exec_pin_refs) and wakes the thread, which gathers the pins that the live copies and the released ones still to be
// replayed refer to (cmd_copies_refs, read without copy_lock). A pin goes when two sweeps in a row found no reference
// and no recording took it since the first of the two: a recording under way holds pins that no copy names yet.
// MKW_PIN_SWEEP=0 keeps them all, as before.
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "nvn_api.h"
#include "nvn_cmd_internal.h"
#include "nvn_hmap.h"
#include "platform/platform.h"

#define PIN_SWEEP_SUBMITS 2400   // ~600 race frames
#define PIN_REFS_MAX 64          // more than the replay's state holds; past it a sweep frees nothing

typedef struct Pin {
    tex_t t;              // first: records hold &t
    struct Pin *next;     // pin_lock: every pin, newest first
    uint64_t taken;       // atomic: the submit count when a recording last took it
    uint64_t alive;       // sweeper only: the last sweep that found a reference
} Pin;

static PlatMutex pin_lock = PLAT_MUTEX_INIT;
static nvn_hmap64 pins;   // serial -> Pin
static Pin *pin_list;
static uint64_t pins_freed;   // pin_lock

const tex_t *cmd_tex_pin(const NVNtexture *nt) {
    const tex_t *t = (const tex_t *)nt;
    if (!t) return NULL;
    uint64_t serial = t->serial, now = nvn_submit_count();
    if (!serial) rt_fatal("nvn: a recording references the uninitialized texture object %p", (const void *)t);
    plat_mutex_lock_shared(&pin_lock);
    Pin *r = nvn_hm64_get(&pins, serial);
    if (r && __atomic_load_n(&r->taken, __ATOMIC_RELAXED) != now) __atomic_store_n(&r->taken, now, __ATOMIC_RELAXED);
    plat_mutex_unlock_shared(&pin_lock);
    if (r) return &r->t;
    plat_mutex_lock(&pin_lock);
    r = nvn_hm64_get(&pins, serial);
    if (!r) {
        r = malloc(sizeof *r);
        if (!r) rt_fatal("nvn: texture pin copy");
        *r = (Pin){.t = *t, .next = pin_list};
        pin_list = r;
        nvn_hm64_put(&pins, serial, r);
    }
    __atomic_store_n(&r->taken, now, __ATOMIC_RELAXED);
    plat_mutex_unlock(&pin_lock);
    return &r->t;
}

uint64_t cmd_pin_count(uint64_t *freed) {
    plat_mutex_lock_shared(&pin_lock);
    uint64_t n = pins.n;
    if (freed) *freed = pins_freed;
    plat_mutex_unlock_shared(&pin_lock);
    return n;
}

// The byte offsets from h of the pinned tex_t pointers in its payload; how many.
int nvn_op_tex_fields(const op_hdr *h, uint32_t off[9]) {
    const uint8_t *p = (const uint8_t *)nvn_op_payload(h);
    uint32_t base = (uint32_t)sizeof *h;
    int n = 0;
    switch (h->op) {
    case OP_SET_RT:
        for (int i = 0; i < 8; i++)
            if (((const p_set_rt *)p)->color[i]) off[n++] = base + (uint32_t)offsetof(p_set_rt, color[i]);
        if (((const p_set_rt *)p)->depth) off[n++] = base + (uint32_t)offsetof(p_set_rt, depth);
        break;
    case OP_COPY_B2T:
    case OP_COPY_T2B:
        if (((const p_copy_b2t *)p)->tex) off[n++] = base + (uint32_t)offsetof(p_copy_b2t, tex);
        break;
    case OP_COPY_T2T:
        if (((const p_copy_t2t *)p)->src) off[n++] = base + (uint32_t)offsetof(p_copy_t2t, src);
        if (((const p_copy_t2t *)p)->dst) off[n++] = base + (uint32_t)offsetof(p_copy_t2t, dst);
        break;
    case OP_CLEAR_TEX:
        if (((const p_clear_tex *)p)->tex) off[n++] = base + (uint32_t)offsetof(p_clear_tex, tex);
        break;
    }
    return n;
}

// ---------- the sweep
static nvn_hmap64 refs;   // sweeper only: the pins this sweep found a reference to (the pointer is its key)
static void ref_add(const void *t) {
    if (t && !nvn_hm64_get(&refs, (uintptr_t)t)) nvn_hm64_put(&refs, (uintptr_t)t, (void *)(uintptr_t)t);
}

static void recording_refs(const uint8_t *p, size_t n) {
    uint32_t off[9];
    for (size_t at = 0; at + sizeof(op_hdr) <= n;) {
        const op_hdr *h = (const op_hdr *)(const void *)(p + at);
        if (h->size < 8 || h->op == OP_END) break;
        for (int k = nvn_op_tex_fields(h, off); k-- > 0;) {
            const void *t;
            memcpy(&t, (const uint8_t *)h + off[k], sizeof t);
            ref_add(t);
        }
        at += h->size;
    }
}

static PlatMutex req_lock = PLAT_MUTEX_INIT;
static PlatCond req_cv;
static const void *req_ref[PIN_REFS_MAX];   // req_lock, as the two below: what the replay's state holds
static int req_n, req_on;
static uint64_t sweeps, sweep_at[2];   // sweeper only: sweeps begun, and the submit count when the last two began

// One sweep; the pins it freed. held: the replay state's own references.
static uint32_t pin_sweep(const void *const *held, int nheld) {
    uint64_t t0 = plat_now_ns(), id = ++sweeps;
    sweep_at[0] = sweep_at[1], sweep_at[1] = nvn_submit_count();
    for (int i = 0; i < nheld; i++) ref_add(held[i]);
    cmd_copies_refs(recording_refs);
    // Marked and counted under the shared lock (the recording threads take pins meanwhile), then unlinked in one pass
    // under the exclusive one, which a sweep with nothing to free does not take.
    uint32_t gone = 0, live = 0;
    plat_mutex_lock_shared(&pin_lock);
    for (Pin *r = pin_list; r; r = r->next) {
        if (nvn_hm64_get(&refs, (uintptr_t)&r->t)) r->alive = id;
        gone += r->alive + 2 <= id && __atomic_load_n(&r->taken, __ATOMIC_RELAXED) < sweep_at[0];
    }
    plat_mutex_unlock_shared(&pin_lock);
    uint64_t t1 = plat_now_ns(), t2 = t1;
    Pin *dead = NULL;
    if (gone) {
        gone = 0;
        plat_mutex_lock(&pin_lock);
        t1 = plat_now_ns();
        for (Pin **at = &pin_list, *r; (r = *at);) {
            if (r->alive + 2 > id || r->taken >= sweep_at[0]) {
                at = &r->next;
                continue;
            }
            *at = r->next, r->next = dead, dead = r, gone++;
            nvn_hm64_del(&pins, r->t.serial);
        }
        pins_freed += gone, live = pins.n;
        plat_mutex_unlock(&pin_lock);
        t2 = plat_now_ns();
    }
    uint32_t nrefs = refs.n;
    nvn_hm64_clear(&refs, NULL);
    for (Pin *r; (r = dead);) dead = r->next, free(r);
    if (gone && (id <= 8 || !(id & (id - 1))))
        rt_log("nvn: texture pin sweep %llu: %u freed, %u kept, %u referred to; %.1f ms on its thread, the pins locked %.2f ms",
               (unsigned long long)id, gone, live, nrefs, (plat_now_ns() - t0) / 1e6, (t2 - t1) / 1e6);
    return gone;
}

static void pin_sweeper(void *arg) {
    (void)arg;
    plat_thread_background();
    const void *held[PIN_REFS_MAX];
    for (;;) {
        plat_mutex_lock(&req_lock);
        while (!req_on) plat_cond_wait(&req_cv, &req_lock);
        int n = req_n;
        memcpy(held, req_ref, sizeof held);
        req_on = 0;
        plat_mutex_unlock(&req_lock);
        if (n <= PIN_REFS_MAX) pin_sweep(held, n);
    }
}

static void req_mark(const void *t) {   // req_lock held
    if (req_n < PIN_REFS_MAX) req_ref[req_n] = t;
    req_n++;
}

void nvn_pin_sweep_point(void) {
    static uint64_t next;   // the replaying thread only, as state
    static int state = -1;
    uint64_t now = nvn_submit_count();
    if (now < next || !state) return;
    if (state < 0) {
        const char *e = cfg_get("MKW_PIN_SWEEP");
        state = !e || strcmp(e, "0") != 0;
        if (state && !plat_thread_spawn(pin_sweeper, NULL, "pin sweep", 0)) state = 0;
        if (!state) {
            rt_log("nvn: texture pins are kept for the run (MKW_PIN_SWEEP)");
            return;
        }
    }
    next = now + PIN_SWEEP_SUBMITS;
    plat_mutex_lock(&req_lock);
    if (!req_on) {   // else the last sweep has not begun: its marks are older, and it is skipped
        req_n = 0;
        vk_exec_pin_refs(req_mark);
        req_on = 1;
        plat_cond_signal(&req_cv);
    }
    plat_mutex_unlock(&req_lock);
}
