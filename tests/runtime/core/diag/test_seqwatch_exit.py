"""The end of a measured run (runtime/core/diag/seqwatch.c seqwatch_frame, MKW_SEQ_EXIT and ctl exit), cut from the source:
it comes at the first present past its time at which no capture and no flight dump is still being written. flatew11
(02/01/2027) ended with 660 of the 2,000 thumbnails it was run for.

Usage: uv run pytest tests/runtime/core/diag/test_seqwatch_exit.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/seqwatch.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STALE 30
static int exit_asked, nnodes, active[1];
static uint64_t window_end, window_frame, window_ticks, exit_ns, now, last_update[1];
static struct { int ticks; uint64_t n; const char *cmd; } seq_ctl[1];
static int seq_ctl_at, nseq_ctl;
static int capture, dump;
static int cap_busy(void) { return capture; }
static int flight_busy(void) { return dump; }
static int seqwatch_window(void) { return window_end != 0; }
static uint64_t kern_now_ns(void) { return now; }
static uint64_t frame_step_ticks(void) { return 0; }
static void ctl_run(const char *c) { (void)c; }
static void hostfn_time_window(uint64_t f) { (void)f; }
static void rt_patch_report(void) {}
static void prof_write(void) {}
static void set_active(int k, int on, uint64_t f, const char *w) { (void)k, (void)on, (void)f, (void)w; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static uint64_t at;
static void plat_exit(int code) { printf("exit at %d\n", (int)at); exit(code); }
#include "frame.inc"

int main(int argc, char **argv) {   // capture|dump|none asked|time
    (void)argc;
    if (!strcmp(argv[2], "asked")) exit_asked = 1;
    else window_end = 5;
    capture = !strcmp(argv[1], "capture"), dump = !strcmp(argv[1], "dump");
    for (at = 1; at < 20; at++) {
        now = at;
        if (at == 12) capture = dump = 0;
        seqwatch_frame(at);
    }
    puts("no exit");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int writing(") + srccut.function(SOURCE, "void seqwatch_frame(")
    return srccut.build(tmp_path_factory.mktemp("seqwatch_exit"), HARNESS, {"frame.inc": cut}, flags=("-std=gnu11",))


@pytest.mark.parametrize(
    ("busy", "how", "frame"),
    [
        ("none", "time", 5),
        ("none", "asked", 1),
        ("dump", "time", 12),
        ("dump", "asked", 12),
        ("capture", "time", 12),
    ],
)
def test_the_run_ends_once_its_files_are_whole(exe: Path, busy: str, how: str, frame: int) -> None:
    assert srccut.output(exe, busy, how).split() == ["exit", "at", str(frame)]
