// Page marks: the write tracking of the guest's memory from the marks the lifted code sets (RT_MARK, cpu/cpu.h)
// instead of the OS's write watch (GetWriteWatch, PAGEMAP_SCAN). On Windows the OS query took the replay thread
// 1.2-2.0 ms a frame (100-130 queries over 300-400 MiB, 44 runs of 06/12/2026) and a reset flushes TLBs; on Linux a
// reset write-protects the pages again and the game's next write to each faults. A mark is one byte store after the
// guest's store; reading them is a scan of one byte per 4 KiB page. The idea is Longshot's (builder/rt/a64.h A64_MARK
// and host/rx_backend.c; GPL-3.0, the idea only: docs/project/research.md).
//
// MKW_PAGE_MARKS: 0 the OS answers, the marks are kept and never read; 1 the marks answer, the default on x86-64 with
// no native plugin loaded (default_mode; -1.2 and -1.7 ms a frame on Linux in a four-player race, in-run A/B plain and
// inverted, and medians of 24.3 for 25.9 ms over six runs of one mode each, RX 6700 XT, 22/12/2026; -0.5 and -0.85 ms of
// replay a frame on Windows in a one-player race, i5-8400 and GTX 1050 Ti, plain and inverted, 25/12/2026); ab or ba: the
// marks answer in the B or A blocks of MKW_AB (rt_knob; at each switch the new source reports every page written since
// it last answered, a superset: some pages go up twice once); check: the OS answers, the marks are read and cleared
// alongside, and every page the OS reports that no mark covers is counted (the first ones logged with their address):
// a writer that does not mark, host code writing the guest's memory without mem_mark. A page the OS reported with no
// mark that the GPU's write is then stamped on (mem_marks_covered at its fence) is counted apart: the OS saw the GPU
// write into imported memory before its fence, the marks see it at the fence, so nobody is missing. The table is there
// in every mode: the lifted code always marks. (A trap on such pages, read-only until their next write, failed: the
// GPU driver could no longer import them, and NVIDIA's present crashed, marks-trap 06/12/2026.)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "cpu/cpu.h"
#include "host.h"
#include "platform/platform.h"
#include "memory_int.h"

#define PAGE 0x1000ull
#define MARKS_SIZE (RT_ADDRESS_LIMIT / PAGE)
_Static_assert(RT_MARKS_BASE + MARKS_SIZE <= RT_ADDRESS_LIMIT, "the page marks table needs more than 39 address bits");
_Static_assert(RT_MARKS_BASE + MARKS_SIZE <= RT_KERNEL_BASE || RT_MARKS_BASE >= RT_HOSTFN_BASE + RT_HOSTFN_SIZE,
               "the page marks table overlaps the kernel region or the host functions");

static uint8_t *const marks = (uint8_t *)(uintptr_t)RT_MARKS_BASE;
#define MODE_CHECK RT_KNOB_SPECIAL
static int mode;   // 0 the OS, 1 the marks, 2..5 rt_knob's A/B schedules, 6 check
static uint8_t *missed_tab;   // check: a byte per page reported with no mark, until a GPU stamp or the next window
static uint8_t *seen_tab;     // check: a byte per page reported or marked once since the game was given it
static uint32_t *mark_ms, *os_ms;   // check: when a page's mark was last taken and when the OS last reported it (ms; 0 never)
static uint64_t chk_queries, chk_os_pages, chk_missed, chk_extra, chk_gpu_late, chk_late, chk_pinned, chk_read;
static int64_t chk_open;   // pages in missed_tab: no mark and no stamp came for them since (the whole run)
static PlatMutex chk_lock = PLAT_MUTEX_INIT;
// check: the query ranges with the most pages missed since the last log, and their lowest missed page (chk_lock)
#define TOP_N 12
static struct { uint64_t addr, size, missed, first; } top[TOP_N];
static int ntop;

int mem_marks_init(void) {
    if (!plat_mem_reserve(RT_MARKS_BASE, MARKS_SIZE, 0) || !plat_mem_commit(RT_MARKS_BASE, MARKS_SIZE)) return 0;
    plat_mem_name(marks, MARKS_SIZE, "mkw page marks");
    return 1;
}

// Not on ARM: the mark is a plain store after the guest's, which x86 shows to other threads in that order and ARM may
// not, so a reader could clear the mark, copy the page and miss the bytes.
static const char *default_mode(void) {
#if (defined(__linux__) || defined(_WIN32)) && defined(__x86_64__)
    return "1";
#else
    return "0";
#endif
}

