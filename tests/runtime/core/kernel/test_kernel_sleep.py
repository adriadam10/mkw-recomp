"""The guest's short sleeps (runtime/core/kernel/kernel.c sleep_ns), cut from the real source over a made-up clock:

- up to twice the OS timer's lateness a sleep watches the clock and never ends early; a longer one waits on the timer.
- at each look it offers its processor to a ready thread on Windows with 4 processors or fewer; elsewhere, or with
  MKW_SLEEP_YIELD=0, it keeps it.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_sleep.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/kernel/kernel.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define PLAT_WAIT_LATE_NS 500000u
#define RT_KNOB_ON(mode) (mode)
typedef struct RtThread RtThread;
static uint64_t now = 1000, waited;
static int pauses, yields;
static const char *set;
static uint32_t cpus;
static uint32_t plat_cpu_count(void) { return cpus; }
static uint64_t kern_now_ns(void) { return now; }
static void plat_pause(void) { pauses++, now += 1000; }
static void plat_yield(void) { yields++, now += 1000; }
static void plat_wait_ns(uint64_t ns) { waited += ns; }
static int rt_knob(const char *name, const char *def) {
    if (strcmp(name, "SLEEP_YIELD")) exit(2);
    return strcmp(set ? set : def, "0") != 0;
}
#include "sleep.inc"

int main(int argc, char **argv) {
    cpus = (uint32_t)atoi(argv[1]);
    set = argc > 2 ? argv[2] : NULL;
    uint64_t t0 = now;
    sleep_ns(NULL, 20000);
    printf("%d pauses, %d yields, %d ns, ", pauses, yields, (int)(now - t0));
    pauses = yields = 0;
    sleep_ns(NULL, 1000000);   // the longest that watches the clock
    printf("%d looks, ", pauses + yields);
    pauses = yields = 0;
    sleep_ns(NULL, 1000001);
    printf("%d looks and %d ns on the timer\n", pauses + yields, (int)waited);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exes(tmp_path_factory):
    cut = srccut.between(SOURCE, "#define SLEEP_SPIN_NS", "// ---- handles and events for host services")
    return {
        windows: srccut.build(
            tmp_path_factory.mktemp("sleep"),
            HARNESS,
            {"sleep.inc": cut.replace("defined(_WIN32)", "1" if windows else "0")},
        )
        for windows in (True, False)
    }


@pytest.mark.parametrize(
    ("windows", "args", "gives"),
    [
        (True, ["4"], True),
        (True, ["5"], False),
        (False, ["4"], False),
        (True, ["24", "1"], True),
        (False, ["24", "1"], True),
        (True, ["4", "0"], False),
    ],
)
def test_short_sleep(exes, windows, args, gives):
    looks = "0 pauses, 20 yields" if gives else "20 pauses, 0 yields"
    r = srccut.run(exes[windows], *args)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"{looks}, 20000 ns, 1000 looks, 0 looks and 1000001 ns on the timer"
