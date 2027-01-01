"""The wait for a moment of the frame's pace (runtime/platform/common.c plat_sleep_until_ns), cut from the source over a
made-up clock and an OS timer that wakes late by a given time:

- it never ends before the moment, and ends at it even when the timer is twice as late as expected (PLAT_WAIT_LATE_NS).
- it yields for twice that lateness at most: the rest it sleeps.
- a moment that has passed costs nothing, one too near for the timer is yielded away.

Usage: uv run pytest tests/runtime/platform/test_common_sleep_until.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/common.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define PLAT_WAIT_LATE_NS 500000u
static uint64_t now = 1000000000, slept, yielded, late;
static uint64_t plat_now_ns(void) { return now; }
static void plat_wait_ns(uint64_t ns) { slept += ns + late, now += ns + late; }
static void plat_yield(void) { yielded += 1000, now += 1000; }
#include "sleep.inc"

int main(int argc, char **argv) {
    (void)argc;
    late = strtoull(argv[2], NULL, 10);
    uint64_t at = now + strtoull(argv[1], NULL, 10) - (argc > 3 ? strtoull(argv[3], NULL, 10) : 0);
    plat_sleep_until_ns(at);
    printf("%lld %llu %llu\n", (long long)(now - at), (unsigned long long)slept, (unsigned long long)yielded);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "void plat_sleep_until_ns(")
    return srccut.build(tmp_path_factory.mktemp("sleep"), HARNESS, {"sleep.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))


def wait(exe: Path, *args: int) -> list[int]:
    r = srccut.run(exe, *map(str, args))
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


@pytest.mark.parametrize("late", [0, 100_000, 500_000, 1_000_000])
def test_it_ends_at_the_moment_and_sleeps_all_but_the_margin(exe: Path, late: int) -> None:
    assert wait(exe, 16_000_000, late) == [0, 15_000_000 + late, 1_000_000 - late]


def test_a_moment_too_near_for_the_timer_is_yielded_away(exe: Path) -> None:
    assert wait(exe, 1_500_000, 0) == [0, 0, 1_500_000]
    assert wait(exe, 1_501_000, 0) == [0, 501_000, 1_000_000]


def test_a_moment_that_has_passed_costs_nothing(exe: Path) -> None:
    assert wait(exe, 0, 0, 3_000_000) == [3_000_000, 0, 0]
