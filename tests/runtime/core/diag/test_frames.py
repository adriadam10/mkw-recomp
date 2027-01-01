"""The per-present rows of MKW_FRAMES (runtime/core/diag/frames.c frames_row), cut from the source with the clocks
and the file stood in:

- a row's world clock is the one rt_ab splits by (frame_ab_clock_us), not the world step's, so tools/runner/abstat.py
  finds MKW_AB's blocks in a race without MKW_SEQ_UNTIL (4764d50c, #590); -1 while that clock has not started.
- with MKW_TRACE=perf the GPU column holds busy time since the row before.
- block indices and all schedules follow that same clock, even when first used after the header.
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
#include <string.h>

enum { PERF_PIPE, PERF_TEX, PERF_ASTC, PERF_FENCE, PERF_DRAIN, PERF_PACE, PERF_N };
#define CPUCTR_N 5
#define CPUCTR_V 8
static int64_t ab_clock = 5000, world_step = 99000;
static int64_t frame_ab_clock_us(void) { return ab_clock; }
static int64_t frame_step_world_us(void) { return world_step; }
static uint64_t plat_now_ns(void) { return 2000000; }
static const char *ab;
static const char *cfg_get(const char *name) {
    if (!strcmp(name, "MKW_FRAMES")) return "frames.tsv";
    return !strcmp(name, "MKW_AB") ? ab : NULL;
}
static const char *extra;
static int cfg_from_env(const char *name) { return !strcmp(name, "MKW_GPU_CLOCKS"); }
static void cfg_each_active(void (*cb)(const char *, const char *, int, void *), void *ctx) {
    cb("GPU_CLOCKS", "ab", 0, ctx);
    cb("LOW_LATENCY", "ab2", 0, ctx);
    cb("GPU_CLOCKS", "ab3", 1, ctx);
    cb("AB_SWITCH", "ab", 1, ctx);
    if (extra) cb(extra, "ba", 0, ctx);
}
#define rt_log(...) ((void)0)
#define fopen(path, mode) stdout
static unsigned rt_trace;
#define RT_TRACE_PERF 1u
static uint64_t perf_gpu_busy_total(void) { static uint64_t t; return t += 6500000; }
static int cpuctr_on(void) { return 0; }
static void cpuctr_take(uint64_t v[CPUCTR_N][CPUCTR_V]) { (void)v; }
static FILE *out;

#include "row.inc"

int main(int argc, char **argv) {
    ab_clock = atoll(argv[1]);
    if (argc > 2) rt_trace = RT_TRACE_PERF;
    if (argc > 3) ab = "1";
    if (argc > 4) extra = argv[4];
    uint64_t waits[PERF_N] = {1000000, 2000000, 3000000, 4000000, 5000000, 6000000};
    frames_row(1, 0, waits, 0);   // the first present: no interval
    frames_row(2, 16666000, waits, 7000000);
    if (ab) {
        rt_ab_other(4);
        rt_ab_other(5);
        frames_row(3, 16666000, waits, 7000000);
    }
    (void)frame_step_world_us;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(ROOT / "runtime/core/diag/perf.c", "static int64_t ab_period(", "int rt_knob(")
    cut += srccut.between(SOURCE, "static const char *const cls[", "void frames_flush(")
    return srccut.build(tmp_path_factory.mktemp("frames"), HARNESS, {"row.inc": cut})


@pytest.mark.parametrize(("clock", "world"), [("5000", "5.0"), ("-1", "-1.0")])
def test_a_row_carries_the_ab_clock(exe: Path, clock: str, world: str) -> None:
    r = srccut.run(exe, clock)
    assert r.returncode == 0, r.stderr
    # frame, world ms, host ms, side, interval, replay, pipe, tex + astc, fence + drain, pace (µs)
    assert r.stdout.splitlines()[1:] == [f"2\t{world}\t2.000\t0\t16666\t7000\t1000\t5000\t9000\t6000"]  # 4764d50c, #590


def test_the_gpu_time_is_a_column_with_the_perf_trace(exe: Path) -> None:
    r = srccut.run(exe, "5000", "perf")
    assert r.stdout.splitlines()[-1].split("\t")[-2:] == ["6000", "6500"]  # after the pace, µs since the last row


def test_clock_and_switches_stay_aligned_after_the_header(exe: Path) -> None:
    for block, sides in enumerate(zip("01100110", "00111100", "01101001", strict=True)):
        r = srccut.run(exe, str(block * 1_000_000), "perf", "ab")
        assert r.returncode == 0, r.stderr
        header, first, second = [line.split("\t") for line in r.stdout.splitlines()]
        before, after = (dict(zip(header, row, strict=True)) for row in (first, second))
        assert before["ab_requested"] == after["ab_requested"] == "6"  # ini ab2 and env ab3, overriding ab
        assert before["ab2"] == before["ab3"] == "-1"
        assert after["ab_block"] == str(block)
        assert tuple(after[k] for k in ("ab", "ab2", "ab3")) == sides
        assert before["gpu_us"] == after["gpu_us"] == "6500"


@pytest.mark.parametrize(("key", "mask"), [("SHADOW_DRAWS", "7"), ("REPORT_AT_SUBMIT", "-1")])
def test_reverse_schedule_and_fixed_timestamp_owner(exe: Path, key: str, mask: str) -> None:
    r = srccut.run(exe, "5000", "perf", "ab", key)
    head, row = r.stdout.splitlines()[:2]
    assert dict(zip(head.split("\t"), row.split("\t"), strict=True))["ab_requested"] == mask
