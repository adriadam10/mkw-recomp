"""A new shadow's memory is touched first to last before the pool's bytes go in (runtime/gfx/vk/mem/vk_mem_shadow.c,
MKW_SHADOW_TOUCH), its real function over fresh shared memory:

- one page of every 64 KiB is resident afterwards, the last, shorter step's too, and the bytes are as they were;
- nothing past the end is read (the page there has no access), and nothing at all with the switch off.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_shadow_touch.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_shadow.c"

HARNESS = r"""
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

static int knob, block;
static int rt_knob(const char *name, const char *def) {
    if (strcmp(name, "SHADOW_TOUCH") || strcmp(def, "1")) abort();
    return knob;
}
#define RT_KNOB_ON(m) ((m) == 2 ? block : (m) == 3 ? !block : (m))

#include "touch.inc"

static int fresh(void) {
    enum { PG = 4096, N = 40 * 65536 + 3 * PG };   // 40 steps and a piece of one
    uint8_t *p = mmap(NULL, N + PG, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    unsigned char v[N / PG];
    if (p == MAP_FAILED || mprotect(p + N, PG, PROT_NONE)) return 2;
    p[7 * 65536 + 5] = 99;
    pages_first(p, N);
    if (mincore(p, N, v)) return 3;
    int first = 0;
    for (int i = 0; i < N / PG; i += 65536 / PG) first += v[i] & 1;
    printf("%d of 41, byte %d\n", first, p[7 * 65536 + 5]);
    return munmap(p, N + PG);
}
int main(int argc, char **argv) {
    knob = argc > 1 ? atoi(argv[1]) : 1;
    for (int i = 0; i < 4; i++) {
        block = i == 1 || i == 2;
        if (fresh()) return 1;
    }
    return 0;
}
"""


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the touch is Linux's")
@pytest.mark.parametrize(
    ("switch", "want"),
    [("1", [41] * 4), ("0", [1] * 4), ("2", [1, 41, 41, 1]), ("3", [41, 1, 1, 41])],  # on, off, ab, ba
)
def test_one_page_of_every_64_kib(tmp_path: Path, switch: str, want: list[int]) -> None:
    cut = srccut.between(SOURCE, "#define TOUCH_STEP", "// A shadow just allocated")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"touch.inc": cut}), switch)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.splitlines() == [f"{n} of 41, byte 99" for n in want]
