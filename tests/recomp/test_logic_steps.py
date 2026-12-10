"""recomp/logic_steps.py, the logichz set's constant sites, over a model main (ARM64 words encoded here):

- a MOVZ+MOVK pair is patched at its later instruction, a lone MOVZ (60.0) where it is, both loading the W register
  from LogicData's field through the same register;
- an ldr s from a data word loads the field instead and gives its base register its data page back; a constant whose
  address an ADD makes (loaded elsewhere) is skipped;
- an fmov takes x16 as scratch, x17 when the function uses x16, and is skipped when it uses both;
- the field follows the constant (1/60 at 0, 60 at 4, 1/30 at 8, 30 at 12, 1/120 at 16, 59.99999 at 28, -1/60 at 32);
- a frame timer's add|sub w, w, #1 adds LogicData.frames60 (20) through a free scratch register instead;
- the per-step constants (lerp, decay, scale) load a patch page slot from 0x40, one per rule and value.

Usage: uv run pytest tests/recomp/test_logic_steps.py
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

pytest.importorskip("capstone")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
import logic_steps  # noqa: E402
from patches import adrp  # noqa: E402

BASE = 0x7000000000
PAGE = "@page"


class Model:
    """What site_line reads of a main: its words, its base, the ref table and register use."""

    def __init__(self, words: dict[int, int], refs: list[tuple[int, int, str]], uses: set[str]) -> None:
        self.words, self.base, self.used = words, BASE, uses
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE ref(site INT, func INT, target INT, kind TEXT)")
        self.db.executemany("INSERT INTO ref VALUES (?, 0, ?, ?)", [(BASE + s, BASE + t, k) for s, t, k in refs])

    def word(self, off: int) -> int:
        return self.words.get(off, 0xD503201F)

    def uses(self, off: int, reg: str) -> bool:
        return reg in self.used


def line(m: Model, site: int, kind: str, const: str) -> tuple[str | None, str]:
    return logic_steps.site_line(m, {"site": f"main+{site:#x}", "kind": kind, "const": const, "clase": "STEP"})


def test_movz_movk_patches_the_later_instruction() -> None:
    # movz w9, #0x3c88, lsl #16 at 0x100; movk w9, #0x8889 at 0x104
    m = Model({0x100: 0x52A79109, 0x104: 0x72911129}, [], set())
    got, _ = line(m, 0x100, "movz+movk", "1/60")
    assert got.startswith("site logichz main 104 72911129 @page:x9 b9400129 ")  # ldr w9, [x9]


def test_movk_site_is_already_the_last() -> None:
    m = Model({0x200: 0x72A79109}, [], set())  # movk w9, #0x3c88, lsl #16 (the low MOVZ came before)
    got, _ = line(m, 0x200, "movz+movk", "1/30")
    assert got.startswith("site logichz main 200 72a79109 @page:x9 b9400929 ")  # ldr w9, [x9, #8]


def test_lone_movz_of_60() -> None:
    m = Model({0x300: 0x52A84E0F}, [], set())  # movz w15, #0x4270, lsl #16
    got, _ = line(m, 0x300, "movz", "60")
    assert got.startswith("site logichz main 300 52a84e0f @page:x15 b94005ef ")  # ldr w15, [x15, #4]


def test_load_restores_its_base_register() -> None:
    data = 0x2D26E90
    m = Model({0x400: 0xBD4E9103}, [(0x400, data, "ldst")], set())  # ldr s3, [x8, #0xe90]
    got, _ = line(m, 0x400, "load", "1/60")
    back = adrp(BASE + 0x400, BASE + (data & ~0xFFF), 8)
    assert got.startswith(f"site logichz main 400 bd4e9103 @page:x8 bd400103 {back:08x} ")


def test_load_through_add_is_skipped() -> None:
    m = Model({0x500: 0x91000108}, [(0x500, 0x2D26E90, "add")], set())
    got, why = line(m, 0x500, "load", "1/60")
    assert got is None and "add" in why


@pytest.mark.parametrize(("used", "scratch"), [(set(), 16), ({"x16"}, 17)])
def test_fmov_takes_a_free_scratch_register(used: set[str], scratch: int) -> None:
    m = Model({0x600: 0x1E27D000}, [], used)  # fmov s0, #30.0
    got, _ = line(m, 0x600, "fmov", "30")
    assert got.startswith(f"site logichz main 600 1e27d000 @page:x{scratch} {0xBD400C00 | scratch << 5:08x} ")


def test_fmov_without_a_free_scratch_is_skipped() -> None:
    m = Model({0x600: 0x1E27D000}, [], {"x16", "x17"})
    got, why = line(m, 0x600, "fmov", "30")
    assert got is None and "x16 and x17" in why


def iline(m: Model, site: int, form: str) -> tuple[str | None, str]:
    return logic_steps.interval_line(m, {"site": f"main+{site:#x}", "form": form, "note": "test"})


def test_interval_counter_load_reads_the_60_hz_frames() -> None:
    m = Model({0x700: 0xB9400A61}, [], set())  # ldr w1, [x19, #8]
    got, _ = iline(m, 0x700, "load60")
    assert got.startswith("site logichz main 700 b9400a61 @page:x1 b9401421 ")  # ldr w1, [x1, #20]


def test_interval_to_float_reads_the_unrounded_frames() -> None:
    m = Model({0x800: 0x1E2202A0}, [], set())  # scvtf s0, w21
    got, _ = iline(m, 0x800, "scvtf")
    assert got.startswith("site logichz main 800 1e2202a0 @page:x16 bd401a00 ")  # ldr s0, [x16, #24]


def test_float_load_then_same_register_conversion() -> None:
    m = Model({0x900: 0xBD400AA0, 0x918: 0x5E21D800}, [], set())  # ldr s0, [x21, #8]; scvtf s0, s0
    load, _ = iline(m, 0x900, "loadf x10")
    conv, _ = iline(m, 0x918, "scvtf-same")
    assert load.startswith("site logichz main 900 bd400aa0 @page:x10 bd401940 ")  # ldr s0, [x10, #24]
    assert conv.startswith("site logichz main 918 5e21d800 1e204000 ")  # fmov s0, s0


def test_phive_grid_rate_mov_immediate() -> None:
    m = Model({0x500: 0x12B7B208}, [], set())  # mov w8, #0x426fffff (orr): phive's grid rate 59.999996
    got, _ = line(m, 0x500, "movz", "59.99999")
    assert got.startswith("site logichz main 500 12b7b208 @page:x8 b9401d08 ")  # ldr w8, [x8, #28]


def test_minus_one_sixtieth() -> None:
    m = Model({0x600: 0x72A79109}, [], set())  # movk w9, #0x3c88... as -1/60's high half is 0xbc88
    got, _ = line(m, 0x600, "movz+movk", "-1/60")
    assert got.startswith("site logichz main 600 72a79109 @page:x9 b9402129 ")  # ldr w9, [x9, #32]


def test_frame_timer_adds_the_60_hz_frames() -> None:
    m = Model({0x700: 0x11000508, 0x704: 0x51000529}, [], set())  # add w8, w8, #1; sub w9, w9, #1
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x16 b9401610 0b100108 ")  # add w8, w8, w16
    got, _ = logic_steps.tick_line(m, {"site": "main+0x704", "note": "timer"})
    assert got.startswith("site logichz main 704 51000529 @page:x16 b9401610 4b100129 ")  # sub w9, w9, w16
    m.used = {"x16"}
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert " @page:x17 b9401631 0b110108 " in got


def test_a_counter_by_two_is_not_a_tick() -> None:
    m = Model({0x700: 0x11000908}, [], set())  # add w8, w8, #2
    got, why = logic_steps.tick_line(m, {"site": "main+0x700", "note": "x"})
    assert got is None and "#1" in why


def test_per_step_constants_share_a_slot_per_rule_and_value() -> None:
    m = Model({0x800: 0x1E2C1000, 0x804: 0x1E2C1001, 0x808: 0x1E2C1002}, [], set())  # fmov s0|s1|s2, #0.5
    rows = [{"site": f"main+{a:#x}", "form": f, "kind": "fmov", "value": "0.5", "note": "n"}
            for a, f in ((0x800, "lerp"), (0x804, "lerp"), (0x808, "decay"))]
    slots, made = logic_steps.frames_lines(m, rows)
    assert slots == ["slot 40 lerp 3f000000", "slot 44 decay 3f000000"]
    assert [line.split()[5:7] for line, _ in made] == [["@page:x16", "bd404200"], ["@page:x16", "bd404201"],
                                                       ["@page:x16", "bd404602"]]  # ldr sN, [x16, #0x40|#0x44]
