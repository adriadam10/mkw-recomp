"""The gate in the guest's spin waits (runtime/core/kernel/kernel_cores.c rt_spin_gate), cut from the real source over a
made-up clock:

- every 50 us of a wait it gives its virtual core and its processor up, when a thread waits for a virtual core or as
  many are in use as the PC has processors; otherwise it does not even read the clock.
- a shorter wait, another loop or a gap between passes, a thread without a virtual core and MKW_SPIN=0 give nothing up.

Usage: uv run pytest tests/runtime/core/kernel/test_kernel_cores_spin.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/kernel/kernel_cores.c"

# The arguments are steps in order: settings (MKW_NAME=value, before the first pass), processors and virtual cores in
# use ("cpus=8", "held=6"), a number of passes of the loop, "+ns" on the clock, or a word of main's list. A pass takes
# 1 us and a yield 1 ms, longer than the gap that ends a wait.
HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct Cpu Cpu;
typedef struct RtThread { int cur_core; uint64_t sp_n, sp_ho, sp_site; } RtThread;
static RtThread self = {.cur_core = 2}, other = {.cur_core = -1}, *tcur = &self, *g_core_wait;
static uint64_t now = 1000000;
static int g_held = 3, cpus = 4, pauses, yields, clocks, nset;
static char **set;
static uint64_t kern_now_ns(void) { return clocks++, now; }
static uint32_t plat_cpu_count(void) { return (uint32_t)cpus; }
static void plat_pause(void) { pauses++, now += 1000; }
static void plat_yield(void) {
    if (tcur->cur_core >= 0) exit(3);   // off its processor with a virtual core others may need
    yields++, now += 1000000;
}
int kern_core_away(void) { return tcur->cur_core = -1, 1; }
void kern_core_back(int *away) { if (*away) tcur->cur_core = 2, *away = 0; }
const char *cfg_get(const char *name) {
    size_t n = strlen(name);
    for (int i = 0; i < nset; i++)
        if (!strncmp(set[i], name, n) && set[i][n] == '=') return set[i] + n + 1;
    return NULL;
}
int cfg_bool(const char *name) { return strcmp(cfg_get(name), "0") != 0; }
#include "spin.inc"

int main(int argc, char **argv) {
    uint64_t head = 0x1000;
    set = argv + 1, nset = argc - 1;
    for (int i = 1; i < argc; i++) {
        const char *s = argv[i];
        if (!strncmp(s, "MKW_", 4)) continue;
        if (*s == '+') now += strtoull(s, NULL, 10);
        else if (!strncmp(s, "held=", 5)) g_held = atoi(s + 5);
        else if (!strncmp(s, "cpus=", 5)) cpus = atoi(s + 5);
        else if (!strcmp(s, "waiter")) g_core_wait = &other;
        else if (!strcmp(s, "other-loop")) head += 0x100;
        else if (!strcmp(s, "no-core")) self.cur_core = -1;
        else if (!strcmp(s, "host-thread")) tcur = NULL;
        else if (atoi(s) > 0) for (int n = atoi(s); n > 0; n--) rt_spin_gate(NULL, head);
        else return 2;
    }
    if (self.sp_ho != (uint64_t)yields) return 4;   // the counter says how often the core went
    printf("%d pauses, %d yields, clock %s\n", pauses, yields, clocks ? "read" : "not read");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    spin = srccut.between(SOURCE, "#define SPIN_GAP_NS", "// A pending preempt request")
    return srccut.build(tmp_path_factory.mktemp("spin"), HARNESS, {"spin.inc": spin})


# The first pass starts the time: the 51st is the first 50 us into the wait, the 101st 50 us after the core is back.
@pytest.mark.parametrize(
    ("steps", "yields", "clock"),
    [
        pytest.param("held=4 50", 0, True, id="short, every processor taken"),
        pytest.param("held=4 51", 1, True, id="long, every processor taken"),
        pytest.param("held=4 100", 1, True, id="not on every pass"),
        pytest.param("held=4 101", 2, True, id="again after 50 us"),
        pytest.param("held=3 200", 0, False, id="a processor to spare"),
        pytest.param("cpus=6 held=6 51", 1, True, id="6 processors, 6 cores in use"),
        pytest.param("cpus=8 held=6 200", 0, False, id="8 processors, 6 cores in use"),
        pytest.param("cpus=24 held=6 waiter 50", 0, True, id="short with a waiter for a core"),
        pytest.param("cpus=24 held=6 waiter 51", 1, True, id="long with a waiter for a core"),
        pytest.param("200 held=4 50", 0, True, id="the time starts when processors run out"),
        pytest.param("held=4 40 other-loop 50", 0, True, id="another loop"),
        pytest.param("held=4 40 +19000 11", 1, True, id="20 us between passes"),
        pytest.param("held=4 40 +19001 50", 0, True, id="a gap"),
        pytest.param("no-core held=4 waiter 60", 0, False, id="no virtual core to give"),
        pytest.param("host-thread held=4 waiter 60", 0, False, id="host thread"),
        pytest.param("MKW_SPIN=0 held=4 waiter 60", 0, False, id="MKW_SPIN=0"),
        pytest.param("MKW_SPIN_HANDOFF_US=10 held=4 11", 1, True, id="MKW_SPIN_HANDOFF_US"),
    ],
)
def test_what_a_wait_gives_up(exe: Path, steps: str, yields: int, clock: bool) -> None:
    passes = sum(int(s) for s in steps.split() if s.isdigit())
    r = srccut.run(exe, *steps.split())
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"{passes} pauses, {yields} yields, clock {'read' if clock else 'not read'}"
