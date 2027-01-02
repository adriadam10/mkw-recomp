// MKW_CAP_WORDS=FILE (diagnosis, with MKW_CAP_LATE): only what the CPU wrote of each page a capture restores.
// A capture holds whole pages as the game's memory had them, the results the GPU had left there included. With the GPU
// done before each restore (MKW_CAP_SYNC=1) those bytes are in memory already; with the GPU still to do its work
// (MKW_CAP_LATE=1) they are a result it has yet to compute, and its work read them: bushes of one culling run drawn with
// the counts of another in 3 of 6 late replays of build/cap/race, and a leaf a step ahead in build/cap/race2pl, which the
// game would not draw (02/01/2027). So the synchronised replay writes here, for every restore, the words that differ
// from memory once the GPU is done (the CPU's), and the late one writes those alone.
// Some of the GPU's results are others every run (instance records in the order an atomic gave them) and differ too.
// Restored as the CPU's, they were uploaded between the dispatch that writes the records and the draws that read them.
// So a word is the GPU's when its work may write it (the range bound) and changed it since its page's last restore: a
// range is a whole buffer, and the CPU writes in it too (a particle it starts and the GPU moves from then on, without
// which a leaf and an icon were missing in two frames of build/cap/race2pl). A page's first restore has nothing to tell
// by, and is the GPU's. The file is written at the end of the replay, when the ranges are known. Lost in the late
// replay: what the CPU writes over a word the GPU changed in that same frame (f4311 there: two scraps in the air).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cap.h"
#include "host.h"
#include "platform/platform.h"
#include "vk.h"

#define PAGE 4096ull
#define PW (PAGE / 4)   // words of a page
#define PB (PW / 32)    // and of its bits

static FILE *f;
static int writing;
static uint64_t n_words, n_all, n_kept, n_gpu, n_inside;
static uint64_t *page;    // writing: every page restored after the first submission, in order
static uint32_t *gpu;     // and its words the GPU may write in some frame, a bit each
static uint8_t **was;     // the page as its last restore left it (NULL: none yet)
static size_t npage, cpage;
// a restore, its words that differ from memory and, of them, those the GPU left as the restore before did
typedef struct { uint64_t addr, len; uint32_t *cpu, *still; } Rec;
static Rec *rec;
static int nrec, crec;

static void *need(void *p) {
    if (!p) rt_fatal("cap: out of memory (MKW_CAP_WORDS)");
    return p;
}

static int by_addr(const void *a, const void *b) {
    uint64_t x = *(const uint64_t *)a, y = *(const uint64_t *)b;
    return x < y ? -1 : x > y;
}

static int whole(uint64_t addr, uint64_t len) { return addr % PAGE == 0 && len % PAGE == 0; }

// Writing: the pages the capture restores after its first submission.
static void list_pages(const char *capture) {
    CapIn *in = cap_in_open(capture);
    CapHdr h;
    if (!in) rt_fatal("cap: cannot open %s (MKW_CAP_WORDS)", capture);
    for (int sub = 0; cap_in_next(in, &h);) {
        uint64_t a[2];
        sub |= h.type == CAP_SUBMIT;
        if (!sub || (h.type != CAP_MEM && h.type != CAP_ZERO)) continue;
        cap_in_read(in, a, sizeof a);
        if (!whole(a[0], a[1])) continue;
        for (uint64_t p = a[0]; p < a[0] + a[1]; p += PAGE) {
            if (npage == cpage) page = need(realloc(page, (cpage = cpage ? 2 * cpage : 4096) * sizeof *page));
            page[npage++] = p;
        }
    }
    cap_in_close(in);
    if (!npage) return;
    qsort(page, npage, sizeof *page, by_addr);
    size_t k = 1;
    for (size_t i = 1; i < npage; i++)
        if (page[i] != page[k - 1]) page[k++] = page[i];
    npage = k;
    gpu = need(calloc(npage, PB * sizeof *gpu));
    was = need(calloc(npage, sizeof *was));
}

