#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "nvn_hmap.h"
#include "platform/platform.h"
#include "tex.h"
#include "vk.h"
#include "vk_tex_internal.h"

// ---------------------------------------------------------------- whether an ASTC texture has any alpha (BC1 or BC7)

// 1 when no ASTC block of the storage can produce alpha below 1: every block is a void-extent block with alpha
// 0xffff or uses one partition (or several of one class, CEM selector 0) with a colour endpoint mode without alpha
// (CEM 0-3, 6-9, 11). Anything else (alpha modes 4, 5, 10, 12-15, mixed classes, reserved blocks) counts as alpha;
// blocks of zeros are layout padding, and storage of only zeros (not loaded yet) is not taken as opaque. Khronos Data Format Specification 1.3, ASTC section (block mode, CEM).
#define ASTC_ALPHA_CEM (1u << 4 | 1u << 5 | 1u << 10 | 1u << 12 | 1u << 13 | 1u << 14 | 1u << 15)
static int astc_opaque(const uint8_t *p, uint64_t size) {
    int any = 0;
    static const uint16_t alpha_cem = ASTC_ALPHA_CEM;
    for (uint64_t at = 0; at + 16 <= size; at += 16) {
        uint64_t lo, hi;
        memcpy(&lo, p + at, 8), memcpy(&hi, p + at + 8, 8);
        if ((lo & 0x1ff) == 0x1fc) {   // void extent: RGBA as four u16 in the top 64 bits
            if ((hi >> 48) != 0xffff) return 0;
            continue;
        }
        if (!lo && !hi) continue;   // layout padding between rows and levels
        if (!(lo & 0x7ff)) return 0;   // reserved block mode: the error colour
        unsigned parts = (unsigned)((lo >> 11) & 3) + 1, cem;
        if (parts == 1) cem = (unsigned)((lo >> 13) & 15);
        else if (((lo >> 23) & 3) == 0) cem = (unsigned)((lo >> 25) & 15);
        else return 0;
        if (alpha_cem >> cem & 1) return 0;
        any = 1;
    }
    return any;
}

// 1 when every block of the storage decodes to alpha 255 (tex_astc.c, from each block's endpoints): the blocks
// astc_opaque takes as alpha because of their colour endpoint mode may still hold alpha 1 everywhere (728 of 768 ASTC
// images of the race stayed BC7 for their modes, bc1r; 552 of them decode to alpha 1, bca1). Decoding every texel took
// 5.4 s of the load on the replay thread (bca2). Storage is block-linear, but every 16 bytes is still one block.
// That test for blocks [at, end) of the storage: -1 when one has alpha below 255 (or *stop is set: another range found one), else 1
// when any block was not padding, 0 otherwise.
static int alpha_one_range(const uint8_t *p, uint64_t at, uint64_t end, int bw, int bh, volatile int32_t *stop) {
    int any = 0;
    for (uint32_t i = 0; at + 16 <= end; at += 16, i++) {
        if (!(i & 255) && __atomic_load_n(stop, __ATOMIC_RELAXED)) return -1;
        uint64_t lo, hi;
        memcpy(&lo, p + at, 8), memcpy(&hi, p + at + 8, 8);
        if (!lo && !hi) continue;   // layout padding; only zeros: not loaded yet, not opaque
        any = 1;
        // a single partition (or one class) without an alpha mode needs no decode (astc_opaque's test)
        if ((lo & 0x1ff) != 0x1fc && (lo & 0x7ff)) {
            unsigned parts = (unsigned)((lo >> 11) & 3) + 1, cem = 16;
            if (parts == 1) cem = (unsigned)((lo >> 13) & 15);
            else if (((lo >> 23) & 3) == 0) cem = (unsigned)((lo >> 25) & 15);
            if (cem < 16 && !(ASTC_ALPHA_CEM >> cem & 1)) continue;
        }
        if (!astc_block_alpha_one(p + at, (uint32_t)bw, (uint32_t)bh)) return -1;
    }
    return any;
}

// The storage in ALPHA_CHUNK pieces over the texture workers (tex_par.c): the scan was ~66 ms of the course load's 1.5
// s peak on the replay thread (tl-fp1, 16/11/2026). The answer is the serial one: alpha 1 when no piece finds a block
// below it, any block not padding counted over all of them. Replays of four captures (MKW_TEX_PAR=0 against 1,
// 17/11/2026, the same BC1 count and images): 21 -> 8-9 ms (gp397), 19 -> 9 (tt8), 16 -> 8 (title), 11 -> 6 (photo).
// Pieces of 64 KiB and at least 4 of them left most images on the caller (gp397 21 -> 9-11 ms): at 8x8 blocks a
// 1024x1024 image is 256 KiB.
#define ALPHA_CHUNK (16u << 10)
typedef struct {
    const uint8_t *p;
    uint64_t size;
    int bw, bh;
    volatile int32_t stop, any;
} AlphaJob;

