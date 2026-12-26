"""MKW_SKIP_MOVIES and the cup-opening signal (runtime/core/hacks/skip.c), built whole with the clock, the tick count
and the settings stubbed:

- a cup opening counts as playing from its file's open whether or not it is skipped, until its decoder closes or
  15 s pass (ff023bf7: game.c runs it at interval 1 from the open; at 30, 20 or 15 fps it was not skipped 7 times in 9).
- the path is checked before the setting: every guest file open comes here (38afeac3); race ad boards and manuals
  are not openings.
- with MKW_SKIP_MOVIES, A is pressed 4 ticks in every 12 until the movie closes or both 600 ticks and 10 s pass (with the
  turbo at x4 600 ticks are 2.5 s, and the opening was not skipped).

Usage: uv run pytest tests/runtime/core/hacks/test_skip.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/skip.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { B_A = 0 };
static int skip_on, cfg_reads;
static uint64_t now_ns, ticks;
static int cfg_bool(const char *k) { cfg_reads++; return !strcmp(k, "MKW_SKIP_MOVIES") && skip_on; }
static uint64_t kern_now_ns(void) { return now_ns; }
static uint64_t frame_step_ticks(void) { return ticks; }
static void rt_log(const char *fmt, ...) { (void)fmt; }

#include "skip.inc"

static int pressed(void) {
    uint64_t b = 0;
    skip_input(&b);
    return (int)(b & 1);
}

int main(int argc, char **argv) {
    const char *s = argv[1];
    if (!strcmp(s, "paths")) {   // which opens count, and how many reads of the setting they cost
        const char *p[] = {"romfs/Movie/Cup01Op.webm", "Movie/SV0N_OP.webm", "Movie/AdBoard01.webm",
                           "Manual/Op.webm", "Course/x.bfres"};
        now_ns = 1;   // 0 is "none"
        for (int i = 0; i < 5; i++) {
            skip_file_opened(p[i]);
            printf("%d ", skip_opening_playing());
            skip_movie_closed();
        }
        printf("%d\n", cfg_reads);
    }
    if (!strcmp(s, "signal")) {   // MKW_SKIP_MOVIES off: playing from the open, 15 s at most, off at the close
        now_ns = 1000;
        skip_file_opened("romfs/Movie/Cup01Op.webm");
        int at0 = skip_opening_playing();
        now_ns += 14000000000ull;
        int at14 = skip_opening_playing();
        now_ns += 2000000000ull;
        int at16 = skip_opening_playing();
        now_ns = 5000;
        skip_file_opened("romfs/Movie/Cup01Op.webm");
        skip_movie_closed();
        int closed = skip_opening_playing();
        printf("%d %d %d %d %d\n", at0, at14, at16, closed, pressed());
    }
    if (!strcmp(s, "press")) {   // MKW_SKIP_MOVIES on: the presses of the first 24 ticks, then 700 ticks on
        skip_on = 1, ticks = 100;
        skip_file_opened("romfs/Movie/Cup01Op.webm");
        for (int i = 0; i < 24; i++, ticks++) printf("%d", pressed());
        int late[2];   // 700 ticks on, at the turbo's 3 s and at 14 s
        ticks += 700;
        for (int k = 0; k < 2; k++) {
            now_ns += k ? 11000000000ull : 3000000000ull, late[k] = 0;
            for (int i = 0; i < 12; i++, ticks++) late[k] |= pressed();
        }
        printf(" %d%d\n", late[0], late[1]);
    }
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "input_map.h"', 1)[1]
    cuts = {"skip.inc": "#include <stdatomic.h>\n" + body}
    return srccut.build(tmp_path_factory.mktemp("skip"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, case: str) -> list[str]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_only_cup_openings_count_and_the_path_goes_first(exe: Path) -> None:
    assert out(exe, "paths") == ["1", "1", "0", "0", "0", "2"]  # the setting read for the two openings only


def test_an_opening_plays_from_its_open_without_skipping(exe: Path) -> None:
    assert out(exe, "signal") == ["1", "1", "0", "0", "0"]  # ff023bf7; no A without MKW_SKIP_MOVIES


def test_skip_presses_a_until_the_limit(exe: Path) -> None:
    presses, late = out(exe, "press")
    assert presses == "1111" + "0" * 8 + "1111" + "0" * 8
    assert late == "10"  # 600 ticks and 10 s: no A reaches what follows, and the turbo does not cut the presses short
