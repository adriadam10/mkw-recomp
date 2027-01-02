"""The guest threads' priority on the host (runtime/core/kernel/kernel_prio.c), cut from the source over made-up threads.

- MKW_LONG_PRIO raises a thread that ran a quarter of the last 60 presents' time, and only that one: a thread is not long
  before two looks at its time, and one at a fifth is not.
- a long thread stays raised while it runs 18 % or more, and goes back to normal below it, when it ends the switch or in
  the A blocks of an A/B.
- MKW_GUEST_PRIO raises them all, those made later too.
- with both off no thread's priority is touched.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_prio.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/kernel/kernel_prio.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct RtThread { struct RtThread *all; uint32_t tid; int exited; uint64_t prio_cpu; uint8_t prio_long, prio_up; } RtThread;
enum { PLAT_PRIO_NORMAL = 0, PLAT_PRIO_ABOVE_NORMAL = 1 };
#define RT_KNOB_ON(m) ((m) == 2 ? block_b : (m))
#define rt_log(...) ((void)0)
static int block_b, guest, longs;
static RtThread t[4], *g_all;
static uint64_t cpu[8], clock_ns = 1;
static int rt_knob(const char *n, const char *def) { (void)def; return !strcmp(n, "GUEST_PRIO") ? guest : longs; }
static uint64_t plat_thread_cpu_ns(uint32_t tid) { return cpu[tid]; }
static uint64_t kern_now_ns(void) { return clock_ns; }
static void lock(void) {}
static void unlock(void) {}
static void plat_thread_set_priority_tid(uint32_t tid, int p) { printf("%u=%d ", tid, p); }
#include "prio.inc"
static uint64_t frame;
static void sec(int a, int b, int c) {   // 60 presents in which the threads ran that many hundredths
    cpu[1] += (uint64_t)a * 10000000, cpu[2] += (uint64_t)b * 10000000, cpu[3] += (uint64_t)c * 10000000, clock_ns += 1000000000;
    for (int i = 0; i < 60; i++) kern_prio_frame(frame++);
    kern_prio_frame(frame);   // the look that closes them
    printf("| ");
}
int main(int argc, char **argv) {
    (void)argc;
    guest = argv[1][0] - '0', longs = argv[1][1] - '0';
    for (int i = 0; i < 2; i++) t[i].tid = (uint32_t)i + 1, t[i].all = g_all, g_all = &t[i];
    cpu[1] = cpu[2] = cpu[3] = 5000000000;
    sec(45, 20, 0);
    block_b = 1;
    sec(45, 20, 0), sec(19, 20, 0);
    t[2].tid = 3, t[2].all = g_all, g_all = &t[2];
    sec(10, 20, 20), sec(10, 30, 20);
    block_b = 0;
    sec(10, 30, 20);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    return srccut.build(tmp_path_factory.mktemp("prio"), HARNESS, {"prio.inc": text[text.index("#define LONG_ON") :]})


@pytest.mark.parametrize(
    ("knobs", "says"),
    [
        ("00", "| | | | | |"),
        ("01", "| 1=1 | | 1=0 | 2=1 | |"),
        ("02", "| 1=1 | | 1=0 | 2=1 | 2=0 |"),
        ("10", "2=1 1=1 | | | 3=1 | | |"),
    ],
)
def test_who_is_raised(exe: Path, knobs: str, says: str) -> None:
    assert srccut.run(exe, knobs).stdout.strip() == says
