"""The CPU part of runtime/platform/win32_load.c, cut from the real source and run with Win32's own calls (Windows, or
Wine): what the log's `cpu:` line (runtime/core/diag/cpuload.c) reads.

- plat_threads_cpu: every thread of this process with its id, description and CPU time, at most cap; a description
  longer than the field is cut and ended. The list is Toolhelp's for this process, made without Toolhelp: walking the
  whole machine's threads for it kept a processor for 61 to 68 ms in the game on 4 processors (30/12/2026), once a
  minute for the log and four times a second for the full performance overlay. A thread that has ended is not listed,
  whoever keeps its handle.
- plat_threads_cpu_ns_named: the sum for a name, -1 for one no thread has.
- plat_load_open_cpu: plat_cpu_load gives both percentages from its second call on, and no temperature.
- busy_pct (any system): the share not idle; the process's own when idle grew by more than the whole.

Usage: uv run pytest tests/runtime/platform/test_win32_load.py
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

import srccut
import winenv

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32_load.c"
MINGW = ROOT / "build/win/llvm-mingw/bin/x86_64-w64-mingw32-clang"

HARNESS = r"""
#define _WIN32_WINNT 0x0A00
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>
#include <pdh.h>
#include <pdhmsg.h>
#include <tlhelp32.h>

typedef struct { uint32_t id; char name[32]; int64_t cpu_ns; } PlatThreadCpu;
typedef struct { PDH_HQUERY q; PDH_HCOUNTER c[2]; } PdhQuery;
typedef struct PlatLoad PlatLoad;
static uint64_t ft64(FILETIME f) { return (uint64_t)f.dwHighDateTime << 32 | f.dwLowDateTime; }
static struct { PDH_STATUS (WINAPI *collect)(PDH_HQUERY); } pdh;
static PDH_FMT_COUNTERVALUE_ITEM_W *pdh_items(PDH_HCOUNTER c, DWORD *n) { return (void)c, *n = 0, NULL; }

// Toolhelp, for the test's own list; the runtime's use of it is counted
static int toolhelp;
static HANDLE WINAPI counted_snapshot(DWORD flags, DWORD pid) {
    return toolhelp++, CreateToolhelp32Snapshot(flags, pid);
}
#define CreateToolhelp32Snapshot counted_snapshot
#include "load.inc"
#undef CreateToolhelp32Snapshot

// How many of this process's threads Toolhelp lists, and how many of them are in t
static void same_as_toolhelp(const PlatThreadCpu *t, int n) {
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
    THREADENTRY32 te = {.dwSize = sizeof te};
    int all = 0, found = 0;
    for (BOOL ok = Thread32First(snap, &te); ok; ok = Thread32Next(snap, &te)) {
        if (te.th32OwnerProcessID != GetCurrentProcessId()) continue;
        all++;
        for (int i = 0; i < n; i++) found += t[i].id == te.th32ThreadID;
    }
    CloseHandle(snap);
    printf("same %d %d\n", all == n && found == n, toolhelp);
}

static volatile LONG spun, leave;
static DWORD WINAPI spin(void *name) {   // 400 ms of CPU, then asleep until the end
    SetThreadDescription(GetCurrentThread(), name);
    FILETIME a, b, k, u;
    do GetThreadTimes(GetCurrentThread(), &a, &b, &k, &u); while (ft64(k) + ft64(u) < 4000000);
    InterlockedIncrement(&spun);
    while (!leave) Sleep(1);
    return 0;
}

static DWORD WINAPI ends(void *p) { return (void)p, 0; }

