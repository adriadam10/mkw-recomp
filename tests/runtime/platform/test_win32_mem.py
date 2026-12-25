"""The lazy tables of runtime/platform/win32_mem.c (plat_mem_alloc_lazy, lazy_table_fault), cut from the real source
and built on any host against a scripted VirtualAlloc: a reservation is committed 64 KiB at a time at its first touch,
the last chunk cut at the reservation's end, a fault outside every table left to the next handler, a failed commit a
fatal error with the address instead of a fault retried forever, and no more than 32 tables. A commit refused for lack of
memory is asked for again for 5 s (commit_wait: the page file grows after the refusal, #467), any other error is not. Also
the exception names the crash log gives (crash_reason).

Usage: uv run pytest tests/runtime/platform/test_win32_mem.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32_mem.c"

HARNESS = r"""
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef long LONG;
typedef unsigned long DWORD;
enum { MEM_RESERVE = 1, MEM_COMMIT = 2, PAGE_READWRITE = 4 };
enum {
    EXCEPTION_ACCESS_VIOLATION = 1, EXCEPTION_ILLEGAL_INSTRUCTION, EXCEPTION_INT_DIVIDE_BY_ZERO,
    EXCEPTION_PRIV_INSTRUCTION, EXCEPTION_STACK_OVERFLOW, EXCEPTION_IN_PAGE_ERROR, EXCEPTION_BREAKPOINT,
};
enum { ERROR_NOT_ENOUGH_MEMORY = 8, ERROR_INVALID_ADDRESS = 487, ERROR_COMMITMENT_LIMIT = 1455 };
static LONG InterlockedIncrement(volatile LONG *p) { return ++*p; }
static int plat_inc32(volatile int32_t *p) { return ++*p; }
static DWORD error = ERROR_COMMITMENT_LIMIT;
static int slept;
static void SetLastError(DWORD e) { error = e; }
static void Sleep(DWORD ms) { slept += (int)ms; }
#define rt_log(...) (printf(__VA_ARGS__), puts(""))
static void MemoryBarrier(void) {}
static DWORD GetLastError(void) { return error; }
static uintptr_t next_base = 0x10000000, last_c, last_n;
static int commits, fail;
static void *VirtualAlloc(void *at, size_t n, int type, int prot) {
    (void)prot;
    if (type == MEM_RESERVE) {
        uintptr_t p = next_base;
        next_base += (n + 0xffff) & ~(size_t)0xffff;
        return (void *)p;
    }
    if (fail) return fail--, NULL;
    commits++, last_c = (uintptr_t)at, last_n = n;
    return at;
}
static void rt_fatal(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    puts("");
    exit(3);
}

#include "lazy.inc"
#include "reason.inc"

int main(int argc, char **argv) {
    uintptr_t t = (uintptr_t)plat_mem_alloc_lazy(0x31000);   // 3 chunks and a 4 KiB page
    assert(t == 0x10000000);
    assert(lazy_table_fault(t + 0x12345) && last_c == t + 0x10000 && last_n == 0x10000);
    assert(lazy_table_fault(t) && last_c == t && last_n == 0x10000);
    assert(lazy_table_fault(t + 0x30fff) && last_c == t + 0x30000 && last_n == 0x1000);   // cut at the end
    assert(!lazy_table_fault(t + 0x31000) && !lazy_table_fault(t - 1) && commits == 3);
    assert(!strcmp(crash_reason(EXCEPTION_STACK_OVERFLOW), "stack overflow"));
    assert(!strcmp(crash_reason(EXCEPTION_ACCESS_VIOLATION), "access violation"));
    assert(crash_reason(EXCEPTION_BREAKPOINT) == NULL);
    if (argc > 1 && !strcmp(argv[1], "full")) {
        for (int i = 1; i < 32; i++) assert(plat_mem_alloc_lazy(0x1000));
        assert(!plat_mem_alloc_lazy(0x1000));   // 32 tables at most
    }
    if (argc > 1 && !strcmp(argv[1], "fail")) fail = 1 << 20, lazy_table_fault(t + 0x20000);
    if (argc > 1 && !strcmp(argv[1], "grows")) {
        fail = 3;   // refused three times, then the page file has grown
        int ok = plat_mem_commit(0x5000000, 0x200000);
        printf("commit %d slept %d\n", ok, slept);
        slept = 0, fail = 1 << 20;
        ok = plat_mem_commit(0x5000000, 0x200000);
        printf("commit %d slept %d error %lu\n", ok, slept, GetLastError());
        slept = 0, error = ERROR_INVALID_ADDRESS;
        ok = plat_mem_commit(0x5000000, 0x200000);
        printf("commit %d slept %d error %lu\n", ok, slept, GetLastError());
    }
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "lazy.inc": srccut.between(SOURCE, "#define LZ_MAX", "void rt_fatal(")
        + srccut.between(SOURCE, "#define COMMIT_WAIT_MS", "// fault_veh:")
        + srccut.function(SOURCE, "static int lazy_table_fault(")
        + srccut.function(SOURCE, "int plat_mem_commit("),
        "reason.inc": srccut.function(SOURCE, "static const char *crash_reason("),
    }
    return srccut.build(tmp_path_factory.mktemp("win32_mem"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_lazy_commit_by_chunks(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_at_most_32_tables(exe: Path) -> None:
    assert srccut.run(exe, "full").stdout == "ok\n"


def test_failed_commit_is_fatal_with_the_address(exe: Path) -> None:
    r = srccut.run(exe, "fail")
    assert r.returncode == 3
    assert "commit of 0x10020000+0x10000 for an access at 0x10020000 failed (error 1455)" in r.stdout


def test_commit_waits_for_the_page_file(exe: Path) -> None:
    out = srccut.run(exe, "grows").stdout.splitlines()
    assert "out of memory for 150 ms, then gave 0x5000000+0x200000" in out[0]
    assert out[1:4] == ["commit 1 slept 150", "commit 0 slept 5000 error 1455", "commit 0 slept 0 error 487"]
