"""The AVX-512 loops of runtime/platform/avx512.h and their choice at run time (avx512.c),
built from the real sources:

- the choice, on made-up CPUs: on only with every feature the loops are built for and VBMI2 (Skylake-X lowers its clock
  for them), never with MKW_AVX512=0, by the A/B blocks with "ab" and "ba"; a CPU or OS without AVX-512 keeps AVX2
  whatever the setting says.
- avx512_same is !memcmp for every size to 300 at every alignment, and touches no byte past the end (the blocks end at a
  page nobody may read).
- avx512_ne64 gives the bytes that differ; avx512_bl4 the rows of the byte-by-byte copy, both ways, and nothing outside.

The loops themselves are skipped on a CPU without AVX-512; the choice is not.

Usage: uv run pytest tests/runtime/platform/test_avx512.py
"""

from __future__ import annotations

from pathlib import Path
import platform

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
HEADER = ROOT / "runtime/platform/avx512.h"
SOURCE = ROOT / "runtime/platform/avx512.c"

pytestmark = pytest.mark.skipif(platform.machine().lower() not in ("x86_64", "amd64"), reason="x86-64's")

CHOICE = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char *cpu;
static int block, knob;
static int has(const char *f) { char b[32]; snprintf(b, sizeof b, " %s ", f); return strstr(cpu, b) != NULL; }
#define __builtin_cpu_init() ((void)0)
#define __builtin_cpu_supports(f) has(f)
#include "avx512.c"
int main(int argc, char **argv) {
    (void)argc;
    cpu = argv[1], knob = atoi(argv[2]);
    printf("%d", rt_avx512);
    avx512_init();
    for (block = 0; block < 2; block++) avx512_frame(), printf(" %d", rt_avx512);
    printf("\n");
}
"""
HOST_H = r"""
static int block, knob;
static int rt_knob(const char *n, const char *d) { return !strcmp(n, "AVX512") && !strcmp(d, "1") ? knob : -1; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? block : (mode) == 3 ? !block : (mode))
#define rt_log(...) ((void)0)
"""

LOOPS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
static uint8_t *pages(void) {   // two pages, then one nobody may read
    uint8_t *p = VirtualAlloc(NULL, 3 * 4096, MEM_RESERVE, PAGE_NOACCESS);
    return VirtualAlloc(p, 2 * 4096, MEM_COMMIT, PAGE_READWRITE);
}
#else
#include <sys/mman.h>
static uint8_t *pages(void) {
    uint8_t *p = mmap(NULL, 3 * 4096, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    mprotect(p, 2 * 4096, PROT_READ | PROT_WRITE);
    return p;
}
#endif
#include "avx512.h"
int rt_avx512 = 1;
static uint64_t rng = 88172645463325252ull;
static uint32_t rnd(void) { rng ^= rng << 13, rng ^= rng >> 7, rng ^= rng << 17; return (uint32_t)rng; }
static uint32_t gob(uint32_t x, uint32_t y) {   // tex_deswizzle.c's layout, a bit at a time
    return (x & 15) | (y & 1) << 4 | (y >> 1 & 1) << 5 | (x >> 4 & 1) << 6 | (y >> 2 & 1) << 7 | (x >> 5 & 1) << 8;
}
int main(void) {
    __builtin_cpu_init();
    if (!__builtin_cpu_supports("avx512f") || !__builtin_cpu_supports("avx512bw") || !__builtin_cpu_supports("avx512dq") ||
        !__builtin_cpu_supports("avx512vl"))
        return printf("no avx512\n"), 0;
    uint8_t *a = pages(), *b = pages();
    for (int i = 0; i < 8192; i++) a[i] = b[i] = (uint8_t)rnd();
    for (size_t n = 0; n <= 300; n++)
        for (int o = 0; o < 64; o++) {
            uint8_t *x = a + 8192 - n, *y = b + 8192 - n - o;   // x ends at the unreadable page, y at every alignment
            memcpy(y, x, n);
            if (!mem_same(x, y, n)) return printf("equal, not same: %zu %d\n", n, o), 1;
            if (n) {
                size_t at = o < 2 ? (o ? n - 1 : 0) : rnd() % n;
                y[at] ^= (uint8_t)(1u << rnd() % 8);
                if (mem_same(x, y, n)) return printf("changed, same: %zu %zu\n", n, at), 1;
                if (y > b) { y[at] = x[at], y[-1] ^= 1; if (!mem_same(x, y, n)) return printf("before the start\n"), 1; }
            }
        }
    for (int t = 0; t < 4000; t++) {
        uint8_t p[64], q[64];
        uint64_t want = 0;
        for (int i = 0; i < 64; i++) p[i] = (uint8_t)(rnd() % 3), q[i] = (uint8_t)(rnd() % 3), want |= (uint64_t)(p[i] != q[i]) << i;
        if (avx512_ne64(p, q) != want) return printf("ne64 differs\n"), 1;
    }
    enum { GOBS = 5, BLOCK = 1024, PITCH = 64 * GOBS + 13 };
    static uint8_t bl[GOBS * BLOCK], lin[4 * PITCH], want[4 * PITCH], back[GOBS * BLOCK], wbl[GOBS * BLOCK];
    for (int half = 0; half < 2; half++) {
        for (size_t i = 0; i < sizeof bl; i++) bl[i] = (uint8_t)rnd();
        memset(lin, 0xEE, sizeof lin), memset(want, 0xEE, sizeof want), memset(back, 0xEE, sizeof back), memset(wbl, 0xEE, sizeof wbl);
        for (uint32_t y = 0; y < 4; y++)
            for (uint32_t x = 0; x < 64 * GOBS; x++) {
                uint32_t at = x / 64 * BLOCK + gob(x % 64, y + 4 * (uint32_t)half);
                want[y * PITCH + x] = wbl[at] = bl[at];
            }
        avx512_bl4(bl + 128 * half, lin, PITCH, BLOCK, GOBS, 1);
        avx512_bl4(back + 128 * half, lin, PITCH, BLOCK, GOBS, 0);
        if (memcmp(lin, want, sizeof lin)) return printf("rows differ\n"), 1;
        if (memcmp(back, wbl, sizeof back)) return printf("storage differs\n"), 1;
    }
    return printf("ok\n"), 0;
}
"""