static int by_default;   // MKW_PAGE_MARKS is not set

// A native plugin is about to start. It may write the game's memory through its own pointers (mkw_plugin.h guest_ptr),
// which mark nothing: by default the OS answers then. Before any guest code, so nothing was written that only the marks
// saw. A value the player set stays.
void mem_marks_plugin(void) {
    if (!by_default || !mode) return;
    mode = 0;
    rt_log("mem: a plugin is loaded: the OS answers the write tracking, not the page marks (MKW_PAGE_MARKS)");
}

void mem_marks_config(void) {
    const char *e = cfg_get("MKW_PAGE_MARKS");
    by_default = !e || !*e;
    mode = e && !strcmp(e, "check") ? MODE_CHECK : rt_knob("PAGE_MARKS", default_mode());
    if (mode == MODE_CHECK) missed_tab = plat_mem_alloc_lazy(MARKS_SIZE), seen_tab = plat_mem_alloc_lazy(MARKS_SIZE);
    if (mode == MODE_CHECK) mark_ms = plat_mem_alloc_lazy(4 * MARKS_SIZE), os_ms = plat_mem_alloc_lazy(4 * MARKS_SIZE);
    static const char *const what[] = {"", "answer the write tracking", "answer in the B blocks", "answer in the A blocks",
                                       "answer in the ab2 B blocks", "answer in the ab3 B blocks", "checked against the OS"};
    if (mode) rt_log("mem: page marks %s (MKW_PAGE_MARKS)", what[mode]);
}

static void mark_pages(uint64_t addr, uint64_t n) {
    if (!n || addr >= RT_ADDRESS_LIMIT) return;
    uint64_t last = addr + n - 1 < RT_ADDRESS_LIMIT ? addr + n - 1 : RT_ADDRESS_LIMIT - 1;
    memset(marks + addr / PAGE, 1, last / PAGE - addr / PAGE + 1);
}

// check: the pages of [addr, addr + n) reported with no mark until now, taken off the open ones.
static uint64_t close_missed(uint64_t addr, uint64_t n) {
    if (!missed_tab || !n || addr >= RT_ADDRESS_LIMIT) return 0;
    uint64_t late = 0, last = addr + n - 1 < RT_ADDRESS_LIMIT ? addr + n - 1 : RT_ADDRESS_LIMIT - 1;
    for (uint64_t i = addr / PAGE; i <= last / PAGE; i++)
        if (missed_tab[i] && __atomic_exchange_n(missed_tab + i, 0, __ATOMIC_RELAXED)) late++;
    return late;
}

// A host copy marks once all its bytes are there, so check mode may have reported its first pages with no mark (a file
// read, a zstd decode of some MiB). Closed here and not by the next query over them: there may be none, and a volatile
// region's peek (vk_mem_gen.c) leaves the OS's bit, so the page comes back with its mark beside it. The lifted code's
// stores mark inline (RT_MARK) and never come here; less than a page is no long copy and closes nothing.
void mem_mark(uint64_t addr, uint64_t n) {
    mark_pages(addr, n);
    uint64_t late = missed_tab && n >= PAGE ? close_missed(addr, n) : 0;
    if (!late) return;
    plat_mutex_lock(&chk_lock);
    chk_late += late, chk_open -= (int64_t)late;
    plat_mutex_unlock(&chk_lock);
}

// A write the replay's generation table already took (vk_mem_gen.c written_stamp: the GPU's writes at their fence,
// host copies that call vk_guest_written): it needs no mark, since the table is the only reader of the write tracking,
// and a mark would send the mirror's own bytes up again. Check mode marks it, so the check counts only the writers that
// are in neither, and counts the pages the OS reported before this stamp.
void mem_marks_covered(uint64_t addr, uint64_t n) {
    if (mode != MODE_CHECK || !n || addr >= RT_ADDRESS_LIMIT) return;
    mark_pages(addr, n);
    uint64_t late = close_missed(addr, n);
    if (late) {
        plat_mutex_lock(&chk_lock);
        chk_gpu_late += late, chk_open -= (int64_t)late;
        plat_mutex_unlock(&chk_lock);
    }
}

