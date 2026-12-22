"""A GPU write into the snapshot of uniforms whose position the walk stamped ahead (runtime/gfx/vk/mem/vk_usnap.c
vk_usnap_drop_pos and drop_apply, MKW_PLAN_DROP, #1294): recording that write still changes the generation, or a draw
after it with the bindings of the one before would keep the copy's old data. The first position stays the lowest, and
a later write into the same region changes nothing.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_usnap_drop.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_usnap.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t lo, hi, off, drop_at; } Reg;
typedef struct { uint64_t lo, hi, fence; } Wrote;
static Reg regs[] = {{0x1000, 0x1100, 0, UINT64_MAX}, {0x2000, 0x2100, 0, UINT64_MAX}};
static Wrote wrote[64];
static struct { int mode, on, nreg, nwr, cwr; Reg *reg; Wrote *wr; uint64_t gen, drops, fence; } U = {
    .mode = 1, .on = 1, .nreg = 2, .cwr = 64, .reg = regs, .wr = wrote};
static uint64_t drops_here;
static void *grow(void *p, int *cap, size_t size) { (void)cap, (void)size; return p; }
static int first_above(uint64_t addr) {
    int i = 0;
    while (i < U.nreg && U.reg[i].hi <= addr) i++;
    return i;
}
#include "cut.c"
int main(int argc, char **argv) {   // "sPOS": the walk stamps a write at POS into the first region; "wPOS": recorded
    for (int i = 1; i < argc; i++) {
        uint64_t pos = strtoull(argv[i] + 1, NULL, 0);
        if (*argv[i] == 's') vk_usnap_drop_pos(0x1080, 16, pos);
        else drop_apply(0x1080, 16, pos);
        printf("%llu:%llu ", (unsigned long long)regs[0].drop_at, (unsigned long long)U.gen);
    }
    printf("%s\n", regs[1].drop_at == UINT64_MAX ? "other kept" : "other dropped");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = "".join(srccut.function(SOURCE, h) for h in ("static void drop_apply(uint64_t addr, uint64_t n, uint64_t pos) {",
                                                       "void vk_usnap_drop_pos("))  # fmt: skip
    return srccut.build(tmp_path_factory.mktemp("usnap_drop"), HARNESS, {"cut.c": cut})


@pytest.mark.parametrize(
    ("steps", "says"),
    [
        (("w7",), "7:1 other kept"),  # no stamp: as before the walk's
        (("s7", "w7"), "7:0 7:1 other kept"),  # stamped ahead: the write still changes the generation
        (("s7", "s9", "w7", "w9"), "7:0 7:0 7:1 7:1 other kept"),  # the second write finds the copy dropped already
        (("s9", "w7"), "9:0 7:1 other kept"),
    ],
)
def test_the_write_changes_the_generation_once(exe: Path, steps: tuple[str, ...], says: str) -> None:
    assert srccut.run(exe, *steps).stdout.strip() == says
