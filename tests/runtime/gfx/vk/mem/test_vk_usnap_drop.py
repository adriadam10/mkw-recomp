"""A GPU write into the snapshot of uniforms whose position the walk stamped ahead (runtime/gfx/vk/mem/vk_usnap.c
vk_usnap_drop_pos and drop_apply, MKW_PLAN_DROP, #1294): recording that write still changes the generation, or a draw
after it with the bindings of the one before would keep the copy's old data. The first position stays the lowest, and
a later write into the same region changes nothing.

The whole snapshot that takes the first batch's place (p2_join) changes the generation too, once: a block's copy is
another from there on.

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


JOIN = r"""
#include <assert.h>
typedef struct { uint64_t addr, n, pos; } Pend;
typedef int PlatMutex, PlatCond;
static int held;
static void plat_mutex_lock(PlatMutex *m) { *m = 1, held++; }
static void plat_mutex_unlock(PlatMutex *m) { *m = 0, held--; }
static struct { PlatMutex lock; PlatCond cv; int state, ok; } P2;
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { assert(*m), (void)c, P2.state = 2; }   // "vk usnap" ends meanwhile
static PlatMutex drop_lock;
static Pend pend[4];
static int npend, split_now;
#define simtrace(...) ((void)0)
#include "join.c"
int main(int argc, char **argv) {   // the whole snapshot made or not, still being made or not, the writes waiting for it
    P2.ok = atoi(argv[1]), P2.state = atoi(argv[2]), npend = atoi(argv[3]), split_now = 1;
    for (int i = 0; i < npend; i++) pend[i] = (Pend){0x1080, 16, 7 + (uint64_t)i};
    for (int i = 0; i < 2; i++) p2_join(), printf("%llu:%d ", (unsigned long long)U.gen, U.nreg);
    assert(!held && !npend && !split_now && argc);
    puts(regs[0].drop_at == 7 ? "dropped" : "kept");
    return 0;
}
"""


@pytest.mark.parametrize(
    ("args", "says"),
    [
        (("1", "2", "0"), "1:2 1:2 kept"),  # joined with no write waiting: another copy all the same
        (("1", "1", "1"), "2:2 2:2 dropped"),  # after a wait, and the write that waited for it
        (("0", "2", "1"), "1:0 1:0 kept"),  # no whole snapshot: no copies
    ],
)
def test_the_whole_snapshot_changes_the_generation_once(tmp_path: Path, args: tuple[str, ...], says: str) -> None:
    drop, join = (srccut.function(SOURCE, h) for h in ("static void drop_apply(uint64_t addr, uint64_t n, uint64_t pos) {",
                                                       "static void p2_join("))  # fmt: skip
    head = HARNESS.split("int main(", 1)[0]
    r = srccut.run(srccut.build(tmp_path, head + JOIN, {"cut.c": drop, "join.c": join}), *args)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stdout + r.stderr
