"""The timestamps of a frame the game is told is done while the GPU still has it (MKW_STAMPS_LATE,
runtime/gfx/vk/exec/vk_exec_stamps.c), cut from the source with a made-up clock.

The game takes a frame's GPU time as the difference of two reports, and its scene's resolution follows it. Read while the
GPU is on its way they were the submit's, or one moved and one not, and the resolution changed every few frames (a race of
two players at 42 ms a frame instead of 27). Each scenario is one frame of 100 ticks of GPU work, and prints what the game
reads at its wait: the time it takes, and how far its end is from the wait (0: it ended when the game was told so).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_stamps.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_exec_stamps.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
#define plat_mutex_lock(m) ((void)(m))
#define plat_mutex_unlock(m) ((void)(m))
#define RT_TICK_NS 32u
#define RT_KNOB_ON(m) ((m) == 1)
#define rt_log(...) ((void)0)
static uint64_t now;
static uint64_t rt_ticks(void) { return now; }
static int knob = 1;
static int rt_knob(const char *n, const char *d) { (void)n, (void)d; return knob; }
static int busy = 1;   // MKW_REPORT_GPU_BUSY
static int vk_ts_reports(void) { return busy; }
static int marks;
static void mem_mark(uint64_t a, uint64_t n) { (void)a; marks += n == 8; }
#include "stamps.inc"
static uint64_t rec[3][2][2];   // the game's three sets: start and end, {counter, timestamp}
static uint64_t more[3][43][2];   // and what else a race reports in a frame, between the two
static int nmore;
static uint64_t at(int set, int end) { return (uint64_t)(uintptr_t)rec[set][end]; }
// the submit at t of frame f: the start and the end 2 ticks apart, in submissions 2f and 2f+1
static void submit(int f, uint64_t t) {
    for (int i = 0; i < nmore; i++) more[f % 3][i][1] = t + 1, vk_stamp_made((uint64_t)(uintptr_t)more[f % 3][i], t + 1, 2 * (uint64_t)f);
    for (int e = 0; e < 2; e++) rec[f % 3][e][1] = t + 2 * (uint64_t)e, vk_stamp_made(at(f % 3, e), t + 2 * (uint64_t)e, 2 * (uint64_t)f + (uint64_t)e);
}
static void ended(int f, int e, uint64_t t, uint64_t stamp) {
    for (int i = 0; e && i < nmore; i++) vk_stamp_ended((uint64_t)(uintptr_t)more[f % 3][i], t + 1, 2 * (uint64_t)f, stamp - 40);
    vk_stamp_ended(at(f % 3, e), t + 2 * (uint64_t)e, 2 * (uint64_t)f + (uint64_t)e, stamp);
}
static void waited(int f, uint64_t t) {
    now = t;
    vk_stamps_leave(2 * (uint64_t)f - 1, 2 * (uint64_t)f + 1);
    printf("%lld %lld\n", (long long)(rec[f % 3][1][1] - rec[f % 3][0][1]), (long long)(rec[f % 3][1][1] - t));
}
int main(int argc, char **argv) {
    const char *s = argv[1];
    (void)argc;
    knob = strcmp(s, "off") != 0, busy = strcmp(s, "submit") != 0;
    nmore = strcmp(s, "many") ? 0 : 43;
    for (int f = 1; f < 4; f++) {   // three frames the GPU ended: 50 ticks after the submit, and 100 of work
        uint64_t t = 1000 * (uint64_t)f;
        submit(f, t), ended(f, 0, t, t + 50), ended(f, 1, t, t + 150);
    }
    uint64_t t = 4000;
    submit(4, t);
    if (!strcmp(s, "none") || !strcmp(s, "off") || !strcmp(s, "many") || !strcmp(s, "submit")) waited(4, t + 30);   // the GPU has reached neither
    if (!strcmp(s, "start")) ended(4, 0, t, t + 50), waited(4, t + 60);   // the start alone
    if (!strcmp(s, "slow")) ended(4, 0, t, t + 400), waited(4, t + 410);   // the start alone, later than an end ever was
    if (!strcmp(s, "both")) ended(4, 0, t, t + 50), ended(4, 1, t, t + 150), waited(4, t + 200);   // done: as the GPU said
    if (!strcmp(s, "after")) {   // what it was given stays, and the next time that set goes by what the GPU then said
        waited(4, t + 30);
        ended(4, 0, t, t + 50), ended(4, 1, t, t + 190);
        printf("%lld\n", (long long)(rec[1][1][1] - rec[1][0][1]));
        submit(7, 7000), waited(7, 7030);
    }
    if (!strcmp(s, "read")) {   // the game zeroed them, or another submit reported there: not written
        rec[1][0][1] = 0, rec[1][1][1] = 77, marks = 0;
        waited(4, t + 30);
        printf("%llu %llu %d\n", (unsigned long long)rec[1][0][1], (unsigned long long)rec[1][1][1], marks);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = SOURCE.read_text(encoding="utf-8").split('#include "platform/platform.h"\n', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("stamps"), HARNESS, {"stamps.inc": cut}, flags=("-std=gnu11", "-Wall"))


@pytest.mark.parametrize(
    "case,want",
    [
        ("none", ["100 0"]),
        ("many", ["100 0"]),  # 45 reports a frame, as a race makes: none loses its distance
        ("start", ["100 0"]),
        ("slow", ["0 -10"]),  # never an end before its start
        ("submit", ["2 0"]),  # the GPU's work not measured: the submit's distances, as with the game behind the GPU
        ("both", ["100 -50"]),
        ("after", ["100 0", "100", "140 0"]),
        ("off", ["2 -28"]),
    ],
)
def test_the_frame_takes_what_it_took_and_ends_at_the_wait(exe: Path, case: str, want: list[str]) -> None:
    assert srccut.run(exe, case).stdout.splitlines() == want


def test_a_report_the_game_has_read_is_left_alone(exe: Path) -> None:
    assert srccut.run(exe, "read").stdout.splitlines()[1] == "0 77 0"
