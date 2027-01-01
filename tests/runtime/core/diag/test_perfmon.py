"""What a sample of the full performance overlay costs and says (runtime/core/diag/perfmon.c sampler), the whole file
built against a scripted machine.

- the process's threads are listed once a sample, not once for each number: on Windows a list takes milliseconds (#1541).
- the system's GPU counters are asked only for what the vendor's library does not give: Windows keeps one for each
  engine of each process, and NVML answers the same in microseconds (#1541).
- "CPU render" is the busiest "vk " thread, per frame: with the replay and its chunks on threads of their own, the
  recorder alone is not what holds a frame up.

Usage: uv run pytest tests/runtime/core/diag/test_perfmon.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/perfmon.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "perfmon.h"

typedef int PlatMutex, PlatCond;
typedef struct PlatThread PlatThread;
typedef struct { uint32_t id; char name[32]; int64_t cpu_ns; } PlatThreadCpu;
typedef struct { int unused; } PlatLoad;
enum { PLAT_GPU_LOAD = 1, PLAT_GPU_VRAM = 2 };
enum { PERF_PIPE, PERF_TEX, PERF_N };
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
#define MS 1000000ll

static int nvml, lists, waits;   // nvml: 0 no library, 1 without the utilization call, 2 whole
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_signal(PlatCond *c) { (void)c; }
static void plat_cond_wait_ns(PlatCond *c, PlatMutex *m, uint64_t ns);
static uint64_t plat_now_ns(void) { return 10000 * MS; }
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *name) {
    (void)name;
    fn(arg);
    return (PlatThread *)&lists;
}
static void plat_thread_detach(PlatThread *t) { (void)t; }

// two lists, 10 frames apart
static int plat_threads_cpu(PlatThreadCpu *out, int cap) {
    static const PlatThreadCpu a[] = {
        {1, "guest main", 100 * MS}, {2, "vk recorder", 50 * MS}, {3, "vk chunks", 10 * MS}, {4, "vk chunks", 900 * MS}};
    static const PlatThreadCpu b[] = {
        {1, "guest main", 180 * MS}, {2, "vk recorder", 60 * MS}, {3, "vk chunks", 130 * MS}, {4, "vk chunks", 910 * MS},
        {5, "vk replay", 999 * MS}, {6, "tex", 999 * MS}};
    int second = lists++ > 0, n = second ? 6 : 4;
    memcpy(out, second ? b : a, (size_t)n * sizeof *out);
    return n <= cap ? n : 0;
}

static PlatLoad *plat_load_open(const uint8_t *luid, unsigned gpu) {
    (void)luid;
    printf("counters %u\n", gpu);
    return calloc(1, sizeof(PlatLoad));
}
static void plat_load_close(PlatLoad *l) { free(l); }
static void plat_cpu_load(PlatLoad *l, float *all, float *game, float *temp) { (void)l, *all = 50, *game = 40, *temp = -1; }
static void plat_gpu_load(PlatLoad *l, float *load, float *vram) { (void)l, *load = *vram = -1; }
static void plat_mem_info(float *used, float *total, float *game) { *used = *total = *game = 1; }
static void sysinfo_cpu_name(char *out, size_t n) { snprintf(out, n, "cpu"); }

static int nv_init(void) { return 0; }
static int nv_count(unsigned *n) { return *n = 1, 0; }
static int nv_handle(unsigned i, void **d) { return (void)i, *d = &nvml, 0; }
static int nv_name(void *d, char *out, unsigned n) { return (void)d, snprintf(out, n, "RTX 4060"), 0; }
static int nv_util(void *d, unsigned *v) { return (void)d, v[0] = 77, v[1] = 5, 0; }
static int nv_mem(void *d, unsigned long long *v) { return (void)d, v[0] = 8ull << 30, v[1] = 3ull << 30, v[2] = 5ull << 30, 0; }
static void *plat_lib_open(const char *name) { return nvml && strstr(name, "nv") ? &nvml : NULL; }
static void *plat_lib_sym(void *lib, const char *name) {
    (void)lib;
    return strstr(name, "Init") ? (void *)nv_init : strstr(name, "Count") ? (void *)nv_count
         : strstr(name, "HandleByIndex") ? (void *)nv_handle : strstr(name, "GetName") ? (void *)nv_name
         : strstr(name, "Utilization") && nvml == 2 ? (void *)nv_util : strstr(name, "MemoryInfo") ? (void *)nv_mem : NULL;
}

static void perf_set_overlay(int mode) { (void)mode; }
static uint64_t perf_gpu_busy_total(void) { return 0; }
static void rt_log(const char *fmt, ...) { (void)fmt; }

#include "perfmon.inc"

static void plat_cond_wait_ns(PlatCond *c, PlatMutex *m, uint64_t ns) {
    (void)c, (void)m, (void)ns;
    static const uint64_t no_wait[PERF_N];
    if (++waits == 2) { g_smp.want = 0; return; }
    for (int i = 0; i < 10; i++) perfmon_frame(0, 16 * MS, no_wait, 0, 0);
}

int main(int argc, char **argv) {
    nvml = argc > 1 ? atoi(argv[1]) : 0;
    perfmon_set_gpu("NVIDIA GeForce RTX 4060 Laptop GPU", NULL, -1, 8188);
    perfmon_mode(2);
    printf("lists %d\n", lists);
    printf("main %.1f render %.1f\n", g_stats.main_cpu_ms, g_stats.render_cpu_ms);
    printf("gpu %.0f vram %.0f\n", g_stats.gpu_pct, g_stats.vram_used_mb);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    code = re.sub(r'^#include "[^"]+"\n', "", SOURCE.read_text(encoding="utf-8"), flags=re.M)
    cuts = {"perfmon.inc": code, "perfmon.h": (SOURCE.parent / "perfmon.h").read_text(encoding="utf-8")}
    return srccut.build(tmp_path_factory.mktemp("perfmon"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-O2"))


def out(exe: Path, nvml: int) -> dict[str, str]:
    r = srccut.run(exe, str(nvml))
    assert r.returncode == 0, r.stderr
    return dict(line.split(" ", 1) for line in r.stdout.splitlines())


def test_the_threads_are_listed_once_a_sample(exe: Path) -> None:
    # one when it starts and one for the sample with frames since; the first sample has none to divide by
    assert out(exe, 0)["lists"] == "2"


def test_render_is_the_busiest_render_thread(exe: Path) -> None:
    # the game's 80 ms and one chunk thread's 120 over 10 frames; a thread without a time before counts for nothing
    assert out(exe, 0)["main"] == "8.0 render 12.0"


@pytest.mark.parametrize(
    ("nvml", "counters", "gpu"), [(0, "3", "-1 vram -1"), (1, "1", "-1 vram 5120"), (2, "0", "77 vram 5120")]
)
def test_the_system_counts_only_what_the_driver_does_not(exe: Path, nvml: int, counters: str, gpu: str) -> None:
    assert (out(exe, nvml)["counters"], out(exe, nvml)["gpu"]) == (counters, gpu)
