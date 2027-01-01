"""The log's `cpu:` line (runtime/core/diag/cpuload.c), the whole file built against a scripted machine: two samples a
minute apart, then the thread ends.

- other programs are the machine's load less the game's: #1324's log could not say who had the processors.
- threads of one name go together with their count, the busiest first; under 1% is left out, a nameless one is
  "unnamed".
- a thread's time is what it used since the last sample; an id taken by a new thread counts from zero.
- the core clock is a real number of this machine, not the script's.
- the `memory:` line beside it: a log that ends out of memory says whether the run grew (#1548).

Usage: uv run pytest tests/runtime/core/diag/test_cpuload.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/cpuload.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct { uint32_t id; char name[32]; int64_t cpu_ns; } PlatThreadCpu;
typedef struct { int samples; } PlatLoad;
#define S 1000000000ll

static uint64_t skipped;
static int sleeps, lists;
static uint64_t plat_now_ns(void) {
    struct timespec t;
    timespec_get(&t, TIME_UTC);
    return (uint64_t)t.tv_sec * S + (uint64_t)t.tv_nsec + skipped;
}
static void plat_sleep_ms(uint32_t ms) {
    if (++sleeps == 2) exit(0);
    skipped += ms * 1000000ull;
}
static void plat_thread_background(void) {}
static uint32_t plat_cpu_count(void) { return 16; }
static PlatLoad *plat_load_open_cpu(void) { return calloc(1, sizeof(PlatLoad)); }
static void plat_load_close(PlatLoad *l) { free(l); }
static void plat_cpu_load(PlatLoad *l, float *all, float *game, float *temp) {
    *all = *game = *temp = -1;
    if (l->samples++) *all = 71, *game = 30;
}
static int plat_threads_cpu(PlatThreadCpu *out, int cap) {
    static const PlatThreadCpu a[] = {
        {1, "guest main", 100 * S}, {2, "tex", 5 * S}, {3, "tex", 5 * S}, {4, "old", 90 * S}};
    static const PlatThreadCpu b[] = {{1, "guest main", 130 * S}, {2, "tex", 29 * S}, {3, "tex", 29 * S},
                                      {4, "new", 6 * S}, {5, "", 3 * S}, {6, "idle", S / 10}};
    int second = lists++, n = second ? 6 : 4;
    memcpy(out, second ? b : a, (size_t)n * sizeof *out);
    return n <= cap ? n : 0;
}
static void plat_process_memory(uint64_t *res, uint64_t *prv) { *res = 7398ull << 20, *prv = 15405ull << 20; }
static void plat_mem_info(float *used, float *total, float *proc) { *used = 23463, *total = 30505, *proc = 7398; }
static void plat_commit_info(uint64_t *com, uint64_t *lim) { *com = 30514, *lim = 30521; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)name, (void)stack;
    fn(arg);
    return 1;
}
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
    fflush(stdout);
}

#include "cpuload.inc"

static uint64_t gpu(void) { return 4096ull << 20; }
int main(int argc, char **argv) {
    (void)argv;
    if (argc > 1) gpu_memory_bytes = gpu;
    cpuload_start();
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    code = re.sub(r'^#include "[^"]+"\n', "", SOURCE.read_text(encoding="utf-8"), flags=re.M)
    flags = ("-std=gnu11", "-Wall", "-Werror", "-O2")
    return srccut.build(tmp_path_factory.mktemp("cpuload"), HARNESS, {"cpuload.inc": code}, flags=flags)


def lines(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    out = r.stdout.splitlines()
    assert len(out) == 2, "two lines a sample, none for the first"
    return out


@pytest.fixture(scope="module")
def line(exe: Path) -> str:
    return lines(exe)[0]


def test_memory(exe: Path) -> None:
    assert lines(exe, "gpu")[1] == (
        "memory: this game 7398 MiB resident, 15405 MiB private, 4096 MiB allocated for the GPU; system 23463 of 30505 MiB "
        "in use, commit 30514 of 30521 MiB"
    )
    assert " 0 MiB allocated for the GPU;" in lines(exe)[1]  # no back end yet


def test_other_programs_are_the_rest(line: str) -> None:
    assert line.startswith("cpu: 60 s: the machine 71% busy: this game 30%, other programs 41% (of 16 processors)")


def test_busiest_threads(line: str) -> None:
    assert line.endswith(": tex 80% (2 threads), guest main 50%, new 10%, unnamed 5%")
    assert "; 6 threads, the busiest" in line


def test_core_clock(line: str) -> None:
    m = re.search(r"core clock ([\d.]+) GHz", line)
    assert m
    assert 0.3 < float(m[1]) < 8