// Any recording thread: a submission's GPU work may write [addr, addr+size).
static void gpu_writes(uint64_t addr, uint64_t size) {
    size_t lo = 0, hi = npage;
    while (lo < hi) {   // the first listed page that ends after addr
        size_t mid = (lo + hi) / 2;
        if (page[mid] + PAGE <= addr) lo = mid + 1;
        else hi = mid;
    }
    for (; lo < npage && page[lo] < addr + size; lo++) {
        uint64_t a = addr > page[lo] ? (addr - page[lo]) / 4 : 0, b = addr + size - page[lo];
        b = b > PAGE ? PW : (b + 3) / 4;
        for (; a < b; a = (a | 31) + 1) {
            uint32_t m = ~0u << a % 32;
            if (b - (a & ~31ull) < 32) m &= ~0u >> (32 - b % 32);
            __atomic_fetch_or(&gpu[lo * PB + a / 32], m, __ATOMIC_RELAXED);
        }
    }
}

void cap_words_open(const char *path, const char *capture, int write) {
    writing = write;
    if (!(f = fopen(path, write ? "wb" : "rb"))) rt_fatal("cap: cannot open %s (MKW_CAP_WORDS)", path);
    if (write) list_pages(capture), vk_mem_gpu_pending_hook = gpu_writes;
}

static uint32_t word_at(const uint8_t *p, uint64_t i) {
    uint32_t v;
    return memcpy(&v, p + 4 * i, 4), v;
}

static size_t page_at(uint64_t a) {
    const uint64_t *at = bsearch(&a, page, npage, sizeof *page, by_addr);
    if (!at) rt_fatal("cap: page %#llx is not one of the capture's (MKW_CAP_WORDS)", (unsigned long long)a);
    return (size_t)(at - page);
}

static void keep_restored(uint64_t addr, uint64_t len) {
    for (uint64_t a = addr; a < addr + len; a += PAGE) {
        size_t k = page_at(a);
        if (!was[k]) was[k] = need(malloc(PAGE));
        memcpy(was[k], (const void *)(uintptr_t)a, PAGE);
    }
}

static void note(const uint8_t *data, uint64_t addr, uint64_t len) {
    mem_untrap(addr, len), cap_mem_commit(addr, len);
    if (nrec == crec) rec = need(realloc(rec, (size_t)(crec = crec ? 2 * crec : 1024) * sizeof *rec));
    Rec *r = &rec[nrec++];
    *r = (Rec){addr, len, need(calloc(len / PAGE, PB * sizeof *r->cpu)), need(calloc(len / PAGE, PB * sizeof *r->cpu))};
    const uint8_t *before = NULL;
    for (uint64_t i = 0; i < len / 4; i++) {
        if (i % PW == 0) before = was[page_at(addr + 4 * i)];
        uint32_t v = word_at((const uint8_t *)(uintptr_t)addr, i);   // the GPU is done
        if (v == (data ? word_at(data, i) : 0)) continue;
        r->cpu[i / 32] |= 1u << i % 32;
        if (before && v == word_at(before, i % PW)) r->still[i / 32] |= 1u << i % 32;
    }
    if (data) cap_mem_restore(data, addr, len);
    else cap_mem_zero(addr, len);
    keep_restored(addr, len);
}

