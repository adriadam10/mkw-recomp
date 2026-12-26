"""The A/B switches (runtime/core/diag/perf.c rt_ab, rt_knob), cut from the source with the clocks stubbed:

- the blocks follow the A/B clock (frame_ab_clock_us), which starts at the first race without MKW_SEQ_UNTIL; the
  world clock only our scripts start never ran on a release, so every frame was A (4764d50c, #590).
- MKW_AB=S gives A B B A blocks of S seconds, MKW_AB_INVERT=1 B A A B; before the clock, A; MKW_AB unset, always A.
- rt_knob: "ab" 2, "ba" 3, "0" 0, anything else 1, empty or unset its default.
- cpu_placement (MKW_ONE_PER_CORE): off, it never sets the process's processors (it set them all at the first present,
  over a replay thread already held to its own); on, one per core once; "ab", at each change of block.

Usage: uv run pytest tests/runtime/core/diag/test_perf.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/perf.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) reads the other clock
#pragma GCC diagnostic ignored "-Wunused-function"

static const char *ab, *invert, *knob;
static int64_t ab_clock = -1;
static const char *cfg_get(const char *k) {
    return !strcmp(k, "MKW_AB") ? ab : !strcmp(k, "MKW_AB_INVERT") ? invert
           : !strcmp(k, "MKW_TEST") || !strcmp(k, "MKW_ONE_PER_CORE") ? knob : NULL;
}
static int64_t frame_ab_clock_us(void) { return ab_clock; }
static int64_t frame_step_world_us(void) { return -1; }   // a release: MKW_SEQ_UNTIL unset, never started
static void rt_log(const char *fmt, ...) { (void)fmt; }

#define RT_KNOB_ON(mode) ((mode) == 2 ? rt_ab() : (mode) == 3 ? !rt_ab() : (mode))
static int plat_cpu_cores(uint64_t *all, uint64_t *one) { return *all = 0xff, *one = 0x55, 4; }
static int plat_process_affinity(uint64_t mask) { return printf("%llx,", (unsigned long long)mask); }

#include "ab.inc"

// argv: MKW_AB MKW_AB_INVERT: rt_ab before the clock, then every 0.5 s for 4 s of a 1 s period
int main(int argc, char **argv) {
    if (!strcmp(argv[1], "knob")) {
        const char *v[] = {"ab", "ba", "0", "1", "yes", ""};
        for (int i = 0; i < 6; i++) knob = v[i], printf("%d", rt_knob("TEST", "1"));
        knob = NULL;
        printf(" %d %d\n", rt_knob("TEST", "0"), rt_knob("TEST", "ab"));
        return 0;
    }
    if (!strcmp(argv[1], "cores")) {   // MKW_ONE_PER_CORE: 4 s of presents with a 1 s A/B period
        knob = *argv[2] ? argv[2] : NULL, ab = "1", invert = "0";
        printf("set:");
        for (int t = 0; t < 8; t++) ab_clock = t * 500000, cpu_placement();
        printf("\n");
        return 0;
    }
    ab = *argv[1] ? argv[1] : NULL, invert = argv[2];
    printf("%d ", rt_ab());
    for (int t = 0; t < 8; t++) ab_clock = t * 500000, printf("%d", rt_ab());
    printf("\n");
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    names = ("int rt_ab(", "int rt_knob(", "static void cpu_placement(")
    cuts = {"ab.inc": "".join(srccut.function(SOURCE, name) for name in names)}
    return srccut.build(tmp_path_factory.mktemp("perf"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


@pytest.mark.parametrize(
    ("ab", "invert", "want"),
    [("1", "0", ["0", "00111100"]), ("1", "1", ["0", "11000011"]), ("", "0", ["0", "00000000"])],
)
def test_ab_blocks_follow_the_ab_clock(exe: Path, ab: str, invert: str, want: list[str]) -> None:
    assert out(exe, ab, invert) == want  # B in the second and third seconds (#590: all A before)


def test_knob_values(exe: Path) -> None:
    assert out(exe, "knob") == ["230111", "0", "2"]  # empty or unset: the default


@pytest.mark.parametrize(("knob", "want"), [("", "set:"), ("0", "set:"), ("1", "set:55,"), ("ab", "set:ff,55,ff,")])
def test_one_per_core_off_leaves_the_processors_alone(exe: Path, knob: str, want: str) -> None:
    assert out(exe, "cores", knob) == [want]