// check: the pages of [addr, addr + n) the OS already has a write for, before the driver takes them (vk_mem_back.c
// import_host): Windows locks an imported page for writing, which its write watch counts as a write, with the bytes as
// they were. mem_marks_pinned then marks every page that had none, so a writer without a mark from before still shows,
// and a page another thread's query took in the middle of the import counts as marked later. The count first; NULL in
// the other modes, which need nothing: no byte changed.
uint64_t *mem_marks_pin(uint64_t addr, uint64_t n) {
    if (mode != MODE_CHECK) return NULL;
    uint64_t *had = malloc((n / PAGE + 2) * sizeof *had);
    if (had && (had[0] = plat_mem_written(addr, n, had + 1, n / PAGE + 1, 0)) == UINT64_MAX) free(had), had = NULL;
    return had;
}

void mem_marks_pinned(uint64_t *had, uint64_t addr, uint64_t n) {
    if (!had) return;
    uint64_t j = 0, pinned = 0;
    for (uint64_t p = addr; p < addr + n; p += PAGE) {
        while (j < had[0] && had[1 + j] < p) j++;
        if (j == had[0] || had[1 + j] != p) mem_mark(p, 1), pinned++;
    }
    free(had);
    plat_mutex_lock(&chk_lock);
    chk_pinned += pinned;
    plat_mutex_unlock(&chk_lock);
}

// The marked pages of [addr, addr + size) (page aligned), up to max, in address order; reset clears each one reported
// with an exchange, so a mark set meanwhile by a store is never lost (it is either reported now or stays).
static uint64_t marks_written(uint64_t addr, uint64_t size, uint64_t *pages, uint64_t max, int reset) {
    uint64_t got = 0, i = addr / PAGE, end = (addr + size + PAGE - 1) / PAGE;
    while (i < end && got < max) {
        if (!(i & 7) && i + 8 <= end) {   // eight pages at a time while none is marked
            uint64_t w;
            memcpy(&w, marks + i, 8);
            if (!w) { i += 8; continue; }
        }
        if (marks[i]) {
            if (reset) __atomic_exchange_n(marks + i, 0, __ATOMIC_ACQ_REL);
            pages[got++] = i * PAGE;
        }
        i++;
    }
    return got;
}

// check: a page the OS reported and the marks read before it did not have: was it written with no mark? Not when its
// mark is there now: the store came after the marks were read, or its mark follows it (the host's memcpy marks once its
// copy is done), so the query's pages get until `until`.
#define LATE_NS 1000000ull
static int unmarked(uint64_t page, uint64_t until) {
    while (!__atomic_load_n(marks + page / PAGE, __ATOMIC_ACQUIRE))
        if (plat_now_ns() > until) return 1;
    return 0;
}

// check: the marks read now that the OS has no write for. One on a page reported before with no mark is that write's: a
// host copy marks once all its bytes are there, and a query in the middle of a long one (a file read into the game's
// memory) sees its pages first. Not a writer without a mark: the page is reported again with the mark. chk_lock not held.
static void marked_later(const uint64_t *os, uint64_t n_os, const uint64_t *mk, uint64_t n_mk) {
    uint64_t late = 0, j = 0;
    for (uint64_t k = 0; missed_tab && k < n_mk; k++) {
        while (j < n_os && os[j] < mk[k]) j++;
        if (j < n_os && os[j] == mk[k]) continue;
        if (missed_tab[mk[k] / PAGE] && __atomic_exchange_n(missed_tab + mk[k] / PAGE, 0, __ATOMIC_RELAXED)) late++;
    }
    if (!late) return;
    plat_mutex_lock(&chk_lock);
    chk_late += late, chk_open -= (int64_t)late;
    plat_mutex_unlock(&chk_lock);
}

// check: the game gave these pages back (UnmapPhysicalMemory, a smaller heap). They come back as zeros, and nothing the
// GPU holds outlives them: the pools and textures over them went first. So their next first read is one again (zeros).
void mem_marks_dropped(uint64_t addr, uint64_t n) {
    if (mode != MODE_CHECK || !seen_tab || !n || addr >= RT_ADDRESS_LIMIT) return;
    uint64_t last = addr + n - 1 < RT_ADDRESS_LIMIT ? addr + n - 1 : RT_ADDRESS_LIMIT - 1;
    memset(seen_tab + addr / PAGE, 0, last / PAGE - addr / PAGE + 1);
}

// check: a page of zeros in its first report. Windows counts the first access to a committed page as a write, a read too
// (GetWriteWatch, a probe on Windows 11: 512 of 512 pages only read), and the page still holds the zeros it was
// committed with: no byte changed, so no mark is missing. Asked when it is reported, before the game writes it.
static int zeros(uint64_t page) {
    if (!plat_mem_readable(page, PAGE)) return 0;
    const uint64_t *w = (const uint64_t *)(uintptr_t)page;
    unsigned k = 0;
    while (k < PAGE / 8 && !w[k]) k++;
    return k == PAGE / 8;
}