static void alpha_one_item(void *ctx, uint32_t i) {
    AlphaJob *J = ctx;
    uint64_t at = (uint64_t)i * ALPHA_CHUNK, end = at + ALPHA_CHUNK < J->size ? at + ALPHA_CHUNK : J->size;
    int r = alpha_one_range(J->p, at, end, J->bw, J->bh, &J->stop);
    if (r < 0) __atomic_store_n(&J->stop, 1, __ATOMIC_RELAXED);
    else if (r) __atomic_store_n(&J->any, 1, __ATOMIC_RELAXED);
}

static int astc_alpha_one(const uint8_t *p, uint64_t size, int bw, int bh) {
    AlphaJob J = {p, size & ~15ull, bw, bh, 0, 0};
    uint64_t n = (J.size + ALPHA_CHUNK - 1) / ALPHA_CHUNK;
    if (n < 2 || n > UINT32_MAX) {
        int r = alpha_one_range(p, 0, J.size, bw, bh, &J.stop);
        return r > 0;
    }
    tex_par_for((uint32_t)n, alpha_one_item, &J);
    return !J.stop && J.any;
}


// The answers kept, in memory and in <game folder>/astc-alpha.bin, by the storage's XXH3 and its block size: the scan
// took 140-241 ms of the replay thread in a load and a race (8 runs, 26/12/2026), for the same textures in every launch.
// From MKW Pit Stop 39877503 and 1014e5c4 (MIT, exploitizm), here with one append-only file of 8 bytes an answer (the
// key, its lowest bit the answer) and both scans behind it. An answer goes in only if the storage hashes the same after
// the scan: the game may be writing it, and a wrong one would stay for every later launch.
// MKW_ALPHA_CACHE=0: every texture scanned; 1 (default). A change of what the scans answer needs a new ALPHA_MAGIC.
#define ALPHA_MAGIC 0x31304148504c414dull   // "MALPHA01"
#define ALPHA_MAX (1u << 20)                // answers: 8 MiB of file
#define ALPHA_SAVE 64                       // new answers per write while the game runs
static struct {
    PlatMutex lock;
    PlatCond idle;              // writing fell to 0
    nvn_hmap have;              // key with the lowest bit clear -> 1 + answer
    uint64_t *rec;              // the same, in the order they came: the file appends from saved
    uint32_t n, cap, saved;
    int state, writing;         // state: 0 not read yet, 1 on, -1 off
    int fresh;                  // no file, or not one of ours: the next write starts it
    char path[PLAT_PATH_MAX * 2];
    int64_t hits, misses, unstable;
    int64_t bytes, ns;          // hashed, and the time it took
} A = {.lock = PLAT_MUTEX_INIT, .have = {.klen = 8}};

static void alpha_add(uint64_t rec) {   // A.lock
    uint64_t key = rec & ~1ull;
    if (A.n >= ALPHA_MAX || nvn_hm_get(&A.have, &key)) return;
    if (A.n == A.cap) {
        uint32_t cap = A.cap ? 2 * A.cap : 1024;
        uint64_t *r = realloc(A.rec, cap * sizeof *r);
        if (!r) return;
        A.rec = r, A.cap = cap;
    }
    A.rec[A.n++] = rec;
    nvn_hm_put(&A.have, &key, (void *)(uintptr_t)(1 + (rec & 1)));
}

static void alpha_load(void) {   // A.lock
    A.state = rt_knob("ALPHA_CACHE", "1") ? 1 : -1;
    if (A.state < 0) return;
    plat_cond_init(&A.idle);
    snprintf(A.path, sizeof A.path, "%s/astc-alpha.bin", cfg_game_dir());
    uint64_t size = 0, magic = 0;
    uint8_t *d = plat_file_read(A.path, &size);
    if (d && size >= 8) memcpy(&magic, d, 8);
    A.fresh = magic != ALPHA_MAGIC;
    for (uint64_t at = 8; !A.fresh && at + 8 <= size; at += 8) {
        uint64_t rec;
        memcpy(&rec, d + at, 8);
        alpha_add(rec);
    }
    free(d);
    // a write cut short left part of an answer at the end, or two games wrote the same ones: written whole next time
    if (!A.fresh && size != 8 + 8ull * A.n) A.fresh = 1;
    A.saved = A.fresh ? 0 : A.n;
    rt_log("vk: ASTC alpha answers: %u read from %s (MKW_ALPHA_CACHE)", A.n, A.path);
}

