"""The log's `late:` lines (runtime/core/kernel/kernel_late.c): which of the game's functions a late frame was in, the
sampling and the report cut from the source over made-up threads.

- a sample is the function whose code holds the thread's instruction pointer, up to the next function's start.
- a thread in a host call, one being preempted, one that does not stop and one outside the lifted code do not count, and
  one that changes core during the pass counts once.
- a function counts in a frame it held for 4 ms or more: tenths of a millisecond in each of a thousand frames are the
  game's steady work, not what holds one.
- the report names the functions by their time, the longest first, with their frames, the most in one and which, and starts
  over; with no late frame there is no line; more functions than the table holds are said to be missing.
- a thread stood at an instruction only if every sample since found it there, not when it came back to it later.
- every present sets when the next one is late: 25 ms at 60 fps, 1.5 intervals below.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_late.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/kernel/kernel_late.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define NCORE 6
typedef struct { uint64_t rip; int stops, resumed; } PlatIntr;
typedef struct { PlatIntr *hthr; int ap_pending, host_depth; } RtThread;
static RtThread *g_core_owner[NCORE];
static uintptr_t g_gen_lo = 0x10000, g_gen_hi = 0x40000;
static RtThread *moves;   // it goes from core 0 to core 5 while core 4's thread is being stopped
static int thr_stop(RtThread *o, uint64_t *rip, uint64_t *rsp) {
    if (moves && o == g_core_owner[4]) g_core_owner[5] = moves, g_core_owner[0] = moves = NULL;
    return *rip = o->hthr->rip, *rsp = 0, o->hthr->stops;
}
static int thr_resume(RtThread *o, uint64_t to) { return o->hthr->resumed += to == 0, 1; }
static uint64_t clock_ns = 1000000;
static uint64_t kern_now_ns(void) { return clock_ns; }
static const char *does = "waiting, reason 9 for a page from the disk";
static int plat_intr_doing(PlatIntr *t, char *out, size_t cap) {
    (void)t;
    return does && snprintf(out, cap, "%s", does) > 0;
}
static const char *rt_guest_name(uint64_t pc, char *buf, int size) {
    snprintf(buf, (size_t)size, "%#llx (main+%#llx)", (unsigned long long)pc, (unsigned long long)(pc - 0x7000000000ull));
    return buf;
}
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f), vprintf(f, ap), va_end(ap);
    printf("\n");
}
#include "late.inc"

int main(void) {
    static FnAt table[] = {{0x9000, 0x2183410}, {0x0, 0x100}, {0x5000, 0x513500}};
    fns = table, nfns = 3, fn_lo = g_gen_lo;
    qsort(fns, nfns, sizeof *fns, by_host);
    printf("%x %x %x %x\n", fn_at(0x10000), fn_at(0x14fff), fn_at(0x15000), fn_at(0x3ffff));
    PlatIntr in[6] = {{0x15010, 1, 0}, {0x15010, 1, 0}, {0x15010, 1, 0}, {0x15010, 0, 0}, {0x50000, 1, 0}, {0x19000, 1, 0}};
    RtThread t[6] = {{&in[0], 0, 0}, {&in[1], 0, 1}, {&in[2], 1, 0}, {&in[3], 0, 0}, {&in[4], 0, 0}, {&in[5], 0, 0}};
    for (int i = 0; i < 6; i++) g_core_owner[i] = &t[i];
    uint32_t at[NCORE];
    int n = late_sample(at);
    printf("%d %x %x resumed %d%d%d%d%d%d\n", n, at[0], at[1], in[0].resumed, in[1].resumed, in[2].resumed, in[3].resumed,
           in[4].resumed, in[5].resumed);
    g_core_owner[5] = NULL;
    printf("%d", late_sample(at));
    moves = &t[0];
    printf(" %d\n", late_sample(at));
    g_core_owner[0] = &t[0], g_core_owner[5] = NULL;
    late_report();   // nothing late: no line
    here_frame = 7, late_frames = 2, alone_ns = 90000000, several_ns = 4000000, none_ns = 6000000;
    for (int f = 0; f < 1000; f++) here_add(0x830120, 2000000), frame_end();
    for (int i = 0; i < 30; i++) here_add(i % 3 ? 0x513500 : 0x100, 2000000);
    frame_end();
    here_frame = 9;
    here_add(0x513500, 5000000), here_add(0x2183410, 9000000);
    late_report();
    late_report();   // it started over
    late_frames = 1;
    for (uint32_t i = 1; i <= SITES + 5; i++) site_add(i * 4, 3000000);
    late_report();
    here_frame = 12;   // core 0's thread at one instruction for 100 ms, core 4's moving
    for (int i = 0; i < 50; i++) in[4].rip = 0x11000 + 4 * (unsigned)i, clock_ns += 2000000, late_sample(at);
    in[0].rip = 0x15020, does = NULL;   // and at another, where the system does not say
    for (int i = 0; i < 50; i++) in[4].rip = 0x11000 + 4 * (unsigned)i, clock_ns += 2000000, late_sample(at);
    in[0].rip = 0x15030;   // seen there now and then, in a host call or in no late frame between: it never stood
    g_core_owner[4] = NULL;
    for (int i = 0; i < 60; i++) t[0].host_depth = i % 10 != 0, clock_ns += 2000000, late_sample(at);
    clock_ns += 60000000000ull, late_sample(at);
    return 0;
}
"""


def test_samples_and_report(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("#define LATE_NS") : text.index("static volatile int64_t frame_t0")]
    exe = srccut.build(tmp_path, HARNESS, {"late.inc": cut}, "late", ("-std=gnu11", "-O2", "-Wall", "-Werror"))
    lines = srccut.run(exe).stdout.splitlines()
    assert lines[:3] == ["100 100 513500 2183410", "2 513500 2183410 resumed 100011", "1 1"]
    assert lines[3] == (
        "late: 2 late frames; past their time, in ms: one thread alone in game code 90, several 4, none 6; functions that held "
        "one, ms (frames, most in one at frame): main+0x513500 45 (2, 40 at 7), main+0x100 20 (1, 20 at 7), "
        "main+0x2183410 9 (1, 9 at 9)"
    )
    assert lines[5:] == [
        "late: frame 12: a thread stood 40 ms at one instruction of main+0x513500: waiting, reason 9 for a page from the disk",
        "late: frame 12: a thread stood 40 ms at one instruction of main+0x513500: the system does not say",
    ]
    assert lines[4].startswith("late: 1 late frames;") and lines[4].endswith("(more functions than the table holds)")


@pytest.mark.parametrize(("interval", "ms"), [(1, 25), (2, 50), (3, 75), (0, 25)])
def test_when_a_frame_is_late(tmp_path: Path, interval: int, ms: int) -> None:
    line = re.search(r"uint64_t limit = (.*?);", srccut.function(SOURCE, "void kern_late_frame("))
    assert line
    harness = (
        "#include <stdint.h>\n#include <stdio.h>\n#define LATE_NS 25000000ull\nint main(void) {\n"
        f"    int interval = {interval};\n    uint64_t limit = {line[1]};\n"
        '    printf("%d\\n", (int)((limit > LATE_NS ? limit : LATE_NS) / 1000000));\n    return 0;\n}\n'
    )
    assert srccut.run(srccut.build(tmp_path, harness, {}, "limit")).stdout.strip() == str(ms)
