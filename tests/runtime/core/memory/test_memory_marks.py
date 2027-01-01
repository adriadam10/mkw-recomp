"""Page marks (MKW_PAGE_MARKS, runtime/core/memory/memory_marks.c) without the game: every store the lifter makes
marks each 4 KiB page it changes, and the table's reader gives back exactly the marked pages.

Why: with the marks answering the write tracking, a page written with no mark is never sent to the GPU again (stale
geometry or textures). On 06/12/2026 the check mode (MKW_PAGE_MARKS=check) took thirteen game runs, ~30 s of each only
to reach the race, one retouch at a time. Here, in seconds:
- the lifter (recomp/lifter.py) on random words of the load/store group and DC ZVA, as the x86 build lifts them
  (simd='c'), each run on random registers with the base pointing into a test buffer: every page whose bytes changed
  has its mark (RT_MARK, runtime/cpu/cpu.h, counted by the harness). A control store without a mark must be caught.
- mem_mark and marks_written cut out of runtime/core/memory/memory_marks.c (tests/_lib/srccut.py): ranges across
  pages, the address limit, pages in order, max, a reset that clears only what it reported, the eight-page skip.
- every kernel write into the guest's memory (mem_io_begin .. mem_io_end) marks its pages.
- MKW_PAGE_MARKS=check: a writer without a mark is counted; a store racing with the query is not, nor a page Windows
  reports for its first read, nor one with no access (a thread stack's source, copied out).
- the marks answer by default on x86-64 only (Linux and Windows), and not once a native plugin is loaded; a value set by hand stays.
- a write not reported yet (memory_spill.c) is asked of the marks when they answer alone, else of the OS, whose bits then
  still matter: with the marks nothing resets the OS's, and every spill was refused.
Not covered: host code that writes the guest's memory without mem_mark (the writers check mode still finds in the load).

Usage: uv run pytest tests/runtime/core/memory/test_memory_marks.py
"""

from __future__ import annotations

import random
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/cpu"), str(ROOT / "tests/_lib")]
pytest.importorskip("capstone")
import srccut  # noqa: E402
from lifter import Lifter, Unsupported  # noqa: E402
from memop import mem_operand, shape  # noqa: E402

SOURCE = ROOT / "runtime/core/memory/memory_marks.c"
WORDS, PER_SHAPE, RUNS, SEED = 30000, 3, 6, 6122026
# Atomics and exclusives fault on ARM when not naturally aligned (the game never crosses a page with one): their base
# stays aligned in every run, so they mark only their first byte's page (cpu.h)
ALIGNED = re.compile(r"^(ld(add|clr|eor|set|smax|smin|umax|umin)|st(add|clr|eor|set|smax|smin|umax|umin)|swp|casp?|"
                     r"ld[a]?x[rp]|st[l]?x[rp])")  # fmt: skip
DC_ZVA = 0xD50B7420  # | Rt

HARNESS = r"""
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include "cpu.h"
#include "simd.h"
/* The base sits 16 KiB in: scaled offsets reach +64 KiB (a Q register at #4095), pairs and unscaled -8 KiB */
#define MEM (128 * 1024)
#define BASE (16 * 1024)
_Alignas(4096) static uint8_t lift_mem[MEM], before[MEM];
static uint8_t marked[MEM / 4096];
static void mark(uint64_t a) {
    uint64_t o = a - (uint64_t)(uintptr_t)lift_mem;
    if (o < MEM) marked[o >> 12] = 1;
}
/* Every store of the lifted code marks through this macro (cpu.h ST*, atomics, the lifter's own RT_MARK) */
#undef RT_MARK
#define RT_MARK(a) mark((uint64_t)(a))
%(fns)s
typedef struct { void (*fn)(Cpu *); int base, index; long disp; int aligned; } Case;
static const Case cases[] = { %(cases)s };
#ifdef _WIN32
static jmp_buf jb;
#define SETJMP(b) setjmp(b)
#define LONGJMP(b) longjmp(b, 1)
#else
static sigjmp_buf jb;
#define SETJMP(b) sigsetjmp(b, 1)
#define LONGJMP(b) siglongjmp(b, 1)
#endif
static void on_fault(int s) { (void)s; LONGJMP(jb); }
static uint64_t rng = 88172645463325252ull;
static uint64_t rnd(void) { rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17; return rng; }
static Cpu c;
int main(int argc, char **argv) {
    int runs = argc > 1 ? atoi(argv[1]) : 4;
    for (int k = 0; k < (int)(sizeof cases / sizeof cases[0]); k++) {
        int wrote = 0, faulted = 0, missed = 0;
        for (int r = 0; r < runs; r++) {
            for (int i = 0; i < MEM; i += 8) { uint64_t v = rnd(); memcpy(lift_mem + i, &v, 8); }
            memcpy(before, lift_mem, MEM);
            memset(&c, 0, sizeof c);
            for (int i = 0; i < 31; i++) c.x[i] = rnd();
            for (int i = 0; i < 32; i++) c.v[i] = (__uint128_t)rnd() << 64 | rnd();
            uint64_t mid = (uint64_t)(uintptr_t)lift_mem + BASE;
            c.sp = mid + 16 * (rnd() %% 64);
            /* Even runs: an aligned base. Odd runs: the access 1-15 bytes before a page's end, so a store that crosses
               into the next page has to mark both (RT_MARK_N) */
            int edge = r & 1 && !cases[k].aligned;
            uint64_t a = edge ? mid + 4096 * (1 + rnd() %% 4) - cases[k].disp - (1 + rnd() %% 15)
                               : mid + 16 * (rnd() %% 64);
            if (cases[k].base == 31) c.sp = a;
            else if (cases[k].base >= 0) c.x[cases[k].base] = a;
            if (cases[k].index >= 0 && cases[k].index != cases[k].base) c.x[cases[k].index] = edge ? 0 : rnd() %% 256;
            memset(marked, 0, sizeof marked);
            signal(SIGSEGV, on_fault);
#ifdef SIGBUS
            signal(SIGBUS, on_fault);
#endif
            if (SETJMP(jb)) { faulted++; continue; }
            cases[k].fn(&c);
            for (int p = 0; p < MEM / 4096; p++)
                if (memcmp(lift_mem + p * 4096, before + p * 4096, 4096)) wrote = 1, missed += !marked[p];
        }
        printf("%%d %%d %%d %%d\n", k, wrote, faulted, missed);
    }
    return 0;
}
"""
# Controls: a raw store must be caught, the marked one (ST32, cpu.h) must pass
CONTROLS = [
    ("control: store without a mark", "*(volatile uint32_t *)(uintptr_t)c->x[0] = 0xdeadbeefu;", 0),
    ("control: ST32", "ST32(c->x[0], 0xdeadbeefu);", 0),
]


def store_cases() -> list[tuple[str, str, int, int, int, int]]:
    """(name, C, base, index, displacement, aligned) of random load/store-group words the lifter makes plain C of, and DC ZVA."""
    from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

    cs, lift, rng = Cs(CS_ARCH_ARM64, CS_MODE_ARM), Lifter(0, "c"), random.Random(SEED)
    words = [DC_ZVA | rt for rt in (0, 3, 17)]
    words += [(rng.getrandbits(32) | 1 << 27) & ~(1 << 25) for _ in range(WORDS)]  # op0 x1x0: loads and stores
    out, by_shape = [], {}
    for w in words:
        ins = next(cs.disasm(w.to_bytes(4, "little"), 0x1000), None)
        if ins is None or ins.mnemonic.startswith("prfm"):
            continue
        try:
            li = lift.lift(w, 0x1000)
        except Unsupported:
            continue
        except Exception:  # noqa: BLE001 -- lift_coverage.py lists the lifter's errors
            continue
        if li.kind != "op" or "rt_" in li.code:
            continue
        base, index, disp = (w & 31, None, 0) if (w & ~31) == DC_ZVA else mem_operand(w)
        if base is None:
            continue
        key = shape(f"{ins.mnemonic} {ins.op_str}")
        if by_shape.setdefault(key, 0) >= PER_SHAPE:  # a few words of each form keep the build to seconds
            continue
        by_shape[key] += 1
        out.append(
            (
                f"{w:08x} {ins.mnemonic} {ins.op_str}",
                li.code,
                base,
                -1 if index is None else index,
                disp,
                int(bool(ALIGNED.match(ins.mnemonic))),
            )
        )
    return out


@pytest.fixture(scope="module")
def results(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[str, int, int, int]]:
    cases = [(n, code, base, -1, 0, 0) for n, code, base in CONTROLS] + store_cases()
    fns = "\n".join(f"static void t{k}(Cpu *c) {{ {code} }}" for k, (_, code, *_) in enumerate(cases))
    table = ", ".join(f"{{t{k}, {b}, {i}, {d}L, {al}}}" for k, (_, _, b, i, d, al) in enumerate(cases))
    tmp = tmp_path_factory.mktemp("lift_marks")
    flags = (
        "-std=gnu11",
        "-O1",
        "-fno-strict-aliasing",
        "-march=x86-64-v3",
        "-w",
        f"-I{ROOT / 'runtime/cpu'}",
        f"-I{ROOT / 'runtime'}",
        f"-I{ROOT / 'runtime/core'}",
    )
    exe = srccut.build(tmp, HARNESS % {"fns": fns, "cases": table}, {}, "lift_marks", flags, srccut.project_clang(tmp))
    out = srccut.run(exe, str(RUNS))
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
    rows = [tuple(int(x) for x in ln.split()) for ln in out.stdout.splitlines()]
    assert len(rows) == len(cases), f"{len(rows)} of {len(cases)} cases ran:\n{out.stderr[-2000:]}"
    return [(cases[k][0], wrote, faulted, missed) for k, wrote, faulted, missed in rows]


def test_controls(results: list[tuple[str, int, int, int]]) -> None:
    (_, w0, f0, m0), (_, w1, f1, m1) = results[:2]
    assert w0 and not f0 and m0 == RUNS, "a store without a mark went unseen: the check checks nothing"
    assert w1 and not f1 and m1 == 0, "ST32 left its page unmarked"


def test_every_lifted_store_marks_its_pages(results: list[tuple[str, int, int, int]]) -> None:
    stores = results[len(CONTROLS) :]
    wrote = [r for r in stores if r[1]]
    assert len(wrote) >= 200, f"only {len(wrote)} of {len(stores)} cases wrote memory: the words miss the stores"
    missed = [f"{name}: {m} of {RUNS} runs" for name, _, _, m in stores if m]
    assert not missed, "stores that leave a changed page unmarked:\n" + "\n".join(missed[:30])
    faulted = [r for r in stores if r[2] == RUNS]
    assert len(faulted) <= len(stores) // 10, f"{len(faulted)} cases always faulted: {[r[0] for r in faulted[:5]]}"