static void check(uint64_t addr, uint64_t size, const uint64_t *os, uint64_t n_os, const uint64_t *mk, uint64_t n_mk) {
    uint64_t missed = 0, opened = 0, matched = 0, rd = 0, first = ~0ull, j = 0, until = plat_now_ns() + LATE_NS;
    uint64_t run_end = 0;
    uint32_t ms = (uint32_t)(plat_now_ns() / 1000000) | 1;
    static uint32_t n_runs;
    marked_later(os, n_os, mk, n_mk);
    for (uint64_t k = 0; k < n_os; k++) {
        while (j < n_mk && mk[j] < os[k]) j++;
        int seen = seen_tab ? __atomic_exchange_n(seen_tab + os[k] / PAGE, 1, __ATOMIC_RELAXED) : 1;
        if (j < n_mk && mk[j] == os[k]) matched++;
        if ((j < n_mk && mk[j] == os[k]) || !unmarked(os[k], until)) continue;
        // A page with no access now: a thread stack's source (memory.c stack_move, svcMapMemory), copied out, which
        // Windows counts as a write, and shut until its bytes come back with a mark. Nobody can read it meanwhile, the
        // GPU's copy neither (319 pages of a Grand Prix's load, 25/12/2026).
        if (!plat_mem_readable(os[k], PAGE) || (!seen && zeros(os[k]))) { rd++; continue; }
        first = os[k] < first ? os[k] : first;
        // The first page of each run, with its bytes now (later the game may have written it, with a mark) and whether a
        // mark was ever taken for it: one taken a moment ago means the OS reported a write twice, not a missing mark.
        if (os[k] != run_end && __atomic_fetch_add(&n_runs, 1, __ATOMIC_RELAXED) < 200) {
            uint64_t w[2] = {0};
            uint32_t m = mark_ms ? mark_ms[os[k] / PAGE] : 0, o = os_ms ? os_ms[os[k] / PAGE] : 0;
            if (plat_mem_readable(os[k], PAGE)) memcpy(w, (const void *)(uintptr_t)os[k], sizeof w);
            rt_log("mem: page marks: %#llx written with no mark (query %#llx+%#llx): %016llx %016llx%s; mark taken %d ms "
                   "ago, reported %d ms ago (-1 never)", (unsigned long long)os[k], (unsigned long long)addr,
                   (unsigned long long)size, (unsigned long long)w[0], (unsigned long long)w[1],
                   !zeros(os[k]) ? "" : seen ? ", all zeros, seen before" : ", all zeros", m ? (int)(ms - m) : -1,
                   o ? (int)(ms - o) : -1);
        }
        run_end = os[k] + PAGE;
        if (missed_tab && !__atomic_exchange_n(missed_tab + os[k] / PAGE, 1, __ATOMIC_RELAXED)) opened++;
        missed++;
    }
    for (uint64_t k = 0; seen_tab && k < n_mk; k++) seen_tab[mk[k] / PAGE] = 1;
    for (uint64_t k = 0; mark_ms && k < n_mk; k++) mark_ms[mk[k] / PAGE] = ms;
    for (uint64_t k = 0; os_ms && k < n_os; k++) os_ms[os[k] / PAGE] = ms;
    plat_mutex_lock(&chk_lock);
    chk_queries++, chk_os_pages += n_os, chk_missed += missed, chk_extra += n_mk - matched, chk_read += rd;
    chk_open += (int64_t)opened;
    if (missed) {
        int i = 0, low = 0;
        while (i < ntop && (top[i].addr != addr || top[i].size != size)) i++;
        if (i == ntop && ntop < TOP_N) top[ntop++] = (typeof(top[0])){addr, size, 0, ~0ull};
        else if (i == ntop) {   // full: the range with the fewest gives its place
            for (int k = 1; k < TOP_N; k++) low = top[k].missed < top[low].missed ? k : low;
            i = low, top[i] = (typeof(top[0])){addr, size, 0, ~0ull};
        }
        top[i].missed += missed;
        if (first < top[i].first) top[i].first = first;   // the lowest missed page of this query
    }
    plat_mutex_unlock(&chk_lock);
}