ALL = "avx512f avx512bw avx512dq avx512vl bmi2 avx512vbmi2"


@pytest.fixture(scope="module")
def choice(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "avx512.h": HEADER.read_text(encoding="utf-8"),
        "avx512.c": SOURCE.read_text(encoding="utf-8"),
        "host.h": HOST_H,
    }
    return srccut.build(tmp_path_factory.mktemp("choice"), CHOICE, cuts, flags=("-std=gnu11", "-march=x86-64-v3"))


@pytest.mark.parametrize(
    ("cpu", "knob", "want"),
    [
        (ALL, 1, "0 1 1"),  # off until avx512_init
        (ALL, 0, "0 0 0"),
        (ALL, 2, "0 0 1"),  # ab: the B blocks
        (ALL, 3, "0 1 0"),  # ba
        ("avx2 bmi2 fma", 1, "0 0 0"),  # AVX2 only, or an OS that does not save the registers
        ("avx2 bmi2 fma", 2, "0 0 0"),
        ("avx512f avx512bw avx512dq avx512vl bmi2", 1, "0 0 0"),  # Skylake-X: no VBMI2
        *[(" ".join(f for f in ALL.split() if f != gone), 1, "0 0 0") for gone in ALL.split()],
    ],
)
def test_choice(choice: Path, cpu: str, knob: int, want: str) -> None:
    r = srccut.run(choice, f" {cpu} ", str(knob))
    assert r.stdout.split() == want.split(), r.stderr


NOAVX2 = r"""
#include <stdio.h>
#include "avx512.h"
_Static_assert(rt_avx512 == 0, "the AVX-512 loops are compiled in");
int main(void) { printf("%d %d %d\n", (int)rt_avx512, mem_same("abc", "abc", 3), mem_same("abc", "abd", 3)); return 0; }
"""


@pytest.fixture(scope="module")
def loops(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """For x86-64-v3, as the runtime is; the -noavx2 package (v2) has none of them."""
    return srccut.build(tmp_path_factory.mktemp("loops"), LOOPS, {"avx512.h": HEADER.read_text(encoding="utf-8")},
                        flags=("-std=gnu11", "-O2", "-march=x86-64-v3"))  # fmt: skip


def test_the_noavx2_package_has_no_avx(tmp_path: Path) -> None:
    """release.yml stops at any AVX instruction in that package's mkw: at x86-64-v2 the header gives the plain loops."""
    exe = srccut.build(tmp_path, NOAVX2, {"avx512.h": HEADER.read_text(encoding="utf-8")},
                       flags=("-std=gnu11", "-O2", "-march=x86-64-v2"))  # fmt: skip
    assert srccut.run(exe).stdout.strip() == "0 1 0"


def test_loops_match_the_plain_ones(loops: Path) -> None:
    r = srccut.run(loops)
    if r.stdout.strip() == "no avx512":
        pytest.skip("a CPU without AVX-512")
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr
