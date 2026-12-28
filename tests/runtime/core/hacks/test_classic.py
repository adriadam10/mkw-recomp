"""Classic Grand Prix's recheck before it writes (runtime/core/hacks/classic.c live_still_matches), cut from the source
over model memory: the scan takes seconds, so a place it found may have been freed or reused by the time it writes
(1d3ed31e).

- a hit whose three words still hold the game's values, or Classic's, is written; one with a word changed is not.
- a word in memory that is no longer readable, or whose readable range ends inside it, stops the hit.
- the scan reads a copy (live_scan_copy): a page the game frees while it runs is left out, and the groups before and
  after it are still found (#1318, #1325: the scan read the page itself and the game closed).

Usage: uv run pytest tests/runtime/core/hacks/test_classic.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/classic.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
typedef struct { uint32_t orig, classic; uint16_t group; uint8_t kind; } ClassicSlot;
typedef struct { uint64_t at; int first, count, stride; } LiveHit;
static uint32_t mem[64];
static int unreadable = -1, short_end = -1;   // the word index that is not readable / whose range ends inside it
static int plat_mem_state(uint64_t at, uint64_t end, uint64_t *range_end) {
    int k = (int)((at - (uint64_t)(uintptr_t)mem) / 4);
    *range_end = k == short_end ? at + 2 : end;
    return k == unreadable ? PLAT_PROT_NONE : k % 2 ? PLAT_PROT_READ : PLAT_PROT_RW;
}

static int hole = -1;   // the page of big that is gone
static _Alignas(4096) uint32_t big[16 * 1024];
static int plat_mem_read(uint64_t at, void *out, size_t n) {
    uint64_t base = (uint64_t)(uintptr_t)big, gone = base + (uint64_t)hole * 4096;
    if (hole >= 0 && at < gone + 4096 && at + n > gone) return 0;
    memcpy(out, (const void *)(uintptr_t)at, n);
    return 1;
}
#define LIVE_STRIDE 1024
#define LIVE_HITS 1024
#define LIVE_MIN 3
#include "scan.inc"
#include "recheck.inc"

static int scan(void) {
    static const ClassicSlot sl[] = {{10, 110, 1, 0}, {11, 111, 1, 0}, {12, 112, 1, 0}};
    static uint8_t bits[8192];
    static uint32_t buf[16 * 1024];
    static LiveHit hit[LIVE_HITS];
    bits[10 >> 3] |= 1 << (10 & 7), bits[110 >> 3] |= 1 << (110 & 7);
    for (int g = 0; g < 3; g++)   // a group in pages 1, 6 and 14
        for (int k = 0; k < 3; k++) big[(g == 0 ? 1 : g == 1 ? 6 : 14) * 1024 + 8 + k * 4] = (uint32_t)(10 + k);
    int n = live_scan_copy((uint64_t)(uintptr_t)big, sizeof big, buf, sl, 3, bits, hit, 0);
    for (int i = 0; i < n; i++) printf("%d ", (int)((hit[i].at - (uint64_t)(uintptr_t)big) / 4096));
    printf("\n");
    return 0;
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "scan")) return hole = atoi(argv[2]), scan();
    static const ClassicSlot sl[] = {{0, 0, 0, 0}, {10, 110, 1, 0}, {11, 111, 1, 0}, {12, 112, 1, 0}};
    LiveHit h = {(uint64_t)(uintptr_t)&mem[4], 1, 3, 12};   // words 4, 7, 10
    const char *s = argv[1];
    uint32_t v[3] = {10, 11, 12};
    if (!strcmp(s, "classic")) v[0] = 110, v[1] = 111, v[2] = 112;
    if (!strcmp(s, "mixed")) v[1] = 111;
    if (!strcmp(s, "reused")) v[2] = 0xdead;
    mem[4] = v[0], mem[7] = v[1], mem[10] = v[2];
    if (!strcmp(s, "unmapped")) unreadable = 7;
    if (!strcmp(s, "short")) short_end = 10;
    printf("%d\n", live_still_matches(&h, sl));
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "recheck.inc": srccut.function(SOURCE, "static int live_still_matches("),
        "scan.inc": "\n".join(
            srccut.function(SOURCE, head)
            for head in (
                "static int live_group(",
                "static int live_group_at(",
                "static int live_words(",
                "static int live_scan_copy(",
            )
        ),
    }
    return srccut.build(tmp_path_factory.mktemp("classic"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("case", "written"),
    [("orig", 1), ("classic", 1), ("mixed", 0), ("reused", 0), ("unmapped", 0), ("short", 0)],
)
def test_a_hit_is_written_only_while_it_still_holds(exe: Path, case: str, written: int) -> None:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stderr
    assert int(r.stdout) == written


@pytest.mark.parametrize(("hole", "pages"), [("-1", "1 6 14"), ("6", "1 14"), ("7", "1 6 14"), ("0", "1 6 14")])
def test_a_page_freed_during_the_scan_is_left_out(exe: Path, hole: str, pages: str) -> None:
    r = srccut.run(exe, "scan", hole)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == pages


FIRST = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t id, dest; int inter; char name[96]; } ClassicCourse;
static const char *cfg_get(const char *k) { return getenv(k); }
#define rt_log(...) printf("not a course\n")
#include "first.inc"

int main(void) {
    static ClassicCourse c[2];
    const char *n[2] = {"Race_FirstCircuit_A_00", "Race_Cinema_A_00"};
    for (int i = 0; i < 2; i++) c[i].id = murmur3(n[i], strlen(n[i]));
    uint32_t id = gp_first_course(c, 2);
    printf("%d\n", !id ? -1 : id == c[1].id ? 1 : 0);
    return 0;
}
"""


@pytest.mark.parametrize(
    ("want", "says"),
    [(None, "-1"), ("", "-1"), ("Race_Cinema_A_00", "1"), ("Race_Nowhere", "not a course\n-1")],
)
def test_mkw_gp_course(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch, want: str | None, says: str
) -> None:
    heads = (
        "static uint32_t murmur3(",
        "static const ClassicCourse *classic_course(",
        "static uint32_t gp_first_course(",
    )
    cut = "\n".join(
        [
            srccut.between(SOURCE, "static uint32_t u32(", "static uint32_t u24("),
            *(srccut.function(SOURCE, h) for h in heads),
        ]
    )
    exe = srccut.build(tmp_path_factory.mktemp("first"), FIRST, {"first.inc": cut}, flags=("-std=gnu11",))
    if want is None:
        monkeypatch.delenv("MKW_GP_COURSE", raising=False)
    else:
        monkeypatch.setenv("MKW_GP_COURSE", want)
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr


FROM_RACE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static uint32_t u32(const uint8_t *p) { uint32_t v; memcpy(&v, p, 4); return v; }
#include "race.inc"

int main(int argc, char **argv) {   // a list of argv[1] races, started at argv[2]: the races read back, then what follows it
    int count = atoi(argv[1]);
    uint8_t b[128] = {0};
    b[16] = 0xC0, b[17] = (uint8_t)count;
    uint32_t values = 20 + ((uint32_t)(count + 3) & ~3u);
    for (int i = 0; i < count; i++) b[20 + i] = (uint8_t)(0xC0 + i), b[values + 4 * i] = (uint8_t)(11 * (i + 1));
    b[values + 4 * count] = 0x77;
    uint8_t e[8] = {0, 0, 0, 0xC0, 16}, t;
    gp_from_race(b, sizeof b, e, (uint32_t)atoi(argv[2]));
    for (uint32_t i = 0, at; (at = byml_elem(b, sizeof b, e, i, &t)); i++) printf("%u:%x ", u32(b + at), t);
    printf("| %x\n", b[values + 4 * count]);
    return argc != 3;
}
"""


@pytest.mark.parametrize(
    ("count", "race", "says"),
    [("4", "1", "11:c0 22:c1 33:c2 44:c3"), ("4", "2", "22:c1 33:c2 44:c3"), ("4", "4", "44:c3"),
     ("3", "3", "33:c2"), ("3", "4", "11:c0 22:c1 33:c2"), ("5", "2", "11:c0 22:c1 33:c2 44:c3 55:c4")],
)  # fmt: skip
def test_mkw_gp_race(tmp_path_factory: pytest.TempPathFactory, count: str, race: str, says: str) -> None:
    heads = ("static uint32_t u24(", "static uint32_t byml_elem(", "static void gp_from_race(")
    cut = "\n".join(srccut.function(SOURCE, h) for h in heads)
    exe = srccut.build(tmp_path_factory.mktemp("race"), FROM_RACE, {"race.inc": cut}, flags=("-std=gnu11",))
    assert srccut.run(exe, count, race).stdout.strip() == f"{says} | 77"