uint64_t mem_marks_written(uint64_t addr, uint64_t size, uint64_t *pages, uint64_t max, int reset) {
    if (mode != MODE_CHECK && RT_KNOB_ON(mode)) return marks_written(addr, size, pages, max, reset);
    if (mode != MODE_CHECK) return plat_mem_written(addr, size, pages, max, reset);
    // The marks first, then the OS: a store the OS reports came after its last reset, so its mark came after the
    // marks were last cleared and is here or on its way. The other way round, a store between the two had its mark cleared now
    // and was reported by the OS to the next query as written with none: 5 pages a frame of a four-player race
    // (22/12/2026), whose writers all mark.
    // The OS is asked twice, a peek for the check and then the caller's query: Linux's fast reset also reports the pages
    // never touched, once each (linux_mem.c scan_written), up to 53,000 in 60 frames, and the peek leaves them out.
    uint64_t mk_max = size / PAGE + 1, *mk = malloc(2 * mk_max * sizeof *mk), *os = mk ? mk + mk_max : NULL;
    uint64_t m = mk ? marks_written(addr, size, mk, mk_max, reset) : 0;
    uint64_t n_os = mk ? plat_mem_written(addr, size, os, mk_max, 0) : 0;
    uint64_t n = plat_mem_written(addr, size, pages, max, reset);
    if (mk && n != UINT64_MAX && n < max) check(addr, size, os, n_os, mk, m);
    else for (uint64_t i = 0; reset && i < m; i++) mem_mark(mk[i], 1);   // a full answer has pages left past it
    free(mk);
    return n;
}

// Whether a write in [addr, addr+n) has not been reported yet, for a caller that is about to drop the pages and the OS's
// bits with them (memory_spill.c). With the marks alone nothing resets the OS's bits, so every page once written has one:
// asking the OS refused every spill but the pages never written (178 for 560 MiB out in a race, 22/12/2026). In the ab
// and check modes the OS answers the next block or query and its bits must stay.
int mem_marks_pending(uint64_t addr, uint64_t n) {
    uint64_t page;
    return (mode == 1 ? marks_written(addr, n, &page, 1, 0) : plat_mem_written(addr, n, &page, 1, 0)) != 0;
}

void mem_marks_log(void) {
    if (mode != MODE_CHECK) return;
    plat_mutex_lock(&chk_lock);
    rt_log("mem: page marks check: %llu queries, %llu pages the OS reported, %llu of them with no mark (%llu of those "
           "then stamped as the GPU's writes at their fence, %llu marked later by the copy that wrote them), %llu marked the "
           "OS did not report, %llu imported by the driver, %llu only read so far; %lld pages of the run still with no mark",
           (unsigned long long)chk_queries, (unsigned long long)chk_os_pages, (unsigned long long)chk_missed,
           (unsigned long long)chk_gpu_late, (unsigned long long)chk_late, (unsigned long long)chk_extra,
           (unsigned long long)chk_pinned, (unsigned long long)chk_read, (long long)chk_open);
    for (int i = 0; i < ntop; i++) {
        uint64_t still = 0, low = 0;
        for (uint64_t p = top[i].addr / PAGE; missed_tab && p < (top[i].addr + top[i].size) / PAGE; p++)
            if (missed_tab[p] && !still++) low = p * PAGE;
        rt_log("mem: page marks check: query %#llx+%#llx, %llu pages with no mark (lowest %#llx), %llu still (lowest %#llx)",
               (unsigned long long)top[i].addr, (unsigned long long)top[i].size, (unsigned long long)top[i].missed,
               (unsigned long long)top[i].first, (unsigned long long)still, (unsigned long long)low);
        // what its writer left there says who it is: the first words that are not zero
        const uint64_t *w = (const uint64_t *)(uintptr_t)low;
        unsigned k = 0;
        if (!still || !plat_mem_readable(low, PAGE)) continue;
        while (k < PAGE / 8 - 4 && !w[k]) k++;
        rt_log("mem: page marks check: at %#llx: %016llx %016llx %016llx %016llx%s", (unsigned long long)(low + 8 * k),
               (unsigned long long)w[k], (unsigned long long)w[k + 1], (unsigned long long)w[k + 2],
               (unsigned long long)w[k + 3], k == PAGE / 8 - 4 ? " (a page of zeros)" : "");
    }
    chk_queries = chk_os_pages = chk_missed = chk_extra = chk_gpu_late = chk_late = chk_pinned = chk_read = 0, ntop = 0;
    plat_mutex_unlock(&chk_lock);
}