static void use(const uint8_t *data, uint64_t addr, uint64_t len) {
    uint64_t had[2], nb = len / PAGE * PB;
    uint32_t *bits = need(malloc(nb * sizeof *bits));
    if (fread(had, sizeof had, 1, f) != 1 || had[0] != addr || had[1] != len || fread(bits, sizeof *bits, nb, f) != nb)
        rt_fatal("cap: MKW_CAP_WORDS is not of this capture, or of another version: make it again with MKW_CAP_SYNC=1");
    for (uint64_t p = 0; p < len / PAGE; p++) {
        const uint32_t *b = bits + p * PB;
        uint64_t at = addr + p * PAGE, end;
        uint32_t any = 0;
        for (uint64_t k = 0; k < PB; k++) any |= b[k];
        if (!any) {   // nothing of the CPU's: only a page the game had and this process does not
            if (plat_mem_state(at, at + PAGE, &end) < PLAT_PROT_NONE) cap_mem_commit(at, PAGE);
            n_kept++;
            continue;
        }
        mem_untrap(at, PAGE), cap_mem_commit(at, PAGE);
        for (uint64_t i = 0; i < PW; i++) {
            if (!(b[i / 32] >> i % 32 & 1)) continue;
            uint32_t v = data ? word_at(data + p * PAGE, i) : 0;
            memcpy((uint8_t *)(uintptr_t)at + 4 * i, &v, 4), n_words++;
        }
        mem_mark(at, PAGE);
    }
    free(bits);
}

// data (NULL: zeros) at addr. Part of a page is an object the capture wrote by itself (a pool's, cap_record.c): the CPU's.
void cap_words_restore(const uint8_t *data, uint64_t addr, uint64_t len) {
    if (!whole(addr, len)) {
        if (data) cap_mem_restore(data, addr, len);
        else cap_mem_zero(addr, len);
        return;
    }
    if (writing) note(data, addr, len);
    else use(data, addr, len);
    n_all += len / 4;
}

// Where the CPU writes inside what the GPU may write: runs of pages, with the words of all their restores.
static void log_inside(const uint64_t *inside) {
    int left = 40;
    for (size_t i = 0, j; i < npage && left; i = j) {
        uint64_t n = inside[i];
        for (j = i + 1; j < npage && inside[j] && inside[i] && page[j] == page[j - 1] + PAGE; j++) n += inside[j];
        if (n && left--)
            rt_log("cap: the CPU's in a range the GPU may write: %#llx+%#llx, %llu words (MKW_CAP_WORDS)",
                   (unsigned long long)page[i], (unsigned long long)((j - i) * PAGE), (unsigned long long)n);
    }
}

static void write_recs(void) {
    uint64_t *inside = need(calloc(npage + 1, sizeof *inside));
    for (int i = 0; i < nrec; i++) {
        Rec *r = &rec[i];
        uint64_t hdr[2] = {r->addr, r->len}, n = r->len / PAGE;
        for (uint64_t p = 0; p < n; p++) {
            size_t at = page_at(r->addr + p * PAGE);
            for (uint64_t k = 0; k < PB; k++) {
                uint32_t *b = &r->cpu[p * PB + k], may = gpu[at * PB + k], g = may & ~r->still[p * PB + k];
                inside[at] += (uint64_t)__builtin_popcount(*b & may & ~g);
                n_gpu += (uint64_t)__builtin_popcount(*b & g);
                n_words += (uint64_t)__builtin_popcount(*b &= ~g);
            }
        }
        if (fwrite(hdr, sizeof hdr, 1, f) != 1 || fwrite(r->cpu, PB * sizeof *r->cpu, n, f) != n)
            rt_fatal("cap: cannot write MKW_CAP_WORDS");
        free(r->cpu), free(r->still);
    }
    log_inside(inside);
    for (size_t i = 0; i < npage; i++) n_inside += inside[i], free(was[i]);
    free(inside), free(rec), rec = NULL, nrec = crec = 0;
}

void cap_words_close(void) {
    if (!f) return;
    if (writing) vk_mem_gpu_pending_hook = NULL, write_recs();
    if (fclose(f)) rt_fatal("cap: cannot write MKW_CAP_WORDS");
    f = NULL;
    rt_log("cap: %s: %llu of the %llu words restored were the CPU's, %llu of them in a range the GPU may write; that "
           "differ and the GPU changes: %llu; pages left alone: %llu (MKW_CAP_WORDS)", writing ? "written" : "used",
           (unsigned long long)n_words, (unsigned long long)n_all, (unsigned long long)n_inside, (unsigned long long)n_gpu, (unsigned long long)n_kept);
}
