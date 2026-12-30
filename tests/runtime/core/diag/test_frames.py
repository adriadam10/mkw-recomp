"""The per-present rows of MKW_FRAMES (runtime/core/diag/frames.c frames_row), cut from the source with the clocks
and the file stood in:

- a row's world clock is the one rt_ab splits by (frame_ab_clock_us), not the world step's, so tools/runner/abstat.py
  finds MKW_AB's blocks in a race without MKW_SEQ_UNTIL (4764d50c, #590); -1 while that clock has not started.
- with MKW_TRACE=perf a last column holds the GPU's busy time since the row before.
- the first present (no interval yet) writes no row; the waits are in µs, the texture ones summed.

Usage: uv run pytest tests/runtime/core/diag/test_frames.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/frames.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

enum { PERF_PIPE, PERF_TEX, PERF_ASTC, PERF_FENCE, PERF_DRAIN, PERF_PACE, PERF_N };
#define CPUCTR_N 5
#define CPUCTR_V 8
static int64_t ab_clock = 5000, world_step = 99000;
static int64_t frame_ab_clock_us(void) { return ab_clock; }
static int64_t frame_step_world_us(void) { return world_step; }
static uint64_t plat_now_ns(void) { return 2000000; }
static int rt_ab(void) { return 1; }
static unsigned rt_trace;
#define RT_TRACE_PERF 1u
static uint64_t perf_gpu_busy_total(void) { static uint64_t t; return t += 6500000; }
static int cpuctr_on(void) { return 0; }
static void cpuctr_take(uint64_t v[CPUCTR_N][CPUCTR_V]) { (void)v; }
static FILE *out;
static int frames_open(void) { out = stdout; return 1; }

#include "row.inc"

int main(int argc, char **argv) {
    ab_clock = atoll(argv[1]);
    if (argc > 2) rt_trace = RT_TRACE_PERF;
    uint64_t waits[PERF_N] = {1000000, 2000000, 3000000, 4000000, 5000000, 6000000};
    frames_row(1, 0, waits, 0);   // the first present: no interval
    frames_row(2, 16666000, waits, 7000000);
    (void)frame_step_world_us;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "static const char *const cls[", "static const char *const val[")
    cut += srccut.between(SOURCE, "static const char *const val[", "static const unsigned div_by")
    cut += srccut.between(SOURCE, "static const unsigned div_by", "static int frames_open(")
    cut += srccut.function(SOURCE, "void frames_row(")
    return srccut.build(tmp_path_factory.mktemp("frames"), HARNESS, {"row.inc": cut})


@pytest.mark.parametrize(("clock", "world"), [("5000", "5.0"), ("-1", "-1.0")])
def test_a_row_carries_the_ab_clock(exe: Path, clock: str, world: str) -> None:
    r = srccut.run(exe, clock)
    assert r.returncode == 0, r.stderr
    # frame, world ms, host ms, side, interval, replay, pipe, tex + astc, fence + drain, pace (µs)
    assert r.stdout.splitlines() == [f"2\t{world}\t2.000\t1\t16666\t7000\t1000\t5000\t9000\t6000"]  # 4764d50c, #590


def test_the_gpu_time_is_a_column_with_the_perf_trace(exe: Path) -> None:
    r = srccut.run(exe, "5000", "perf")
    assert r.stdout.splitlines()[-1].split("\t")[-2:] == ["6000", "6500"]  # after the pace, µs since the last row
