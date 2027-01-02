"""MKW_UNLOCK_ALL's save edit (runtime/core/hacks/unlock.c unlock_save), built whole over model saves with three
drivers, two vehicles and a sticker to own:

- a save with its key table (1.8.0 and later) is edited where the table says, not at 1.0.0's offsets (6faa1d69:
  1.8.0's arrays moved and the edit refused or missed them).
- the Special Cup is open in Grand Prix too: its OpenInGP bit set beside the progress (76ac3c7d: without it the cup
  select plays the cup's opening animation, which faults on NVIDIA cards).
- a 1.0.0 save found by size finds OpenInGP at its 1.0.0 offset (b4791564).
- owned items stay once, new ones get the game's new state and, for drivers, their bit; the Mirror Ints of Grand Prix
  and Knockout Tour are set, and 1.9.0's Int for its new rallies (#505).
- the drivers' emblems (Mark_* of the sticker table) are never owned, and leave a save that has them (#1537).
- a save of another layout is left as it is.

Usage: uv run pytest tests/runtime/core/hacks/test_unlock.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/unlock.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

__attribute__((format(printf, 1, 2))) static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fprintf(stderr, "\n");
}
const uint32_t unlock_driver_ids[] = {11, 12, 13}, unlock_vehicle_ids[] = {21, 22}, unlock_sticker_ids[] = {31};
const int unlock_driver_ids_n = 3, unlock_vehicle_ids_n = 2, unlock_sticker_ids_n = 1;
const uint32_t unlock_mark_ids[] = {41, 42};
const int unlock_mark_ids_n = 2;

#include "unlock.inc"

// The arrays at 1.0.0's offsets (shift 0) or moved by shift; their slot count in the word before each.
enum { DL, DS, DM, VL, VS, SL, SS, CP, OG, N_ARR };
static const uint32_t hash[N_ARR] = {0x44850554, 0xED0C72BF, 0xCE4D2DD9, 0x1E849D5C, 0xF39B8041,
                                     0xB8A3BA35, 0xE85996AD, 0x55A6E00E, 0x9A164573};
static const uint32_t off100[N_ARR] = {0x29800, 0x683C, 0x6A8, 0x63F28, 0x5704, 0x2A7A4, 0x8E0, 0xF5B0, 0x72C};
static const uint32_t slots[N_ARR] = {1000, 1000, 1000, 1000, 1000, 5000, 5000, 50, 50};

static uint32_t r32(const uint8_t *b, uint32_t o) { uint32_t v; memcpy(&v, b + o, 4); return v; }
static void w32(uint8_t *b, uint32_t o, uint32_t v) { memcpy(b + o, &v, 4); }

int main(int argc, char **argv) {
    const char *mode = argv[1];
    int table = !strcmp(mode, "table");
    uint32_t n = table ? 0x80000 : 850928, shift = table ? 0x10000 : 0;
    uint8_t *b = calloc(n, 1);
    uint32_t at[N_ARR];
    for (int i = 0; i < N_ARR; i++) at[i] = off100[i] + shift, w32(b, at[i] - 4, slots[i]);
    if (table) {   // magic, the table's end, then (hash, offset of the slot count) and the Mirror Ints (hash, value)
        w32(b, 0, 0x01020304);
        uint32_t e = 0x20;
        for (int i = 0; i < N_ARR; i++, e += 8) w32(b, e, hash[i]), w32(b, e + 4, at[i] - 4);
        w32(b, e, 0x2F65471C), w32(b, e + 4, 0), e += 8;
        w32(b, e, 0x6264592B), w32(b, e + 4, 0), e += 8;
        w32(b, e, 0x9C48801A), w32(b, e + 4, 0), e += 8;   // 1.9.0 only
        w32(b, 8, e);
    }
    if (!strcmp(mode, "other")) w32(b, at[CP] - 4, 10);   // 10 cups: not a layout it knows
    w32(b, at[DL], 12), w32(b, at[DS], 3), w32(b, at[DM], 1);   // driver 12 already owned, in slot 0
    if (argc > 2) {   // a save an older unlock left: emblem, sticker 32, emblem, sticker 33, each with its state
        static const uint32_t ids[] = {41, 32, 42, 33}, st[] = {1, 4, 1, 3};
        for (uint32_t i = 0; i < 4; i++) w32(b, at[SL] + 4 * i, ids[i]), w32(b, at[SS] + 4 * i, st[i]);
    }
    int total = unlock_save(b, n);
    printf("list %u %u %u %u %u liststates %u %u %u %u\n", r32(b, at[SL]), r32(b, at[SL] + 4), r32(b, at[SL] + 8),
           r32(b, at[SL] + 12), r32(b, at[SL] + 16), r32(b, at[SS]), r32(b, at[SS] + 4), r32(b, at[SS] + 8), r32(b, at[SS] + 12));
    uint32_t mirror = table ? r32(b, 0x20 + 8 * N_ARR + 4) : 0, knockout = table ? r32(b, 0x20 + 8 * N_ARR + 12) : 0;
    uint32_t rallies = table ? r32(b, 0x20 + 8 * N_ARR + 20) : 0;
    printf("%d drivers %u %u %u %u states %u %u %u mask %u vehicles %u %u %u sticker %u %u cup %u gp %x mirror %u %u rallies %u\n",
           total, r32(b, at[DL]), r32(b, at[DL] + 4), r32(b, at[DL] + 8), r32(b, at[DL] + 12), r32(b, at[DS]),
           r32(b, at[DS] + 4), r32(b, at[DS] + 8), r32(b, at[DM]), r32(b, at[VL]), r32(b, at[VL] + 4),
           r32(b, at[VS] + 4), r32(b, at[SL]), r32(b, at[SS]), r32(b, at[CP] + 4 * 15), r32(b, at[OG]), mirror,
           knockout, rallies);
    free(b);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "unlock.h"', 1)[1]
    return srccut.build(
        tmp_path_factory.mktemp("unlock"), HARNESS, {"unlock.inc": body}, flags=("-std=gnu11", "-Wall", "-Werror")
    )


def edit(exe: Path, *args: str) -> dict[str, list[int]]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    stickers, rest = r.stdout.splitlines()
    total, *words = rest.split()
    fields: dict[str, list[int]] = {"total": [int(total)]}
    key = ""
    for w in stickers.split() + words:
        if w.isalpha():
            key = w
            fields[key] = []
        else:
            fields[key].append(int(w, 16) if key == "gp" else int(w))
    return fields


def test_a_save_with_its_key_table_is_edited_where_the_table_says(exe: Path) -> None:
    f = edit(exe, "table")
    assert f["drivers"] == [12, 11, 13, 0]  # 12 kept once, the others appended
    assert f["states"] == [3, 3, 3] and f["mask"] == [0b111]
    assert f["vehicles"] == [21, 22, 3] and f["sticker"] == [31, 1]
    assert f["cup"] == [2]
    assert f["mirror"] == [1, 1] and f["rallies"] == [1]
    assert f["total"] == [2 + 2 + 1 + 1 + 1 + 3]  # items, the cup, its OpenInGP bit, both Mirrors and the rallies


def test_the_special_cup_is_open_in_grand_prix(exe: Path) -> None:
    assert edit(exe, "table")["gp"] == [1 << 15]  # 76ac3c7d


def test_a_1_0_0_save_found_by_size_opens_it_too(exe: Path) -> None:
    f = edit(exe, "v100")
    assert f["drivers"] == [12, 11, 13, 0] and f["cup"] == [2]
    assert f["gp"] == [1 << 15]  # b4791564: OpenInGP at 0x72C in 1.0.0


def test_the_drivers_emblems_leave_the_stickers(exe: Path) -> None:
    f = edit(exe, "table", "marks")
    assert f["list"] == [32, 33, 31, 0, 0]  # the owned stickers keep their order, the missing one behind them
    assert f["liststates"] == [4, 3, 1, 0]  # and their states
    assert f["total"] == [2 + 2 + 2 + 1 + 1 + 1 + 3]  # both emblems out, besides what the plain save gets


def test_the_lists_share_no_id() -> None:
    text = (ROOT / "runtime/core/hacks/unlock_ids.c").read_text(encoding="utf-8")
    marks, stickers = (
        re.findall(r"0x[0-9a-f]{8}", text.split(f"unlock_{k}_ids[]")[1].split("};")[0]) for k in ("mark", "sticker")
    )
    assert len(marks) == 50 and len(stickers) == 1056  # the stickers of a 100 % save
    assert not set(marks) & set(stickers)


def test_another_layout_is_left_as_it_is(exe: Path) -> None:
    f = edit(exe, "other")
    assert f["total"] == [0] and f["drivers"] == [12, 0, 0, 0] and f["gp"] == [0]
