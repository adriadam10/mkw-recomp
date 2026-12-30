"""plat_code_huge of runtime/platform/linux_sys.c (MKW_GAMELIB_HUGE), cut from the real source: only whole aligned ranges inside
readable code move to private memory. Check a gap before the code, even with huge-page advice rejected. The bytes stay
the same and the code still runs. An address in no loaded object, or too little code, changes nothing.

Usage: uv run pytest tests/runtime/platform/test_linux_code_huge.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
LINUX = ROOT / "runtime/platform/linux_sys.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#define MIB 1048576u
static struct dl_phdr_info obj;
static int iterate(int (*cb)(struct dl_phdr_info *, size_t, void *), void *arg) {
    if (obj.dlpi_phnum) return cb(&obj, sizeof obj, arg);
    return dl_iterate_phdr(cb, arg);
}
#define dl_iterate_phdr iterate
#define madvise(a, n, how) ((void)0)   // the kernel can decline either advice
#include "sys.inc"
__asm__(".text\n.zero 9 * 1048576\n");   // the program's code: a little over 9 MiB
static int answer(int x) { return x * 3; }

// bytes of [lo, hi) that lie in executable mappings of no file
static uint64_t apart(uintptr_t lo, uintptr_t hi) {
    char line[512], perm[8];
    unsigned long a, b, off, inode;
    uint64_t n = 0;
    FILE *f = fopen("/proc/self/maps", "r");
    while (fgets(line, sizeof line, f))
        if (sscanf(line, "%lx-%lx %7s %lx %*s %lu", &a, &b, perm, &off, &inode) == 5 && !inode && !strcmp(perm, "r-xp") &&
            a < hi && b > lo)
            n += (b < hi ? b : hi) - (a > lo ? a : lo);
    fclose(f);
    return n;
}

// A readable first segment, a guard page and code aligned for a larger host page size. Rounding down into the
// gap would fault in memcpy. The code and each end outside the complete 2 MiB ranges must keep their permissions.
static void gap(void) {
    char *all = mmap(NULL, 10 * MIB, PROT_NONE, MAP_ANONYMOUS | MAP_PRIVATE, -1, 0);
    if (all == MAP_FAILED) abort();
    uintptr_t base = ((uintptr_t)all + 2 * MIB - 1) & ~(uintptr_t)(2 * MIB - 1);
    uintptr_t code = base + 65536;
    if (mprotect((void *)code, 6 * MIB, PROT_READ | PROT_EXEC)) abort();
    ElfW(Phdr) ph[] = {
        {.p_type = PT_LOAD, .p_flags = PF_R, .p_filesz = 4096},
        {.p_type = PT_LOAD, .p_flags = PF_X, .p_vaddr = 65536, .p_filesz = 6 * MIB},
    };
    obj = (struct dl_phdr_info){.dlpi_addr = base, .dlpi_phdr = ph, .dlpi_phnum = 2};
    if (plat_code_huge((void *)code, 4 * MIB)) abort();   // no read permission
    ph[1].p_flags |= PF_R;
    if (plat_code_huge((void *)code, 0) || plat_code_huge((void *)code, MIB)) abort();
    if (plat_code_huge((void *)code, 4 * MIB) != 2 * MIB) abort();
    if (plat_code_huge((void *)code, UINT64_MAX) != 4 * MIB) abort();   // clamp before adding
    if (munmap(all, 10 * MIB)) abort();
    obj.dlpi_phnum = 0;
}

int main(void) {
    gap();
    CodeRange r = {.code = (uintptr_t)answer};
    dl_iterate_phdr(code_range, &r);
    size_t n = r.end - r.exec;
    uint8_t *before = malloc(n);
    memcpy(before, (void *)r.exec, n);
    uintptr_t lo = r.exec & ~(uintptr_t)(2 * MIB - 1);
    printf("elsewhere %d\n", (int)plat_code_huge(before, 4 * MIB));
    uint64_t got = plat_code_huge((const void *)(uintptr_t)answer, 4 * MIB);
    printf("whole %d some %d most %d moved %d\n", !(got % (2 * MIB)), got >= 2 * MIB, got <= 4 * MIB,
           apart(lo, r.end) == got);
    printf("same %d runs %d\n", !memcmp(before, (void *)r.exec, n), answer(14));
    return 0;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="dl_iterate_phdr and mremap")
def test_the_codes_start_moves_and_stays_the_same(tmp_path: Path) -> None:
    text = LINUX.read_text(encoding="utf-8")
    kind = next(line for line in text.splitlines() if line.startswith("typedef struct") and line.endswith("CodeRange;"))
    parts = [kind] + [srccut.function(LINUX, h) for h in ("static int code_range(", "uint64_t plat_code_huge(")]
    out = srccut.run(srccut.build(tmp_path, HARNESS, {"sys.inc": "\n".join(parts)})).stdout
    assert out == "elsewhere 0\nwhole 1 some 1 most 1 moved 1\nsame 1 runs 42\n"
