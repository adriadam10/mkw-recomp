"""plat_lib_read_ahead of runtime/platform/linux_sys.c and win32_sys.c, cut from the real sources:

- Linux: every loaded segment with file bytes of the object that holds the address is asked for (MADV_WILLNEED), from
  its page's start, and nothing of the other objects.
- Windows: the whole image that holds the address, in pieces that leave no gap; an address outside an image asks for
  nothing.

Usage: uv run pytest tests/runtime/platform/test_platform_read_ahead.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
LINUX = ROOT / "runtime/platform/linux_sys.c"
WIN32 = ROOT / "runtime/platform/win32_sys.c"

LINUX_HARNESS = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>
static uintptr_t lo[64], hi[64];
static int n;
static int fake_madvise(void *p, size_t len, int advice) {
    if (advice == MADV_WILLNEED && n < 64) lo[n] = (uintptr_t)p, hi[n++] = (uintptr_t)p + len;
    return 0;
}
#define madvise fake_madvise
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)name, (void)stack;
    return fn(arg), 1;
}
#include "sys.inc"
static const char text[] = "data of this executable";
int main(void) {
    plat_lib_read_ahead((const void *)(uintptr_t)main);
    int code = 0, data = 0, aligned = 1, others = 0;
    Dl_info me, at;
    dladdr((void *)(uintptr_t)main, &me);
    for (int i = 0; i < n; i++) {
        code |= (uintptr_t)main >= lo[i] && (uintptr_t)main < hi[i];
        data |= (uintptr_t)text >= lo[i] && (uintptr_t)text < hi[i];
        aligned &= !(lo[i] % (uintptr_t)sysconf(_SC_PAGESIZE));
        others += dladdr((void *)lo[i], &at) && at.dli_fbase != me.dli_fbase;
    }
    printf("ranges %d code %d data %d aligned %d others %d\n", n > 1, code, data, aligned, others);
    return 0;
}
"""

WIN32_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct { void *AllocationBase; int Type; } MEMORY_BASIC_INFORMATION;
typedef struct { int32_t e_lfanew; } IMAGE_DOS_HEADER;
typedef struct { struct { uint32_t SizeOfImage; } OptionalHeader; } IMAGE_NT_HEADERS;
typedef struct { void *VirtualAddress; size_t NumberOfBytes; } WIN32_MEMORY_RANGE_ENTRY;
enum { MEM_PRIVATE = 1, MEM_IMAGE = 2 };
static _Alignas(16) uint8_t image[256];
static size_t VirtualQuery(const void *p, MEMORY_BASIC_INFORMATION *m, size_t n) {
    int in = (const uint8_t *)p >= image && (const uint8_t *)p < image + sizeof image;
    *m = (MEMORY_BASIC_INFORMATION){in ? image : NULL, in ? MEM_IMAGE : MEM_PRIVATE};
    return n;
}
static uint64_t GetTickCount64(void) { return 0; }
static void *GetCurrentProcess(void) { return NULL; }
static uint64_t next, calls;
static int PrefetchVirtualMemory(void *p, uintptr_t n, WIN32_MEMORY_RANGE_ENTRY *r, unsigned long f) {
    (void)p, (void)n, (void)f;
    if ((uint64_t)((uint8_t *)r->VirtualAddress - image) != next) printf("gap at %llu\n", (unsigned long long)next);
    next += r->NumberOfBytes, calls++;
    return 1;
}
static void rt_log(const char *f, ...) { (void)f; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)name, (void)stack;
    return fn(arg), 1;
}
#include "sys.inc"
int main(void) {
    int other;
    ((IMAGE_DOS_HEADER *)image)->e_lfanew = 64;
    ((IMAGE_NT_HEADERS *)(image + 64))->OptionalHeader.SizeOfImage = (20u << 20) + 4096;
    plat_lib_read_ahead(&other);
    printf("outside %llu\n", (unsigned long long)calls);
    plat_lib_read_ahead(image + 100);
    printf("image %llu in %llu\n", (unsigned long long)next, (unsigned long long)calls);
    return 0;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="dl_iterate_phdr")
def test_linux_asks_for_the_object_that_holds_the_code(tmp_path: Path) -> None:
    parts = [srccut.function(LINUX, head) for head in
             ("static int read_ahead_object(", "static void read_ahead_main(", "void plat_lib_read_ahead(")]  # fmt: skip
    out = srccut.run(srccut.build(tmp_path, LINUX_HARNESS, {"sys.inc": "\n".join(parts)})).stdout
    assert out == "ranges 1 code 1 data 1 aligned 1 others 0\n"


def test_windows_asks_for_the_whole_image(tmp_path: Path) -> None:
    parts = ["#define READ_AHEAD_PIECE (8u << 20)"]
    parts += [srccut.function(WIN32, head) for head in ("static void read_ahead_main(", "void plat_lib_read_ahead(")]
    out = srccut.run(srccut.build(tmp_path, WIN32_HARNESS, {"sys.inc": "\n".join(parts)})).stdout
    assert out == f"outside 0\nimage {(20 << 20) + 4096} in 3\n"
