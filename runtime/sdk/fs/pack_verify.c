// mkw --verify PACKAGE|ROMFS: every file of a packed dump (.nup or .nx, pack.h) read back whole, and each of the game's own
// zstd files in it (`*.zs`) decompressed and checked against its frame (size, and checksum when it has one). Prints
// "verify: N files, B bytes, K damaged in S s", a "damaged: NAME (why)" line for each bad one (the first 50), and
// "progress DONE TOTAL" (bytes) about every 1 % for the setup's bar; exits 1 when any is damaged.
// Why: a copy cut short or damaged on the way crashed far from its cause: a .nup entry that does not decompress stops
// the game when a course loads (#684, `TerrainArc/.../65000000BC.water.extm`), and a damaged
// `general_format.Product_180.sarc.zs` crashes after Play at main+0xb879f0 (#404). The setup checked only the file
// count (gamesource.py), so these passed.
// ROMFS, the romfs/ folder of a loose copy: only the .zs files of LOOSE_DIRS, which the game reads before the title (27
// in 1.8.0): #404's copy was a loose one. Its 206 000 files read whole would take minutes on a hard disk. Mals, read
// then too, has no .zs (plain .msarc).
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <zstd.h>

#include "pack.h"
#include "platform/platform.h"

#define MAX_LISTED 50

typedef struct {
    Pack *p;
    const PackEntry *e[2];
    size_t n[2];
    volatile int64_t next, done_bytes, bad;
    PlatMutex lock;   // the printed lines
    uint64_t total, shown;
} Job;

static const char *zs_check(const uint8_t *data, uint64_t size) {   // NULL when the frame decompresses whole
    ZSTD_DCtx *z = ZSTD_createDCtx();
    static __thread uint8_t out[1 << 17];
    ZSTD_inBuffer in = {data, size, 0};
    unsigned long long want = ZSTD_getFrameContentSize(data, size);
    unsigned long long got = 0;
    size_t r = 1;
    while (in.pos < in.size && r) {
        ZSTD_outBuffer o = {out, sizeof out, 0};
        r = ZSTD_decompressStream(z, &o, &in);
        if (ZSTD_isError(r)) break;
        got += o.pos;
    }
    ZSTD_freeDCtx(z);
    if (ZSTD_isError(r)) return ZSTD_getErrorName(r);
    if (r) return "cut short";
    if (want != ZSTD_CONTENTSIZE_UNKNOWN && want != ZSTD_CONTENTSIZE_ERROR && got != want) return "wrong size";
    return NULL;
}

static int ends_zs(const char *name) {
    size_t n = strlen(name);
    return n > 3 && !strcmp(name + n - 3, ".zs");
}

static void worker(void *arg) {
    Job *j = arg;
    for (;;) {
        int64_t i = plat_add64(&j->next, 1) - 1;
        int part = i < (int64_t)j->n[0] ? 0 : 1;
        size_t k = (size_t)(part ? i - (int64_t)j->n[0] : i);
        if (part && k >= j->n[1]) return;
        const PackEntry *e = &j->e[part][k];
        uint8_t *data = pack_read_whole(j->p, e);
        const char *why = !data ? "does not read back" : ends_zs(e->name) ? zs_check(data, e->size) : NULL;
        free(data);
        if (why) {
            plat_add64(&j->bad, 1);
            plat_mutex_lock(&j->lock);
            if (j->shown++ < MAX_LISTED) printf("damaged: %s/%s (%s)\n", part ? "romfs" : "exefs", e->name, why);
            plat_mutex_unlock(&j->lock);
        }
        int64_t was = plat_add64(&j->done_bytes, (int64_t)e->size) - (int64_t)e->size;
        uint64_t step = j->total / 100 + 1;
        if ((uint64_t)was / step != ((uint64_t)was + e->size) / step) {
            plat_mutex_lock(&j->lock);
            printf("progress %" PRIu64 " %" PRIu64 "\n", (uint64_t)was + e->size, j->total);
            fflush(stdout);
            plat_mutex_unlock(&j->lock);
        }
    }
}

static const char *const LOOSE_DIRS[] = {"System", "Shader", "Effect"};

typedef struct { const char *top, *rel; uint64_t files, bytes, bad; } Loose;

static int loose_entry(const PlatDirEntry *e, void *ctx) {   // every .zs under top/rel; hidden files are not the game's
    Loose *l = ctx;
    if (e->hidden || (!e->dir && !ends_zs(e->name))) return 1;
    char rel[1024], path[4096];
    snprintf(rel, sizeof rel, "%s/%s", l->rel, e->name);
    snprintf(path, sizeof path, "%s/%s", l->top, rel);
    if (e->dir) {
        const char *up = l->rel;
        l->rel = rel;
        plat_dir_list(path, loose_entry, l);
        l->rel = up;
        return 1;
    }
    uint64_t size = 0;
    uint8_t *data = plat_file_read(path, &size);
    const char *why = !data ? "does not read back" : zs_check(data, size);
    free(data);
    l->files++, l->bytes += size;
    if (why && l->bad++ < MAX_LISTED) printf("damaged: romfs/%s (%s)\n", rel, why);
    return 1;
}

static int verify_loose(const char *romfs) {
    Loose l = {.top = romfs};
    double t0 = (double)plat_now_ms();
    for (size_t i = 0; i < sizeof LOOSE_DIRS / sizeof *LOOSE_DIRS; i++) {
        char dir[4096];
        snprintf(dir, sizeof dir, "%s/%s", romfs, LOOSE_DIRS[i]);
        l.rel = LOOSE_DIRS[i];
        plat_dir_list(dir, loose_entry, &l);
    }
    printf("verify: %" PRIu64 " files, %" PRIu64 " bytes, %" PRIu64 " damaged in %.1f s\n", l.files, l.bytes, l.bad,
           ((double)plat_now_ms() - t0) / 1e3);
    return l.bad ? 1 : 0;
}

int pack_verify_main(int argc, char **argv) {
    if (argc < 1) {
        fprintf(stderr, "usage: mkw --verify PACKAGE|ROMFS\n");
        return 2;
    }
    if (plat_dir_exists(argv[0])) return verify_loose(argv[0]);
    static Job j;
    j.p = pack_open(argv[0]);
    if (!j.p) {
        fprintf(stderr, "verify: %s is not a readable .nup or .nx package (see the log)\n", argv[0]);
        return 1;
    }
    plat_mutex_init(&j.lock);
    for (int part = 0; part < 2; part++) {
        j.n[part] = pack_entries(j.p, part, &j.e[part]);
        for (size_t i = 0; i < j.n[part]; i++) j.total += j.e[part][i].size;
    }
    double t0 = (double)plat_now_ms();
    int nt = (int)plat_cpu_count();
    nt = nt < 1 ? 1 : nt > 16 ? 16 : nt;
    PlatThread *t[16];
    for (int i = 0; i < nt; i++) t[i] = plat_thread_new(worker, &j, "verify");
    for (int i = 0; i < nt; i++)
        if (t[i]) plat_thread_join(t[i]);
        else worker(&j);
    printf("verify: %zu files, %" PRIu64 " bytes, %" PRId64 " damaged in %.1f s\n", j.n[0] + j.n[1], j.total, j.bad,
           ((double)plat_now_ms() - t0) / 1e3);
    return j.bad ? 1 : 0;
}
