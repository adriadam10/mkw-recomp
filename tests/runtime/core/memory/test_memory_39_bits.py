"""The memory layout on a kernel with 39-bit user addresses, which most Android ones are: mem_init of
runtime/core/memory/memory.c and the page marks table of memory_marks.c, over the real runtime/platform/linux_mem.c.

Why: the table was at 0x500000000000, which such a kernel does not have, and every start died there with "the page marks
table is not free after 20 attempts" (#1458). The PCs at hand have 47 bits, so the program's own mmap stands in for the
kernel: a fixed range that reaches past 2^39 gives ENOMEM, and the rest goes under it, where the program's libraries were
on that device. It checks that every region finds its place at the first attempt, and that the marks of the first and the
last page of each one land in the table. Linux only.

Usage: uv run pytest tests/runtime/core/memory/test_memory_39_bits.py
"""

import subprocess
import sys
from pathlib import Path

import pytest

import srccut

ROOT = srccut.ROOT
SOURCE = ROOT / "runtime/core/memory/memory.c"
MARKS = ROOT / "runtime/core/memory/memory_marks.c"
sys.path.insert(0, str(ROOT / "recomp"))
import layout  # noqa: E402

HARNESS = r"""
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/syscall.h>
#include <unistd.h>
#include "host.h"
#include "gamelib.h"
#include "platform/platform.h"

// The kernel's side: 39 bits
static uint64_t top = 0x7b62b69000ull;   // where the first library was on the device of #1458
void *mmap(void *at, size_t n, int prot, int flags, int fd, off_t off) {
    uint64_t a = (uint64_t)(uintptr_t)at;
    if (flags & (MAP_FIXED | MAP_FIXED_NOREPLACE)) {
        if (a + n > 1ull << 39) return errno = ENOMEM, MAP_FAILED;
    } else {
        top -= (n + 0xffff) & ~0xffffull;
        a = top, flags |= MAP_FIXED_NOREPLACE;
    }
    return (void *)syscall(SYS_mmap, a, n, prot, flags, fd, off);
}

// What memory.c and linux_mem.c take from the rest of the runtime
void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
void alt_stack(void) {}
#define rt_log(...) ((void)0)
#define rt_fatal(...) (printf("fatal: " __VA_ARGS__), puts(""), exit(1))
#define cfg_get(name) ((const char *)NULL)
#define cfg_init() ((void)0)
#define mem_marks_config() ((void)0)
#define plat_mem_fault_hook(f) ((void)0)
#define plat_mem_lazy_hook(f) ((void)0)
static void reexec_or_fail(const char *what) { printf("fatal: %s is not free\n", what), exit(1); }
static const RtGameModule module = {.name = "main", .base = FIRST_BASE, .size = 0xf000000};
static const RtGame game = {.modules = &module, .nmodules = 1};
static const RtGame *game_of_the_test(void) { return &game; }
#define rt_game game_of_the_test
static RtGuestLayout L;
static uint64_t mods_lo, mods_hi;
static uint8_t *alias_pages;
#include "marks.inc"
#include "memory.inc"

static int bad;
static void marked(const char *name, RtRange r) {
    uint64_t ends[2] = {r.base, r.base + r.size - 1};
    if (r.base + r.size > 1ull << 39) bad++, printf("%s ends above 2^39\n", name);
    for (int i = 0; i < 2; i++) {
        RT_MARK(ends[i]);
        if (marks[ends[i] / PAGE] != 1) bad++, printf("%s: no mark for %#llx\n", name, (unsigned long long)ends[i]);
    }
}
int main(void) {
    mem_init();
    marked("modules", (RtRange){mods_lo, mods_hi - mods_lo});
    marked("kernel", L.kernel), marked("hostfn", L.hostfn), marked("stack", L.stack);
    marked("heap", L.heap), marked("alias", L.alias);
    marked("the last page", (RtRange){RT_ADDRESS_LIMIT - PAGE, PAGE});
    puts(bad ? "bad" : "ok");
    return bad != 0;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the address limit is a Linux kernel's")
def test_everything_fits_in_39_bits(tmp_path: Path) -> None:
    (tmp_path / "marks.inc").write_text(
        srccut.between(MARKS, "#define PAGE 0x1000ull", "#define MODE_CHECK")
        + srccut.function(MARKS, "int mem_marks_init(void)"),
        encoding="utf-8",
    )
    (tmp_path / "memory.inc").write_text(
        srccut.between(SOURCE, "#define GiB", "#define SYSTEM_RESOURCE_BUDGET")
        + srccut.function(SOURCE, "static uint64_t align_up(")
        + srccut.function(SOURCE, "static int reserve_at(")
        + srccut.function(SOURCE, "void mem_init(void)"),
        encoding="utf-8",
    )
    (tmp_path / "t.c").write_text(HARNESS, encoding="utf-8")
    folders = (".", "cpu", "core", "core/base", "core/boot", "platform")
    inc = [f"-I{ROOT / 'runtime' / d}" for d in folders]
    subprocess.run(
        [srccut.project_clang(tmp_path), "-O1", "-std=gnu11", f"-DFIRST_BASE={layout.FIRST_BASE:#x}ull",
         f"-I{tmp_path}", *inc, str(tmp_path / "t.c"), str(ROOT / "runtime/platform/linux_mem.c"),
         str(ROOT / "runtime/platform/linux_share.c"), "-o", str(tmp_path / "t")],
        check=True,
    )  # fmt: skip

    r = subprocess.run([str(tmp_path / "t")], capture_output=True, text=True, timeout=60)

    assert r.stdout.strip() == "ok", r.stdout + r.stderr