int main(void) {
    float all, game, temp;
    PlatLoad *l = plat_load_open_cpu();
    plat_cpu_load(l, &all, &game, &temp);
    printf("first %d %d\n", all < 0, game < 0);
    DWORD id;
    HANDLE a = CreateThread(NULL, 0, spin, L"vk replay", 0, &id);
    HANDLE b = CreateThread(NULL, 0, spin, L"a description longer than the thirty-two bytes", 0, NULL);
    while (spun < 2) Sleep(1);
    Sleep(50);
    plat_cpu_load(l, &all, &game, &temp);
    printf("second %d %d %d\n", all > 0 && all <= 100, game > 0 && game <= 100, temp < 0);
    HANDLE gone = CreateThread(NULL, 0, ends, NULL, 0, NULL);
    WaitForSingleObject(gone, INFINITE);   // its handle stays open: NtGetNextThread still lists it
    static PlatThreadCpu t[64], again[64];
    DWORD before = 0, after = 0;
    GetProcessHandleCount(GetCurrentProcess(), &before);
    int n = plat_threads_cpu(t, 64);
    for (int i = 0; i < 80; i++) plat_threads_cpu(again, i % 4 == 3 ? 64 : i % 4);   // cut short at 0, 1, 2, and whole
    GetProcessHandleCount(GetCurrentProcess(), &after);
    printf("handles %d\n", (int)(after - before) < 10);
    same_as_toolhelp(t, n);
    printf("count %d %d\n", n >= 3, plat_threads_cpu(t + 60, 1));
    for (int i = 0; i < n; i++) {
        if (t[i].id == id) printf("named %s %d\n", t[i].name, t[i].cpu_ns >= 300000000 && t[i].cpu_ns < 5000000000);
        if (!strncmp(t[i].name, "a desc", 6)) printf("cut %d\n", (int)strlen(t[i].name));
    }
    printf("sum %d %d\n", plat_threads_cpu_ns_named("vk replay") >= 300000000, (int)plat_threads_cpu_ns_named("nobody"));
    leave = 1;
    WaitForSingleObject(a, INFINITE), WaitForSingleObject(b, INFINITE);
    return 0;
}
"""


BUSY = r"""
#include <stdint.h>
#include <stdio.h>
#include "busy.inc"
int main(void) {   // whole, idle, this process's own
    int over = 0;   // no idle time at all: 100, not 100.00001, for every length of the whole
    for (uint64_t total = 100000; total < 3000000; total += 15625) over += busy_pct(total, 0, 0) > 100;
    printf("%.0f %.0f %.0f %.0f %d\n", busy_pct(1000, 400, 100), busy_pct(1000, 1001, 250), busy_pct(1000, 0, 0),
           busy_pct(1000, 1500, 1200), over);
    return 0;
}
"""


def test_idle_time_over_the_whole_is_not_a_wrapped_number(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, BUSY, {"busy.inc": srccut.function(SOURCE, "static float busy_pct(")})
    assert srccut.run(exe).stdout.split() == ["60", "25", "100", "100", "0"]


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> dict[str, str]:
    wine = shutil.which("wine")
    if os.name != "nt" and not (MINGW.exists() and wine):
        pytest.skip("Win32 calls: Windows, or llvm-mingw (tools/build/windeps.py) and Wine")
    cut = srccut.between(SOURCE, "struct PlatLoad {", "static uint8_t g_luid") + "".join(
        srccut.function(SOURCE, head)
        for head in (
            "static float busy_pct(",
            "PlatLoad *plat_load_open_cpu(",
            "void plat_cpu_load(",
            "HANDLE win32_next_thread(",
            "int plat_threads_cpu(",
            "int64_t plat_threads_cpu_ns_named(",
        )  # fmt: skip
    )
    exe = srccut.build(tmp_path_factory.mktemp("load"), HARNESS, {"load.inc": cut},
                       cc=None if os.name == "nt" else str(MINGW))  # fmt: skip
    env = dict(os.environ) if os.name == "nt" else {**os.environ, **winenv.wine_env()}
    cmd = [str(exe)] if os.name == "nt" else [str(wine), str(exe)]
    # Wine's first process can start services that inherit a capture pipe: a file does not wait for them
    with tempfile.TemporaryFile() as f:
        p = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
        f.seek(0)
        text = f.read().decode().replace("\r\n", "\n")
    assert p.returncode == 0, text
    return dict(line.split(" ", 1) for line in text.splitlines())


def test_load_from_the_second_call_on(out: dict[str, str]) -> None:
    assert out["first"] == "1 1"
    assert out["second"] == "1 1 1"


def test_threads_with_their_descriptions_and_cpu_time(out: dict[str, str]) -> None:
    assert out["count"] == "1 1"
    assert out["named"] == "vk replay 1"


def test_the_list_is_this_process_alone_and_whole(out: dict[str, str]) -> None:
    assert out["same"] == "1 0"


def test_no_thread_handle_is_left_open(out: dict[str, str]) -> None:
    assert out["handles"] == "1"


def test_a_long_description_is_cut_and_ended(out: dict[str, str]) -> None:
    assert out["cut"] == "31"


def test_sum_by_name(out: dict[str, str]) -> None:
    assert out["sum"] == "1 -1"