static void alpha_write(void) {   // A.writing taken; without the lock while it writes
    plat_mutex_lock(&A.lock);
    uint32_t from = A.fresh ? 0 : A.saved, n = A.n - from;
    int fresh = A.fresh;
    uint64_t *copy = malloc((n + 1) * sizeof *copy);
    if (copy) copy[0] = ALPHA_MAGIC, memcpy(copy + 1, A.rec + from, n * sizeof *copy);
    plat_mutex_unlock(&A.lock);
    int ok = 0;
    if (copy && fresh) ok = plat_file_write_atomic(A.path, copy, (n + 1) * sizeof *copy);
    else if (copy) {
        FILE *f = fopen(A.path, "ab");
        if (f) {
            ok = fwrite(copy + 1, sizeof *copy, n, f) == n;
            ok = !fclose(f) && ok;
        }
    }
    free(copy);
    plat_mutex_lock(&A.lock);
    A.saved = from + n;   // a failed write is not tried again at every new answer
    A.fresh = !ok;        // but the next one writes them all
    A.writing = 0;
    plat_cond_broadcast(&A.idle);
    plat_mutex_unlock(&A.lock);
    if (!ok) rt_log("vk: ASTC alpha answers: cannot write %s", A.path);
}

static void alpha_writer(void *arg) {
    (void)arg;
    plat_thread_background();
    alpha_write();
}

// 1 when no texel of the ASTC storage has alpha below 1 (BC1 holds it), 0 otherwise or when it holds nothing yet.
// *hash: that of the whole storage, 0 when it was not taken.
int tex_astc_no_alpha(const uint8_t *p, uint64_t size, int bw, int bh, uint64_t *hash) {
    *hash = 0;
    plat_mutex_lock(&A.lock);
    if (!A.state) alpha_load();
    int on = A.state > 0;
    plat_mutex_unlock(&A.lock);
    if (!on) return astc_opaque(p, size) || astc_alpha_one(p, size, bw, bh);
    uint64_t t0 = plat_now_ns();
    uint64_t h = vk_texpre_hash(p, size), key = (h ^ (uint64_t)(bw << 8 | bh) * 0x9e3779b97f4a7c15ull) & ~1ull;
    *hash = h;
    plat_mutex_lock(&A.lock);
    A.bytes += (int64_t)size, A.ns += (int64_t)(plat_now_ns() - t0);
    int got = (int)(uintptr_t)nvn_hm_get(&A.have, &key);
    if (got) A.hits++;
    else A.misses++;
    if ((A.hits + A.misses) % 1024 == 0)
        rt_log("vk: ASTC alpha answers: %lld known, %lld scanned (%lld of them written meanwhile); %.0f MiB hashed in %.0f ms",
               (long long)A.hits, (long long)A.misses, (long long)A.unstable, (double)A.bytes / 1048576.0, (double)A.ns / 1e6);
    plat_mutex_unlock(&A.lock);
    if (got) return got - 1;
    int one = astc_opaque(p, size) || astc_alpha_one(p, size, bw, bh), write = 0;
    int same = vk_texpre_hash(p, size) == h;
    if (!same) *hash = 0;
    plat_mutex_lock(&A.lock);
    if (same) alpha_add(key | (uint64_t)one);
    else A.unstable++;
    if (!A.writing && A.n - A.saved >= ALPHA_SAVE) A.writing = write = 1;
    plat_mutex_unlock(&A.lock);
    if (write && !plat_thread_spawn(alpha_writer, NULL, "vk alpha cache", 0)) alpha_write();
    return one;
}

// The "ASTC BC1" line's part
void tex_alpha_counts(int64_t *hits, int64_t *misses, int64_t *unstable) {
    plat_mutex_lock(&A.lock);
    *hits = A.hits, *misses = A.misses, *unstable = A.unstable;
    plat_mutex_unlock(&A.lock);
}

// vk_tex_pool_stop: what is not in the file yet, and no writer left.
void tex_alpha_stop(void) {
    plat_mutex_lock(&A.lock);
    while (A.writing) plat_cond_wait(&A.idle, &A.lock);
    int left = A.state > 0 && A.n > A.saved;
    A.writing = left;
    plat_mutex_unlock(&A.lock);
    if (left) alpha_write();
}