MARKS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define PAGE 0x1000ull
#define RT_ADDRESS_LIMIT (64 * PAGE)
static uint8_t marks[64];
#define mem_mark mark_pages                    /* what mem_mark does outside check mode */
#include "marks.inc"
static uint64_t got[64];
static int bad;
#define CHECK(x) do { if (!(x)) printf("FAIL line %d: %s\n", __LINE__, #x), bad++; } while (0)
int main(void) {
    mem_mark(0x1ffe, 4);                       /* across pages 1 and 2 */
    CHECK(marks[1] && marks[2] && !marks[0] && !marks[3]);
    mem_mark(0x3000, 0);                       /* nothing */
    CHECK(!marks[3]);
    mem_mark(62 * PAGE, 8 * PAGE);             /* clamped at the limit */
    CHECK(marks[62] && marks[63]);
    mem_mark(70 * PAGE, 1);                    /* past the limit: ignored */
    mem_mark(9 * PAGE + 5, 1);                 /* inside an eight-page group not at its start */
    uint64_t n = marks_written(0, 64 * PAGE, got, 64, 0);
    CHECK(n == 5 && got[0] == PAGE && got[1] == 2 * PAGE && got[2] == 9 * PAGE && got[4] == 63 * PAGE);
    CHECK(marks[1]);                           /* no reset: still marked */
    n = marks_written(0, 64 * PAGE, got, 2, 1);   /* max 2, reset: only those two cleared */
    CHECK(n == 2 && !marks[1] && !marks[2] && marks[9]);
    n = marks_written(8 * PAGE, 3 * PAGE, got, 64, 1);   /* a range starting on a group, shorter than eight */
    CHECK(n == 1 && got[0] == 9 * PAGE && !marks[9]);
    n = marks_written(0, 64 * PAGE, got, 64, 0);
    CHECK(n == 2 && got[0] == 62 * PAGE);
    printf(bad ? "bad\n" : "ok\n");
    return bad;
}
"""


def test_marks_table_reader(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "static void mark_pages(") + srccut.function(SOURCE, "static uint64_t marks_written(")
    exe = srccut.build(tmp_path, MARKS, {"marks.inc": cut}, "marks", ("-std=gnu11", "-Wall", "-Werror"))
    out = srccut.run(exe)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), out.stdout + out.stderr


# The kernel's writes (file reads, socket receives, eventfd counters, random bytes) run no lifted store. Only the file
# reads marked their pages, each by itself.
IO = r"""
#include <stdint.h>
#include <stdio.h>
#define PAGE 0x1000ull
#define plat_mutex_lock(m) ((void)0)
#define plat_mutex_unlock(m) ((void)0)
#define mem_commit_range(a, n) ((void)0)
#define nvn2_write_watch_kernel nvn2_ww_kernel   /* the cut declares it */
static void nvn2_ww_kernel(uint64_t a, uint64_t n) { (void)a, (void)n; }
#define thaw_range_locked(a, n, why) ((void)0)
static uint64_t mark_lo, mark_hi;
static void mem_mark(uint64_t a, uint64_t n) { mark_lo = a, mark_hi = a + n; }
#include "io.inc"
int main(void) {
    mem_io_begin(0x5ff0, 0x20);
    int before = mark_hi != 0;                 /* a mark now could be taken before the bytes are there */
    mem_io_end(0x5ff0, 0x20);
    printf("%d %#llx %#llx\n", before, (unsigned long long)mark_lo, (unsigned long long)mark_hi);
    return 0;
}
"""


def test_a_kernel_write_marks_its_pages_when_it_returns(tmp_path: Path) -> None:
    memory = ROOT / "runtime/core/memory/memory.c"
    cut = srccut.between(memory, "#define IO_N 64", "void mem_io_begin(")
    cut += srccut.function(memory, "void mem_io_begin(") + srccut.function(memory, "void mem_io_end(")
    out = srccut.run(srccut.build(tmp_path, IO, {"io.inc": cut}, "io", ("-std=gnu11", "-Wall")))
    assert out.stdout.split() == ["0", "0x5ff0", "0x6010"], out.stdout + out.stderr


# MKW_PAGE_MARKS=check against a stand-in for the OS's write watch. On 22/12/2026 it reported 5 unmarked pages a frame of
# a four-player race on Linux whose writers all marked: it read the marks after the OS, so a store in between had its
# mark cleared by one query and was reported by the OS to the next.
CHECK = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define PAGE 0x1000ull
#define RT_ADDRESS_LIMIT (64 * PAGE)
#define MODE_CHECK 6
#define RT_KNOB_ON(m) ((m) == 1)
#define TOP_N 12
#define rt_log(...) ((void)0)
#define plat_mutex_lock(m) ((void)0)
#define plat_mutex_unlock(m) ((void)0)
static uint8_t marks[64], written[64], touched[64];
static uint8_t missed_pages[64], *missed_tab = missed_pages, seen_pages[64], *seen_tab = seen_pages;
static uint32_t *mark_ms, *os_ms;
static int mode = MODE_CHECK, ntop;
static uint64_t chk_queries, chk_os_pages, chk_missed, chk_extra, chk_late, chk_pinned, chk_read, now, late_page;
static uint64_t zero_page;
static int zeros(uint64_t page) { return page == zero_page * PAGE; }
static uint64_t shut_page;
#define plat_mem_readable(p, n) ((p) != shut_page * PAGE || !shut_page)
/* the pages have no bytes here: the check's log line copies none */
static void copy(void *d, const void *s, size_t n) { if ((uintptr_t)s >= 64 * PAGE) memcpy(d, s, n); }
#define memcpy copy
static int64_t chk_open;
static struct { uint64_t addr, size, missed, first; } top[TOP_N];
static void (*before_os)(void), (*after_os)(void);
/* the clock moves 1 us a call; a copy still running marks its page at the 100th */
static uint64_t plat_now_ns(void) { if (late_page && now > 100000) marks[late_page] = 1; return now += 1000; }
static uint64_t plat_mem_written(uint64_t a, uint64_t n, uint64_t *pages, uint64_t max, int reset) {
    if (before_os) before_os();
    /* a reset reports never-touched pages too, a peek does not */
    uint64_t got = 0;
    for (uint64_t i = a / PAGE; i < (a + n) / PAGE && got < max; i++)
        if (written[i] && (reset || touched[i])) pages[got++] = i * PAGE, written[i] = reset ? 0 : 1;
    if (after_os) after_os();
    return got;
}
#include "check.inc"
static uint64_t got[64];
static int bad;
#define EXPECT(x) do { if (!(x)) printf("FAIL line %d: %s\n", __LINE__, #x), bad++; } while (0)
static void store(uint64_t p) { written[p] = touched[p] = 1; }
static void store5(void) { store(5), mem_mark(5 * PAGE, 1); }
static uint64_t query(void) { chk_missed = 0; mem_marks_written(0, 64 * PAGE, got, 64, 1); return chk_missed; }
int main(void) {
    store5();
    EXPECT(query() == 0 && !marks[5]);
    before_os = store5;                        /* between the marks and the OS */
    EXPECT(query() == 0);
    before_os = NULL, after_os = store5;       /* after the OS: the next query's */
    EXPECT(query() == 0);
    after_os = NULL;
    EXPECT(query() == 0);
    store(7);                                  /* the writer the check is for */
    EXPECT(query() == 1 && top[0].first == 7 * PAGE);
    written[9] = 1;                            /* never touched: Linux's fast scan reports it once */
    EXPECT(query() == 0);
    now = 0, late_page = 11, store(11);        /* the mark follows the store */
    EXPECT(query() == 0);
    late_page = 0, query();
    EXPECT(chk_open == 1 && chk_late == 0);    /* page 7's writer */
    store(30), store(31);                      /* a long copy, a query in its middle */
    EXPECT(query() == 2 && chk_open == 3);
    mem_mark(30 * PAGE, 2 * PAGE);             /* it ends and marks */
    EXPECT(query() == 0 && chk_open == 1 && chk_late == 2 && !missed_pages[30]);
    store(7);                                  /* still no mark: counted again, one page */
    EXPECT(query() == 1 && chk_open == 1 && missed_pages[7]);
    for (int i = 20; i < 24; i++) store((uint64_t)i), mem_mark((uint64_t)i * PAGE, 1);
    mem_marks_written(0, 64 * PAGE, got, 2, 1);   /* full: pages left past it keep their marks */
    EXPECT(query() == 0);
    store(40);                                 /* a writer without a mark, then the driver imports pages 39-42 */
    uint64_t *had = mem_marks_pin(39 * PAGE, 4 * PAGE);
    for (int i = 39; i < 43; i++) store((uint64_t)i);
    mem_marks_pinned(had, 39 * PAGE, 4 * PAGE);
    EXPECT(chk_pinned == 3 && query() == 1 && missed_pages[40]);
    int64_t open = chk_open;
    had = mem_marks_pin(50 * PAGE, 2 * PAGE);  /* another thread's query while the driver imports */
    store(50), store(51);
    EXPECT(query() == 2 && chk_open == open + 2);
    mem_marks_pinned(had, 50 * PAGE, 2 * PAGE);
    EXPECT(query() == 0 && chk_open == open);
    open = chk_open, zero_page = 60;           /* Windows reports a page only read, still zeros */
    store(60);
    EXPECT(query() == 0 && chk_read == 1 && chk_open == open);
    store(60);                                 /* zeros again later: someone cleared it with no mark */
    EXPECT(query() == 1 && chk_read == 1 && chk_open == open + 1);
    zero_page = 61, store(61), mem_mark(61 * PAGE, 1);   /* written with a mark, then cleared without one */
    EXPECT(query() == 0);
    store(61);
    EXPECT(query() == 1 && chk_read == 1);
    mem_marks_dropped(61 * PAGE, PAGE), store(61);   /* given back and mapped again: its first read is one more */
    EXPECT(query() == 0 && chk_read == 2);
    open = chk_open, chk_late = 0;             /* a long copy seen by a peek, which leaves the OS's bits */
    store(44), store(45), store(46);
    mem_marks_written(0, 64 * PAGE, got, 64, 0);
    EXPECT(chk_open == open + 3);
    mem_mark(44 * PAGE, 2 * PAGE);             /* closed at its end, whether or not a query comes again */
    EXPECT(chk_open == open + 1 && chk_late == 2 && missed_pages[46]);
    mem_mark(46 * PAGE, 8);                    /* a small host write is not the copy that wrote the page */
    EXPECT(chk_open == open + 1 && chk_late == 2);
    query();
    EXPECT(missed_pages[46]);                  /* a mark that came later does not hide the writer that had none */
    shut_page = 47, store(47), chk_read = 0;   /* a stack's source: read to copy it, then no access */
    EXPECT(query() == 0 && chk_read == 1 && !missed_pages[47]);
    shut_page = 0, store(47);                  /* open again and written with no mark: a writer */
    EXPECT(query() == 1 && missed_pages[47]);
    mode = 1;                                  /* the marks answer: nothing to do */
    EXPECT(!mem_marks_pin(39 * PAGE, 4 * PAGE));
    printf(bad ? "bad\n" : "ok\n");
    return bad;
}
"""


def test_check_mode_counts_only_writers_without_a_mark(tmp_path: Path) -> None:
    signatures = ("static void mark_pages(", "static uint64_t close_missed(", "void mem_mark(",
                  "static uint64_t marks_written(", "static int unmarked(", "static void marked_later(",
                  "void mem_marks_dropped(", "static void check(", "uint64_t *mem_marks_pin(", "void mem_marks_pinned(",
                  "uint64_t mem_marks_written(")  # fmt: skip
    cut = "#define LATE_NS 1000000ull\n" + "".join(srccut.function(SOURCE, f) for f in signatures)
    exe = srccut.build(tmp_path, CHECK, {"check.inc": cut}, "check", ("-std=gnu11", "-Wall"))
    out = srccut.run(exe)
    assert out.returncode == 0 and out.stdout.strip().endswith("ok"), out.stdout + out.stderr


CONFIG = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define MODE_CHECK 6
#define MARKS_SIZE 1
#define rt_log(...) ((void)0)
#define plat_mem_alloc_lazy(n) NULL
static const char *value;
static int mode;
static uint8_t *missed_tab, *seen_tab;
static uint32_t *mark_ms, *os_ms;
static const char *cfg_get(const char *k) { return strcmp(k, "MKW_PAGE_MARKS") ? NULL : value; }
#include "knob.inc"
#include "config.inc"
int main(void) {
    static const char *const v[] = {NULL, "", "0", "1", "ab", "ba", "ab2", "ab3", "check"};
    for (int i = 0; i < 9; i++) {
        value = v[i];
        mem_marks_config();
        int before = mode;
        mem_marks_plugin();
        printf("%d%d ", before, mode);
    }
    return 0;
}
"""


@pytest.mark.parametrize("host", ["linux x86", "linux arm", "windows x86", "windows arm"])
def test_the_default_by_host_and_with_a_plugin(tmp_path: Path, host: str) -> None:
    cut = "".join(
        srccut.function(SOURCE, f)
        for f in ("static const char *default_mode(", "void mem_marks_plugin(", "void mem_marks_config(")
    )
    cut = cut.replace("void mem_marks_plugin(", "static int by_default;\nvoid mem_marks_plugin(", 1)
    oses = (("__linux__", host.startswith("linux")), ("_WIN32", host.startswith("windows")))
    for macro, on in (*oses, ("__x86_64__", host.endswith("x86"))):
        cut = cut.replace(f"defined({macro})", "1" if on else "0")
    perf = ROOT / "runtime/core/diag/perf.c"
    knob = srccut.function(perf, "int rt_ab_mode(") + srccut.function(perf, "int rt_knob(")
    out = srccut.run(srccut.build(tmp_path, CONFIG, {"config.inc": cut, "knob.inc": knob}))
    default = "10 10" if host.endswith("x86") else "00 00"
    assert out.stdout.strip() == f"{default} 00 11 22 33 44 55 66", out.stderr


PENDING = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
static int mode, mark, os;
static uint64_t marks_written(uint64_t a, uint64_t n, uint64_t *p, uint64_t max, int reset) {
    if (reset) abort();
    (void)a, (void)n, (void)p, (void)max;
    return (uint64_t)mark;
}
static uint64_t plat_mem_written(uint64_t a, uint64_t n, uint64_t *p, uint64_t max, int reset) {
    if (reset) abort();
    (void)a, (void)n, (void)p, (void)max;
    return os < 0 ? UINT64_MAX : (uint64_t)os;
}
#include "pending.inc"
int main(void) {
    for (mode = 0; mode < 7; mode++) {   // 0 the OS, 1 the marks, ab, ba, ab2, ab3, check
        mark = 0, os = 1, printf("%d", mem_marks_pending(0, 1));
        mark = 1, os = 0, printf("%d ", mem_marks_pending(0, 1));
    }
    mode = 0, os = -1, printf("%d", mem_marks_pending(0, 1));   // no write watch
    return 0;
}
"""


def test_a_pending_write_is_asked_of_the_source_that_answers(tmp_path: Path) -> None:
    cut = srccut.function(SOURCE, "int mem_marks_pending(")
    out = srccut.run(srccut.build(tmp_path, PENDING, {"pending.inc": cut}))
    assert out.stdout == "10 01 10 10 10 10 10 1", out.stderr
