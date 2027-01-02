"""recomp/logic_steps.py, the logichz set's constant sites, over a model main (ARM64 words encoded here):

- a MOVZ+MOVK pair is patched at its later instruction, a lone MOVZ (60.0) where it is, both loading the W register
  from LogicData's field through the same register;
- an ldr s from a data word loads the field instead and gives its base register its data page back; a constant whose
  address an ADD makes (loaded elsewhere) is skipped;
- an fmov takes x16 as scratch, x17 when the function uses x16, else a register dead after it (written before read
  in the straight line that follows, or reaching a bl unread), and is skipped when there is none;
- the field follows the constant (1/60 at 0, 60 at 4, 1/30 at 8, 30 at 12, 1/120 at 16, 59.99999 at 28, -1/60 at 32);
- a frame timer's add|sub w, w, #1 adds LogicData.frames60 (20) through a free scratch register instead: x16, x17,
  a countdown that sets the flags (subs) gets them from cmp + ccmp, so that an image without a 60 Hz frame takes
  the path of a step that did not count (still running, or negative before a b.lt over the store);
  a register dead after it, or its own destination when that is not its source (a branch ends the search), else
  x16 saved on the stack around the add; a csinc (cond ? wN : wM + 1) adds the frames to wM and selects;
- the per-step constants (lerp, decay, scale) load a patch page slot from 0x40, one per rule and value; an amount the
  game keeps in memory is loaded as it is and multiplied by the slot of 1.0 (times: menu animations, a wheel's cap);
- a counter whose 0 runs an entry leaves 0 on the first step (tick0); its `== n`, the list it picks and the flag it
  inverts act once per count, not on each step that sees it (hold, gate, toggle);
- the lines of 1.9.0 for the ring of ground normals and for four entries on 0 are run word by word: a push always finds
  room, an entry runs on one image;
- the kart's springs (a drift's angle, its body's lean) follow the curve of 60 Hz at every rate;
- of 1.9.0's rows, an `== 1` read after its counter's add goes with a plain tick, and what a hand line completes is
  there with it;
- a 1/60 multiplied by the image's steps stays as it is: the water flows and the grass drifts as far at any rate;
- the 1.9.0 acoustic probe and room reverb ramps scale both signs and the threshold for snapping to the target;
- a site whose replacement breaks the generator's flag rule (one flag word, the original's kind) is left out.

Usage: uv run pytest tests/recomp/test_logic_steps.py
"""

from __future__ import annotations

import functools
import re
import sqlite3
import struct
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


def test_fmov_without_a_free_scratch_saves_x16_on_the_stack() -> None:
    m = Model({0x600: 0x1E27D000, 0x604: 0xD65F03C0}, [], {"x16", "x17"})  # then ret: nothing known dead
    got, _ = line(m, 0x600, "fmov", "30")
    assert got and " 1e27d000 f81f0ff0 @page:x16 bd400e00 f84107f0 " in got


def test_fmov_takes_a_register_written_before_it_is_read() -> None:
    # fmov s0, #30.0; str w9, [x19] (x9 read: live); mov w10, #5 (x10 written first: dead)
    m = Model({0x600: 0x1E27D000, 0x604: 0xB9000269, 0x608: 0x528000AA}, [], {"x16", "x17"})
    got, _ = line(m, 0x600, "fmov", "30")
    assert got.startswith("site logichz main 600 1e27d000 @page:x10 bd400d40 ")


def iline(m: Model, site: int, form: str) -> tuple[str | None, str]:
    return logic_steps.interval_line(m, {"site": f"main+{site:#x}", "form": form, "note": "test"})


def test_interval_counter_load_reads_the_60_hz_frames() -> None:
    m = Model({0x700: 0xB9400A61}, [], set())  # ldr w1, [x19, #8]
    got, _ = iline(m, 0x700, "load60")
    assert got.startswith("site logichz main 700 b9400a61 @page:x1 b9402821 ")  # ldr w1, [x1, #40]


def test_a_loop_of_interval_steps_runs_the_images_steps() -> None:
    # ldr w8, [x20, #8] of the UI's calc -> ldr w8, [x8, #44] (LogicData.steps): with its 60 Hz frames, 0 on every other
    # image at 120 fps, the title menu missed the press of A
    m = Model({0x500: 0xB9400A88}, [], set())
    got, _ = logic_steps.interval_line(m, {"site": "main+0x500", "form": "steps", "note": "n"})
    assert got and " b9400a88 @page:x8 b9402d08 " in got


def test_time_trials_clocks_follow_the_60_hz_frames() -> None:
    # the timer the screen shows (main+0x23f183c, frames) and the race's own (+0x58, a float) ran at twice the game's
    # time at 120 fps: one was read as UNSURE (batch d20), the other is a float sum the search does not look for
    rows = dict(r.split("\t")[:2] for r in (ROOT / "recomp/logic-frames-190.tsv").read_text().splitlines())
    assert rows["main+0x23f183c"] == "tick"
    assert rows["main+0x23e1d18"] == rows["main+0x3b8494"] == "clock"


def test_the_uis_calc_is_a_loop_of_steps() -> None:
    rows = dict(r.split("\t")[:2] for r in (ROOT / "recomp/logic-interval-190.tsv").read_text().splitlines())
    assert rows["main+0x224598"] == rows["main+0x2245c8"] == "steps"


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


def test_frame_timer_in_a_function_using_x16_and_x17() -> None:
    # add w8, w8, #1; str w8, [x19, #16]; bl: x16 reaches the call unread (a call or its veneer clobbers it)
    m = Model({0x700: 0x11000508, 0x704: 0xB9001268, 0x708: 0x94000000}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x16 b9401610 0b100108 ")  # add w8, w8, w16
    # the same with mov w9, #5 first: x9 is written before anything reads it
    m = Model({0x700: 0x11000508, 0x704: 0x528000A9}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 @page:x9 b9401529 0b090108 ")  # add w8, w8, w9
    # add w10, w8, #1 and nothing dead after it: its own destination, ldr w10, frames60; add w10, w8, w10
    m = Model({0x700: 0x1100050A}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 1100050a @page:x10 b940154a 0b0a010a ")
    # add w8, w8, #1; b.eq: the paths after the branch are not known and wD == wN, so x16 is saved on the stack
    m = Model({0x700: 0x11000508, 0x704: 0x54000000}, [], {"x16", "x17"})
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 11000508 f81f0ff0 @page:x16 b9401610 0b100108 f84107f0 ")


def test_a_countdown_that_sets_the_flags_takes_the_idle_path_on_an_image_without_a_frame() -> None:
    # subs w8, w8, #1; mov w17, #5 (x17 dead): clz w17, w8; orr w16, w17, w16, lsl #5; lsr w16, w16, #5;
    # subs w8, w8, w16 subtracts frames60 | (w8 == 0), one flag word of the same kind as the original
    m = Model({0x700: 0x71000508, 0x704: 0x528000B1}, [], set())
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert got.startswith("site logichz main 700 71000508 @page:x16 b9401610 5ac01111 2a101630 53057e10 6b100108 ")
    # subs w9, w8, #1: its own destination holds clz(w8)
    m = Model({0x700: 0x71000509}, [], set())
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    assert " 5ac01109 2a101530 53057e10 6b100109 " in got


@pytest.mark.parametrize(("frames", "count", "result"), [(1, 5, 4), (1, 0, -1), (0, 5, 5), (0, 0, -1), (0, -3, -3)])
def test_the_countdown_subtracts_one_only_on_a_frame_or_at_zero(frames: int, count: int, result: int) -> None:
    clz = 32 if count == 0 else 32 - (count & 0xFFFFFFFF).bit_length()
    assert count - (((frames << 5) | clz) >> 5) == result


def test_a_conditional_increment_adds_the_frames_then_selects() -> None:
    m = Model({0x700: 0x1A88C528}, [], set())  # csinc w8, w9, w8, gt
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "note": "timer"})
    # add w16, w8, w16; csel w8, w9, w16, gt
    assert got.startswith("site logichz main 700 1a88c528 @page:x16 b9401610 0b100110 1a90c128 ")


def tick(m: Model, form: str) -> str:
    forms = {"tick": logic_steps.tick_line, "tick0": logic_steps.tick_line, "clock": logic_steps.clock_line}
    got, why = forms.get(form, logic_steps.hold_line)(m, {"site": "main+0x700", "form": form, "note": "n"})
    return got or why


def test_a_counter_whose_0_runs_the_entry_leaves_0_on_the_first_step() -> None:
    # add w8, w8, #1; mov w17, #5 (x17 dead) -> the frames60 | (w8 == 0) of a countdown, then add w8, w8, w16
    m = Model({0x700: 0x11000508, 0x704: 0x528000B1}, [], set())
    assert " @page:x16 b9401610 5ac01111 2a101630 53057e10 0b100108 " in tick(m, "tick0")
    assert " @page:x16 b9401610 0b100108 " in tick(m, "tick")


def test_an_equality_holds_once_per_count() -> None:
    # cmp w8, #1; b.eq -> ldr w16, [x16, #36] (LogicData.hold); orr w16, w8, w16; cmp w16, #1
    m = Model({0x700: 0x7100051F, 0x704: 0x54002CE0}, [], set())
    assert " @page:x16 b9402610 2a100110 7100061f " in tick(m, "hold")
    # cmp w9, w10; b.ne, x16 and x17 in use: x16 on the stack
    m = Model({0x700: 0x6B0A013F, 0x704: 0x54000841}, [], {"x16", "x17"})
    assert " f81f0ff0 @page:x16 b9402610 2a100130 6b0a021f f84107f0 " in tick(m, "hold")
    m.words[0x704] = 0x5400006B  # b.lt: an order is not held
    assert "not a b.eq" in tick(m, "hold")


def test_clock_survives_unrelated_register_restores() -> None:
    # The engine clock is advanced in the epilogue, with a double and two integer
    # registers restored between the 1.0 and the add. A load into s0 or s1 is unsafe.
    m = Model({0x700: 0x1E2E1001, 0x704: 0xFD4003EA, 0x708: 0xA94153F3, 0x70C: 0x1E212800}, [], set())
    assert " 1e2e1001 1e254000 @page:x16 bd403201 " in tick(m, "clock")
    for d in (0, 1):
        m.words[0x704] = 0xFD4003E0 | d
        assert "overwrites" in tick(m, "clock")


@pytest.mark.parametrize("offset", ("2ce850", "2ced10", "2cf134"))
def test_190_vehicle_sound_clocks_advance_in_60_hz_frames(offset: str) -> None:
    # Clock at +0x18 (dash and water), voice age +0x74, blend duration +0x7c.
    rows = {r[0]: r[1] for r in rows_190("logic-frames-190.tsv")}
    assert rows.get(f"main+0x{offset}") == "clock"
    assert hand_words(offset) == [0x1E254000, 0xBD403201]  # floor(s0), load LogicData.clock60 into s1


def test_a_float_clock_adds_the_steps_frames_to_its_whole_part() -> None:
    # fmov s1, #1.0; fadd s0, s0, s1 -> frintm s0, s0; ldr s1, [x16, #48] (LogicData.clock60)
    m = Model({0x700: 0x1E2E1001, 0x704: 0x1E212800}, [], set())
    assert " 1e2e1001 1e254000 @page:x16 bd403201 " in tick(m, "clock")
    # the replay recorder's (main+0x2b2ecc): an ldr x8 and a movz w9 between the two
    m.words |= {0x704: 0xF940B668, 0x708: 0x52800789, 0x70C: 0x1E212800}
    assert " 1e2e1001 1e254000 @page:x16 bd403201 " in tick(m, "clock")
    m.words[0x704] = 0x1E203820  # fsub: not a clock
    assert "no fadd of the 1.0" in tick(m, "clock")
    m.words[0x700] = 0x1E2F1001  # fmov s1, #1.5
    assert "not an fmov s, #1.0" in tick(m, "clock")


def test_a_list_is_visited_and_a_flag_inverted_once_per_count() -> None:
    m = Model({0x700: 0xB9800948}, [], set())  # ldrsw x8, [x10, #8]; lsr w16, w16, #25; lsr x8, x8, x16
    assert " b9800948 @page:x16 b9402610 53197e10 9ad02508 " in tick(m, "gate")
    m = Model({0x700: 0x0A280122}, [], set())  # bic w2, w9, w8 -> eor w16, w8, w16, lsr #30; bic w2, w9, w16
    assert " @page:x16 b9402610 4a507910 0a300122 " in tick(m, "toggle")
    assert "not the instruction of a gate" in tick(m, "gate")


@pytest.mark.parametrize("hold", [0, 1 << 30])
def test_what_the_held_forms_compute(hold: int) -> None:
    for n in (0, 1, 7, 2999):
        assert ((n | hold) == n) == (hold == 0)  # hold: b.eq, and b.ls below: above any unsigned mark
        assert ((n | hold) <= 0x16C16C1) == (hold == 0)
        assert n >> (hold >> 25) == (0 if hold else n)  # gate
    for flag in (0, 1):
        assert 1 & ~(flag ^ hold >> 30) == (flag if hold else 1 - flag)  # toggle


@pytest.mark.parametrize("hz", [120, 144, 240])
def test_an_equality_on_1_after_the_add_needs_a_plain_tick(hz: int) -> None:
    def fires(form: str, after: bool, phase: int) -> int:
        """How often a held `== 1` acts, read before or after the add, from a 0 set phase images into a second."""
        n, times, owed = 0, 0, phase * 60 % hz
        for _ in range(3 * hz // 60 + 3):
            owed += 60
            frame, owed = owed // hz, owed % hz
            seen = n
            n += (frame | (n == 0)) if form == "tick0" else frame
            times += frame == 1 and (n if after else seen) == 1
        return times

    phases = range(hz // 12)
    assert {fires("tick", True, p) for p in phases} == {1}
    assert {fires("tick", False, p) for p in phases} == {fires("tick0", False, p) for p in phases} == {1}
    assert 0 in {fires("tick0", True, p) for p in phases}  # the first add leaves 1 on an image that is held


def rows_190(name: str) -> list[list[str]]:
    text = (ROOT / "recomp" / name).read_text(encoding="utf-8")
    return [line.split("\t") for line in text.splitlines()[1:]]


@pytest.mark.parametrize("offset", ("2d090c", "2d0c68", "2d16b0"))
def test_190_engine_curve_uses_audio_time(offset: str) -> None:
    # The cue, seek and playback tracker all index one curve at 60 entries per second.
    # Seeking entry 120 at 120 Hz used to select 1 second and the tracker read back entry 60.
    steps = {r[0]: r[1:4] for r in rows_190("logic-steps-190.tsv")}
    assert steps[f"main+0x{offset}"] == ["60", "movz", "KEEP"]
    text = (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8")
    assert f"site logichz main {offset} " not in text


def test_190_holds_on_1_say_they_read_a_tick0_before_its_add() -> None:
    frames = {r[0]: r for r in rows_190("logic-frames-190.tsv")}
    for site, form, _, value, note in frames.values():
        if form == "hold" and value == "1":
            counters = [frames.get(f"main+{a}") for a in re.findall(r"0x[0-9a-f]+", note)]
            if any(c and c[1] == "tick0" for c in counters):
                assert "read before the add" in note, site


FLOW_FACTORS = [("55294c", "5529b8"), ("da1dc", "da1e4")]


@pytest.mark.parametrize(("interval", "sixtieth"), FLOW_FACTORS)
def test_a_sixtieth_times_the_images_steps_stays_as_it_is(interval: str, sixtieth: str) -> None:
    """Only the two factors of the same product matter. A nearby step can belong to another calculation."""
    intervals = {r[0]: r[1] for r in rows_190("logic-interval-190.tsv")}
    steps = {r[0]: r[1:4] for r in rows_190("logic-steps-190.tsv")}
    assert intervals[f"main+0x{interval}"] == "scvtf"
    assert steps[f"main+0x{sixtieth}"] == ["1/60", "load", "KEEP"]


@pytest.mark.parametrize("rate", [40, 60, 90, 120, 144, 240, 480])
@pytest.mark.parametrize(("interval", "sixtieth"), FLOW_FACTORS)
def test_water_flows_and_grass_drifts_as_far_in_a_second_at_any_rate(interval: str, sixtieth: str, rate: int) -> None:
    """The flow of the water (main+0x5528f0) and the drift of the grass (main+0xda130) go by speed * steps * 1/60 an
    image. With both factors taken from the image they ran at 60 / N of their speed, half of it at 120 Hz."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    assert f"site logichz main {sixtieth} " not in text
    found = re.search(rf"^site logichz main {interval} (\w+) @page:x(\d+) (\w+) +#", text, re.M)
    assert found, interval
    original, base, load = int(found[1], 16), int(found[2]), int(found[3], 16)
    assert load == logic_steps.ldr_imm(True, original & 31, base, logic_steps.FRAMES60F)
    field = (load >> 10 & 0xFFF) * 4
    # Below 60 the console alternates one and two whole steps at 40 images a second.
    frames = [1, 2] * 20 if rate == 40 else [60 / rate] * rate
    page = {0: [1 / max(rate, 60)] * rate, 24: frames}  # LogicData.step and LogicData.frames60f
    assert sum(n * (1 / 60) for n in page[field]) == pytest.approx(1.0)


def test_190_lines_that_complete_each_other_are_all_there() -> None:
    lines = (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8").splitlines()
    sites = {f[3] for f in map(str.split, lines) if f[:3] == ["site", "logichz", "main"]}
    # the smoothing's k in s9 and the call that takes the real 0.1; the speed and age of an entry; two ramps' top and add
    ramps = (("659198", "65919c", "6591a8"), ("6591b8", "6591bc", "6591c4"))
    for group in (("21b5a10", "21b5a1c"), ("5533e8", "553424"), *ramps):
        assert len(sites & set(group)) in (0, len(group)), group


def test_a_replacement_keeps_to_one_flag_word_of_the_original_kind() -> None:
    m = Model({}, [], set())
    # subs w8, w8, #1 -> clz; orr; lsr; subs w8, w8, w16: one flag word, the same kind
    ok = "site logichz main 700 71000508 @page:x16 b9401610 5ac01111 2a101630 53057e10 6b100108"
    assert logic_steps.flags_fit(m, ok) == ""
    # -> cmp w16, #0; ccmp w8, w16, #0, ne; sub: two flag words (what recomp/gen.py rejects)
    two = "site logichz main 700 71000508 @page:x16 b9401610 7100021f 7a501100 4b100108"
    assert "several flag words" in logic_steps.flags_fit(m, two)
    # add w8, w8, #1 -> adds w8, w8, w16: the original writes no flags
    assert "writes flags" in logic_steps.flags_fit(m, "site logichz main 700 11000508 @page:x16 b9401610 2b100108")


@pytest.mark.parametrize("hz", [60, 90, 120, 144, 165, 240])
def test_190_airborne_engine_pitch_changes_once_at_tick_27(hz: int) -> None:
    # Both sides of the crossing must use the same tick. The first airborne step
    # branches to 0x2d0090 and compares the blend to s2, which must still be 1.0.
    tick = [0xBD401602, 0x7E21D842]  # ldr s2, [x16, #20] (frames60), then ucvtf s2, s2
    assert hand_words("2cf878") == [*tick, 0x1E222800, 0x1E2E1002]  # add, restore 1.0
    assert hand_words("2cf890") == [*tick, 0x1E214042]  # negate the same increment
    for phase in range(hz):
        count, owed, crossings = 0, phase, []
        for image in range(1, hz + 1):
            step, owed = divmod(owed + 60, hz)
            count += step
            if image > 1 and count - step < 27 <= count:
                crossings.append(image)
        assert crossings == [(27 * hz - phase + 59) // 60]


def test_a_skip_row_makes_no_line() -> None:
    m = Model({0x700: 0x11000508}, [], set())
    lines, made = logic_steps.frames_lines(
        m, [{"site": "main+0x700", "form": "skip", "kind": "-", "value": "-", "note": "a register with two roles"}]
    )
    assert lines == [] and made == []


@pytest.mark.parametrize("hz", [60, 90, 120, 144, 165, 240])
def test_ui_sound_windows_count_time_without_merging_adjacent_updates(hz: int) -> None:
    # The raw stamp at +0x84 still increments, and w21 and w23 still identify one update.
    # The 60 Hz clock lives at patch page +0x3c, between the grid marker and the float slots.
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    assert "site logichz main 589ff4 b9008668 b9008668 @page:x16 " in text
    assert hand_words("589ff4")[1:] == [0xB9401611, 0xB9403E09, 0x0B110129, 0xB9003E09]
    assert "site logichz main cf081c b9408515 b9408515 @page:x24 b9403f18" in text
    assert hand_words("cf0ca4") == [0xB9004518]  # remember the priority sound's w24
    for site in ("cf0c90", "cf0cd8", "cf0cf0", "cf0e04"):
        assert f"site logichz main {site} " not in text
    sample = hand_words("cf081c")[1:]
    update = hand_words("589ff4")[1:-1]
    for site, limit in (("cf0b0c", 30), ("cf0b54", 30), ("cf0b98", 1), ("cf0c08", 30), ("cf0c48", 60), ("cf0ce0", 6)):
        words = hand_words(site)
        for phase in (0, hz // 2, hz - 1):
            stamp = tick = 0xFFFFFFFE
            owed = phase
            for step in range(1, hz * 2):
                amount, owed = divmod(owed + 60, hz)
                tick = run(update, {}, {(16, 0x14): amount, (16, 0x3C): tick})[9]
                now = run(sample, {}, {(24, 0x3C): tick})[24]
                elapsed = run(words, {8: stamp, 21: stamp + step, 24: now}, {})[8]
                assert (elapsed <= limit) == ((step * 60 + phase) // hz <= limit)


def test_a_counter_by_two_is_a_tick_only_when_its_row_says_so() -> None:
    m = Model({0x700: 0x71000908, 0x704: 0x528000B1}, [], set())  # subs w8, w8, #2; mov w17, #5
    got, why = logic_steps.tick_line(m, {"site": "main+0x700", "note": "x"})
    assert got is None and "#1" in why
    got, _ = logic_steps.tick_line(m, {"site": "main+0x700", "value": "2", "note": "x"})
    assert " 5ac01111 2a101630 53057e10 6b100508 " in got  # subs w8, w8, w16, lsl #1
    m.words[0x700] = 0x71000508  # and one by 1 is not by 2
    assert logic_steps.tick_line(m, {"site": "main+0x700", "value": "2", "note": "x"})[0] is None


def test_per_step_constants_share_a_slot_per_rule_and_value() -> None:
    m = Model({0x800: 0x1E2C1000, 0x804: 0x1E2C1001, 0x808: 0x1E2C1002}, [], set())  # fmov s0|s1|s2, #0.5
    rows = [
        {"site": f"main+{a:#x}", "form": f, "kind": "fmov", "value": "0.5", "note": "n"}
        for a, f in ((0x800, "lerp"), (0x804, "lerp"), (0x808, "decay"))
    ]
    slots, made = logic_steps.frames_lines(m, rows)
    assert slots == ["slot 40 lerp 3f000000", "slot 44 decay 3f000000"]
    assert [line.split()[5:7] for line, _ in made] == [
        ["@page:x16", "bd404200"],
        ["@page:x16", "bd404201"],
        ["@page:x16", "bd404602"],
    ]  # ldr sN, [x16, #0x40|#0x44]


def test_an_amount_the_game_keeps_in_memory_is_loaded_then_scaled() -> None:
    m = Model({0x900: 0xBD40C2A2, 0x904: 0x1E2C1000}, [], set())  # ldr s2, [x21, #0xc0]; fmov s0, #0.5
    row = {"site": "main+0x900", "form": "times", "kind": "s3", "value": "1", "note": "n"}
    slots, made = logic_steps.frames_lines(m, [row])
    assert slots == ["slot 40 scale 3f800000"]
    # the original load; ldr s3, [x16, #0x40]; fmul s2, s2, s3
    assert made[0][0].split()[4:9] == ["bd40c2a2", "bd40c2a2", "@page:x16", "bd404203", "1e230842"]
    assert logic_steps.frames_lines(m, [{**row, "kind": "s2"}])[1][0][0] is None  # the factor over the amount
    assert logic_steps.frames_lines(m, [{**row, "site": "main+0x904"}])[1][0][0] is None  # not a load


def test_an_amount_used_on_after_its_sum_is_scaled_in_the_sum() -> None:
    m = Model({0x900: 0x1E212840, 0x904: 0x1E223820, 0x908: 0x1E3F2BC0, 0x90C: 0xBD40C2A2}, [], set())
    row = {"site": "main+0x900", "form": "plus", "kind": "s1", "value": "1", "note": "n"}  # fadd s0, s2, s1
    slots, made = logic_steps.frames_lines(m, [row])
    assert slots == ["slot 40 scale 3f800000"]
    # str x16, [sp, #-16]!; str s31, [sp, #8]; ldr s31, [x16, #0x40]; fmadd s0, s1, s31, s2; and both back
    assert made[0][0].split()[4:12] == ["1e212840", "f81f0ff0", "bd000bff", "@page:x16", "bd40421f", "1f1f0820",
                                        "bd400bff", "f84107f0"]  # fmt: skip

    def made_of(site: int, kind: str) -> str | None:
        return logic_steps.frames_lines(m, [{**row, "site": f"main+{site:#x}", "kind": kind}])[1][0][0]

    assert made_of(0x904, "s2").split()[9] == "1f1f8440"  # fsub s0, s1, s2: fmsub s0, s2, s31, s1
    assert made_of(0x904, "s1") is None  # the sum is what the amount is taken from, not the amount
    assert made_of(0x908, "s31").split()[9] == "1f1d7be0"  # fadd s0, s30, s31: the slot in s29
    assert made_of(0x900, "s3") is None and made_of(0x90C, "s2") is None  # not one of its terms; not a sum


def test_a_damping_from_memory_goes_by_the_step() -> None:
    m = Model({0xA00: 0x1E210800, 0xA04: 0x1E2408C5, 0xA08: 0x1E242820}, [], set())  # fmul s0, s0, s1; fmul s5, s6, s4
    row = {"site": "main+0xa00", "form": "damp", "kind": "s0", "value": "1", "note": "n"}
    slots, made = logic_steps.frames_lines(m, [row])
    assert slots == ["slot 40 scale 3f800000"]
    # ldr s31, [x16, #0x40]; fnmsub s31, s0, s31, s31: (f - 1) * scale; fmadd s0, s1, s31, s1: v + v * that
    assert made[0][0].split()[4:13] == ["1e210800", "f81f0ff0", "bd000bff", "@page:x16", "bd40421f", "1f3ffc1f",
                                        "1f1f0420", "bd400bff", "f84107f0"]  # fmt: skip
    other = logic_steps.frames_lines(m, [{**row, "site": "main+0xa04", "kind": "s4"}])[1][0][0]
    assert other.split()[9:11] == ["1f3ffc9f", "1f1f18c5"]  # s5 = s6 + s6 * (s4 - 1) * scale
    assert logic_steps.frames_lines(m, [{**row, "kind": "s2"}])[1][0][0] is None  # not one of its factors
    assert logic_steps.frames_lines(m, [{**row, "site": "main+0xa08"}])[1][0][0] is None  # not a product


@pytest.mark.parametrize("site", ("99180", "989bc", "269add4", "1dafb4", "1e2ca8"))
def test_190_menu_animations_and_the_wheels_cap_go_by_the_step(site: str) -> None:
    """#1543: a layout's animations took a whole 60 Hz frame on each step, and a wheel could turn as far in a step of
    1/120 s as in one of 1/60: at 120 fps both ran up to twice as fast."""
    amount, factor, product = (w for w in hand_words(site) if w not in (0xF81F0FF0, 0xF84107F0))  # x16 pushed, popped
    temp, held = factor & 0x1F, amount & 0x1F
    assert factor & 0xFFC00000 == 0xBD400000 and temp != held
    assert scale_slots()[(factor >> 10 & 0xFFF) * 4] == 1.0
    assert product == 0x1E200800 | temp << 16 | held << 5 | held  # fmul sT, sT, sM


@pytest.mark.parametrize("hz", (60, 120, 144, 240))
@pytest.mark.parametrize("site", ("1db5cc", "1e32e0"))
def test_190_a_skidding_wheel_turns_by_the_step(site: str, hz: int) -> None:
    """#1543: a wheel that skids advances by the kart's speed, which is per 60 Hz frame, instead of by the distance of
    the step: at 120 fps it took a whole frame's advance in half the time."""
    add, load, thirty, *products = hand_words(site)
    assert add & 0xFFE0FC00 == 0x1E202800  # fadd, the original
    s = {add >> 5 & 31: 0.4, add >> 16 & 31: 0.1}
    s[add & 31] = s[add >> 5 & 31] + s[add >> 16 & 31]
    assert load & ~31 == logic_steps.ldr_imm(True, 0, 8, 8)  # LogicData.step2, x8 free: both paths load it next
    s[load & 31] = 2 / hz
    assert thirty & ~31 == 0x1E27D000  # fmov #30.0
    s[thirty & 31] = 30.0
    for w in products:
        assert w & 0xFFE0FC00 == 0x1E200800  # fmul
        s[w & 31] = s[w >> 5 & 31] * s[w >> 16 & 31]
    assert s[add & 31] == pytest.approx(0.5 * 60 / hz)


@pytest.mark.parametrize("sites", (
    ("1f6278", "1f63d8", "1f6538", "1f6690"),  # a vehicle's fan or propeller, four by part slot: its angle
    ("1f6de4", "1f6e48", "1f6eac", "1f6f10"),  # the same running down to its rest angle
    ("1f6e10", "1f6e74", "1f6ed8", "1f6f3c"),  # the spring that brings it there
    ("1f7cd0", "1f7d44", "1f7db8", "1f7e2c"),  # and its least speed
    ("20dc58",),  # a blend of the kart's
    ("2db40c",), ("2db41c",), ("2db424",), ("7fc65c",), ("7fc664",), ("7fc66c",),  # effects with a vehicle's speed
    ("31f420",), ("31fee8",), ("31fec0",), ("3209b0",), ("3f87ac",), ("3f97bc",), ("3f87cc",), ("3f978c",),  # ramps
    ("428d58",), ("428d5c",), ("428d70",), ("428e84",), ("428e88",), ("428eb0",),  # where a hanging part is
    ("48e660",), ("4901c4",), ("4db45c",), ("4dd3b4",), ("695270",), ("69527c",),  # a trail, two angles, a bounce
))  # fmt: skip
def test_190_sums_of_an_amount_per_step_take_it_by_the_step(sites: tuple[str, ...]) -> None:
    """#1543's class: at 120 fps each ran twice as fast. Every copy of a sum is there, or one part of four spins wrong."""
    made = []
    for site in sites:
        words = [w for w in hand_words(site) if w & 0xFFFFFC00 not in (0xF81F0C00, 0xF8410400)]
        factor, fused = next(w for w in words if w & 0xFFC00000 == 0xBD400000 and w >> 5 & 0x1F == 16), words[-2]
        assert scale_slots()[(factor >> 10 & 0xFFF) * 4] == 1.0
        assert fused & 0xFF200000 == 0x1F000000 and fused >> 16 & 0x1F == factor & 0x1F  # fmadd|fmsub by the slot
        made.append(fused)
    assert len(set(made)) == 1


@pytest.mark.parametrize("site", ("20a40c", "20a398", "20a754", "409418", "409428", "409438"))
def test_190_an_amount_added_to_what_each_step_makes_anew_stays_whole(site: str) -> None:
    """The turn a step adds up (+0x310) is cleared as it is read and multiplied by the step, and a driver's place is
    copied from its body before its offset goes on: scaled as well, the karts lost 8 % of ground at 120 fps."""
    assert {r[0]: r[1] for r in rows_190("logic-frames-190.tsv")}[f"main+0x{site}"] == "skip"
    assert f"site logichz main {site} " not in (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize(("offset", "reg"), (("2cad14", 12), ("2cb918", 9), ("2cbae0", 8)))
def test_190_ground_contact_speed_uses_the_step_rate(offset: str, reg: int) -> None:
    # The two point displacements and the angle change are relative to the last update.
    rows = {r[0]: r[1:4] for r in rows_190("logic-steps-190.tsv")}
    assert rows[f"main+0x{offset}"] == ["60", "movz", "STEP"]
    assert hand_words(offset) == [logic_steps.ldr_imm(False, reg, reg, 4)]  # LogicData.rate


def test_190_ground_contact_clock_preserves_the_elapsed_time_windows() -> None:
    # The 6 and 90 thresholds are in 60 Hz frames. The independent four-second
    # timer has both countdowns patched already, so its initial value stays 240.
    assert hand_words("2ca9b4") == [0x1E254000, 0xBD403201]  # floor(s0), load clock60
    text = (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8")
    for site in ("2ccdec", "2cd05c"):
        assert f"site logichz main {site} " not in text


def test_a_table_of_constants_moves_to_consecutive_slots() -> None:
    # adrp x27, page of 0x2000; add x27, x27, #0x30: a two-entry table [0.0667, 0.02] read as [x27, w9, uxtw #2]
    page = adrp(BASE + 0x900, BASE + 0x2000, 27)
    words = {0x900: page, 0x904: 0x91000000 | 0x30 << 10 | 27 << 5 | 27, 0x2030: 0x3D889A03, 0x2034: 0x3CA3D70A}
    m = Model(words, [], set())
    rows = [
        {"site": "main+0x800", "form": "scale", "kind": "fmov", "value": "0.5", "note": "n"},
        {"site": "main+0x904", "form": "scale2", "kind": "table", "value": "0.0667,0.02", "note": "g"},
    ]
    m.words[0x800] = 0x1E2C1000  # fmov s0, #0.5
    slots, made = logic_steps.frames_lines(m, rows)
    assert slots == ["slot 40 scale 3f000000", "slot 44 scale2 3d889a03", "slot 48 scale2 3ca3d70a"]
    assert made[1][0].startswith(f"site logichz main 900 {page:08x} @page:x27 ")
    assert made[2][0].split()[5] == f"{0x91000000 | 0x44 << 10 | 27 << 5 | 27:08x}"  # add x27, x27, #0x44
    rows[1]["value"] = "0.0667,0.03"
    assert "entry 1 is 0.0199999996" in logic_steps.frames_lines(m, rows)[1][1][1]


def test_a_hoisted_page_load_with_no_free_register_goes_through_its_own_and_gives_it_back() -> None:
    # adrp x14, page of 0x3000 at 0x900; ... ldr s0, [x14, #0x8c0] at 0x950 (main+0x205e50); every candidate in use
    page = adrp(BASE + 0x900, BASE + 0x3000, 14)
    m = Model({0x900: page, 0x950: 0xBD48C1C0}, [], {"x16", "x17"})
    m.func = lambda off: (0x800, 0xA00)
    m.word = lambda off: m.words.get(off, 0x8B0F0129 if off > 0x950 else 0xD503201F)  # add x9..x15 after: all read
    got, why = logic_steps.site_line(
        m, {"site": "main+0x950", "kind": "load", "const": "0.7", "clase": "STEP", "field": 0x50}
    )
    assert why == "" and got.split()[5:8] == ["@page:x14", "bd4051c0", f"{adrp(BASE + 0x950, BASE + 0x3000, 14):08x}"]


def test_the_slots_end_below_the_host_calls() -> None:
    """The patch page also holds the addresses the game's code calls the runtime at: a slot over one would be jumped to."""
    runtime = Path(__file__).resolve().parents[2] / "runtime"
    text = "".join(p.read_text(encoding="utf-8") for p in runtime.rglob("*.c"))
    hosts = [int(x, 16) for x in re.findall(r"^#define \w+_HOST +(0x[0-9a-f]+)", text, re.M)]
    assert hosts and logic_steps.SLOTS_END <= min(hosts)


def scale_slots() -> dict[int, float]:
    """The 60 Hz amounts whose slots logic_slots_fill multiplies by 60/N. Slot offsets can change on regeneration."""
    text = (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8")
    slots = re.findall(r"^slot ([0-9a-f]+) scale ([0-9a-f]{8})", text, re.M)
    return {int(offset, 16): struct.unpack(">f", bytes.fromhex(bits))[0] for offset, bits in slots}


def float_load_offset(site: str) -> int:
    load = hand_words(site)[0]
    assert load & 0xFFC00000 == 0xBD400000  # ldr sT, [page, #offset]
    return (load >> 10 & 0xFFF) * 4


def test_190_acoustic_probe_ramps_scale_both_directions() -> None:
    # Four pairs of fields share these constants. Each positive step is also its ramp's snap threshold.
    slots = scale_slots()
    assert float_load_offset("3f4544") == logic_steps.FIELD["1/60"]
    assert slots[float_load_offset("3f453c")] == pytest.approx(-1 / 60)
    assert slots[float_load_offset("3f4504")] == pytest.approx(-1 / 3)
    assert slots[float_load_offset("3f450c")] == pytest.approx(1 / 3)


def test_190_room_reverb_ramp_takes_half_a_second_in_either_direction() -> None:
    # 0x3f4eb8 indexes the two signed steps. The snap threshold must match their magnitude at every rate.
    slots = scale_slots()
    assert float_load_offset("3f4ec0") == logic_steps.FIELD["1/30"]
    assert hand_words("3f4e90") == []  # @page only
    (add,) = hand_words("3f4e94")
    assert add & 0xFFC003FF == 0x91000129  # add x9, x9, #offset
    table = add >> 10 & 0xFFF
    assert (slots[table], slots[table + 4]) == pytest.approx((-1 / 30, 1 / 30))


def test_lines_by_hand_use_slots_of_their_own():
    """The generator renumbers its slots when a constant is added, so a line below its block that loads one of them
    reads another constant after the next run (0xe0 went from 1.0 to 0.09 under 39 lines)."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    block, hand = text.split("# end of logichz step constants", 1)
    block = block[block.index("# logichz step constants: generated") :]
    generated = {int(m[1], 16) for m in re.finditer(r"^slot (\w+) ", block, re.M)}
    assert generated
    wrong = []
    for line in hand.splitlines():
        code = line.split("#", 1)[0]
        page = re.search(r"@page:x(\d+)", code)
        if not code.startswith("site logichz ") or not page:
            continue
        for word in re.findall(r"\b[0-9a-f]{8}\b", code[page.end() :]):
            w = int(word, 16)
            load = w >> 22 in (0x2E5, 0x2F5) and w >> 5 & 0x1F == int(page[1])  # ldr w|s, [the page, #imm]
            if load and (w >> 10 & 0xFFF) * 4 in generated:
                wrong.append(line)
    assert not wrong, wrong[:5]


def test_the_replay_clock_reaches_every_step():
    """The recorder takes its step from the clock's integer part. Adding the image's own 1.1 frames now and then went
    over one, and without the first step of a block of 64 the block kept old offsets: the game stopped copying a length
    read from the wrong place."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    for site in ("2b2ecc", "2b3034"):
        assert f"site logichz main {site} 1e2e1001 1e254000 @page:x16 bd403201 " in text


@functools.lru_cache(maxsize=None)
def hand_words(site: str) -> list[int]:
    """The replacement of a logichz line of 1.9.0 without its page load (the page is then in the register it names)."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    found = re.search(rf"^site logichz main {site} [0-9a-f]{{8}} ([^#\n]*)", text, re.M)
    assert found, site
    return [int(w, 16) for w in found[1].split() if not w.startswith("@")]


def run(
    words: list[int], regs: dict[int, int], mem: dict[tuple[int, int], int], *, condition: bool | None = None
) -> dict[int, int]:
    """The few 32-bit words of these lines; memory by (base register, offset), pushes and pops of a register skipped."""
    regs = dict(regs)
    for w in words:
        d, n, m = w & 31, w >> 5 & 31, w >> 16 & 31
        if w >> 22 == 0x2E5:
            regs[d] = mem[n, (w >> 10 & 0xFFF) * 4]
        elif w & 0xFFE0FC00 == 0x1B007C00:  # mul
            regs[d] = regs[n] * regs[m] & 0xFFFFFFFF
        elif w & 0xFFFFFC00 in (0x1A9FC000, 0x1A9FA000):  # csel wD, wN, wzr, gt or ge
            assert condition is not None
            regs[d] = regs[n] if condition else 0
        elif w & 0xFFC00000 in (0x11000000, 0x51000000, 0x71000000):  # add, sub, subs
            imm = w >> 10 & 0xFFF
            regs[d] = regs[n] + (imm if w >> 30 == 0 else -imm) & 0xFFFFFFFF
        elif w & 0xFFE0FC00 in (0x0B000000, 0x4B000000):
            regs[d] = regs[n] + (regs[m] if w >> 30 == 0 else -regs[m]) & 0xFFFFFFFF
        elif w & 0xFFFFFC00 == 0x1A9F0000:  # csel wD, wN, wzr, eq
            assert condition is not None
            regs[d] = regs[n] if condition else 0
        elif w & 0xFFFFFC00 == 0x5AC01000:  # clz
            regs[d] = 32 - regs[n].bit_length()
        elif w & 0xFFE00000 == 0x2A000000:  # orr, lsl
            regs[d] = regs[n] | regs[m] << (w >> 10 & 63) & 0xFFFFFFFF
        elif w & 0xFFC0FC00 == 0x53007C00:  # lsr
            regs[d] = regs[n] >> (w >> 16 & 63)
        elif w >> 22 == 0x2E4:
            mem[n, (w >> 10 & 0xFFF) * 4] = regs[d]
        else:
            assert w in (0xF81F0FF0, 0xF81F0FF1, 0xF84107F0, 0xF84107F1), f"{w:08x}"
    return regs


@pytest.mark.parametrize("hz", [60, 90, 120, 144, 165, 240])
def test_beach_fish_jump_and_wait_in_console_frames(hz: int) -> None:
    """The fish tests its OLD flight age for the jump event. Holding 1 for two updates must not play it twice."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    assert "site logichz main 2308eb0 " not in text  # height uses age/60, even at higher rates
    event, air, wait_step = (hand_words(site) for site in ("2308ec8", "2308ec4", "2308f1c"))
    for phase in (0, hz // 2, hz - 1):
        for flight, wait in ((18, 0), (26, 1), (35, 0), (43, 4)):
            age = rest = jumps = landings = 0
            owed = phase
            for step in range(hz * 3):
                frame, owed = divmod(owed + 60, hz)
                page = {(16, 0x14): frame, (23, 0x14): frame}
                if age < flight:
                    flag = run(event, {}, page, condition=age == 1)[23]
                    assert flag == (age == 1 and frame == 1)
                    jumps += flag
                    age = run(air, {10: age}, page)[10]
                    landings += age == flight
                else:
                    rest = run(wait_step, {10: rest}, page)[10]
                if age == flight and rest == wait:
                    age = rest = 0
                elapsed = ((step + 1) * 60 + phase) // hz
                assert age + rest == elapsed % (flight + wait)
                assert jumps == (elapsed + flight + wait - 2) // (flight + wait)
                assert landings == (elapsed + wait) // (flight + wait)


@pytest.mark.parametrize("step", [1.0, 60 / 90, 0.5, 60 / 144, 60 / 165, 0.25, 0.125, 0.517])
def test_190_water_pitch_impulse_survives_the_fractional_step(step: float) -> None:
    """The +0x348 timer applies its kick once. Its contribution to angular velocity gets one step at 0x1f2994."""
    strength = 0.75
    s = {0: 0.035, 11: strength}
    for word in hand_words("1e0524"):
        dst, left, right = word & 31, word >> 5 & 31, word >> 16 & 31
        if word == logic_steps.ldr_imm(True, 1, 20, 0xDC):  # reciprocal step paired with +0xd8
            s[dst] = 1 / step
        else:
            assert word & 0xFFE0FC00 == 0x1E200800  # fmul
            s[dst] = s[left] * s[right]
    assert s[0] * step == pytest.approx(0.035 * strength)
    assert s.keys() == {0, 1, 11} and s[11] == strength


@pytest.mark.parametrize("steps", [(120,), (80,), (60,), (23, 81, 42, 62, 52, 19, 27, 88)])
def test_cape_turtle_intervals_and_tricks_follow_the_state_clock(steps: tuple[int, ...]) -> None:
    """The slot 23 update follows the state step. Periods compare the old age, trick and performance the new age."""
    periods = [
        (hand_words(add), hand_words(sub), reg, limit)
        for add, sub, reg, limit in (
            ("2254b74", "2254b84", 20, 600),
            ("2254db4", "2254dd0", 9, 37),
            ("2255ba0", "2255bb0", 20, 1),
        )
    ]
    ages = [599, 37, 0]  # phase +0x2fc can start exactly at its duration (0x2254788)
    trick, active, perform = map(hand_words, ("2255f88", "2254f70", "2255fac"))
    try_trick, try_perform = map(hand_words, ("2255f9c", "2255fc0"))
    # run() takes the comparison result as input. Both selects must include the first eligible tick (GE).
    assert (try_trick[-1], try_perform[-1]) == (0x1A9FA215, 0x1A9FA216)
    now = elapsed = trick_age = perform_age = 0
    delay = None
    starts, actions = [], []
    for image in range(1800):
        now += steps[image % len(steps)]  # 1/7200 s each, 120 per console frame
        tick = now // 120 - elapsed
        elapsed += tick
        page = {(16, 20): tick, (16, 36): (1 - tick) << 30}
        for i, (add, sub, src, limit) in enumerate(periods):
            mark = 8 if src == 20 else 10
            age = run(add, {src: ages[i]}, page)[8]
            threshold = run(sub, {mark: limit}, page)[mark]
            due = ages[i] >= threshold
            assert due == (tick and (elapsed - 1) % limit == 0)
            ages[i] = 0 if due else age

        # After a successful trick, a child with a delay of five acts on its sixth tick.
        # The next update clears the active flag and restarts the interval at one.
        if run(active, {8: int(delay is not None)}, page)[31] == 0:
            assert delay is not None
            if delay == -1:
                delay = None
                trick_age = 0
            else:
                if delay == 0:
                    actions.append(elapsed)
                delay -= 1
        if delay is None:
            trick_age = run(trick, {8: trick_age}, page)[20]
            if run(try_trick, {}, page, condition=trick_age >= 60)[21]:
                starts.append(elapsed)
                delay = 5
        perform_age = run(perform, {8: perform_age}, page)[20]
        assert run(try_perform, {}, page, condition=perform_age >= 120)[22] == (tick and elapsed >= 120)
        assert run(try_trick, {}, page, condition=True)[21] == tick  # retry after finding no eligible player
    assert starts == list(range(60, elapsed + 1, 66))
    assert actions == list(range(66, elapsed + 1, 66))


def test_cape_turtle_fallback_request_survives_until_the_next_tick() -> None:
    # With an empty player list, +0x304 produces a single request when the old count exceeds 3599.
    timer, compare, read, clear = map(hand_words, ("2255f40", "2255f48", "2255040", "2255ea4"))
    assert read[0] == 0x394BC008  # ldrb w8, [x0, #0x2f0]
    assert clear == [0xB9401610, 0x0A300908]  # bic w8, w8, frames60, lsl #2
    age, flags = 3599, 0x18
    for tick, want_age, request in [(1, 3600, False), (0, 3600, False), (1, 0, False), (0, 0, False), (1, 1, True)]:
        page = {(16, 20): tick}
        assert bool(run(read[1:], {8: flags}, page)[8] & 4) == request
        flags &= ~(tick << 2)
        age = run(timer, {8: age}, page)[9]
        if 0 < run(compare, {9: age}, page)[31] < 1 << 31:  # signed greater
            flags |= 4
            age = 0
        assert age == want_age


@pytest.mark.parametrize("hz", [30, 45, 60, 90, 120, 144, 165, 240, 480])
def test_190_water_sound_uses_two_60_hz_intervals_and_only_new_samples(hz: int) -> None:
    """A 1.5 rad/s rise clears 0.035 over two 60 Hz intervals. At 120 Hz two updates used to give only 0.025.
    While pitch uses the held pair, a new water contact must not fire the sound from a stale rise."""
    pop, gate = hand_words("2cf048"), hand_words("2cf100")
    assert pop[-1] == 0x7100054A  # subs w10, w10, #1 sets the flags for b.lt
    history = [0.0, 0.0, 0.0]  # prefilled by 0x98dbac
    owed = samples = 0
    angle = 0.0
    for _ in range(hz):
        whole, owed = divmod(owed + 60, hz)
        # Long images run multiple full steps. Short ones carry a fractional remainder.
        for _ in range(max(1, whole)):
            tick = int(whole != 0)
            angle += 1.5 / max(60, hz)
            result = run(pop, {9: len(history)}, {(10, 20): tick})
            assert result == {9: 3, 10: 2 if tick else 0xFFFFFFFF}
            if result[10] == 2:
                history = [*history[1:], angle]
                samples += 1
            rising = history[-1] - history[-3] > 0.035
            assert run(gate, {}, {(11, 20): tick}, condition=rising) == {11: tick if samples >= 2 else 0}
    assert samples == 60


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_a_new_ground_normal_always_finds_room_in_the_ring(count: int) -> None:
    """The kart keeps the last three ground normals and uses the oldest; a sharp change pushes the new one three times.
    The pop at 0x20c120 waits for a 60 Hz frame, so without room made here the third push was lost and the kart landed
    with the normal of the ramp it had left."""
    mem = {(19, 0x88): 3, (19, 0x90): count}
    assert run(hand_words("20d4f0"), {}, mem)[8] == mem[19, 0x90] == min(count, 2)


@pytest.mark.parametrize("hz", [60, 120, 144, 240])
@pytest.mark.parametrize("site", ["20ef4cc", "a50c4", "64b080", "5bc148"])
def test_the_first_step_of_a_state_runs_on_one_image(site: str, hz: int) -> None:
    """Zero runs a kart's first-frame work, takes coins on a hit, starts a boost sound or handles an item landing.
    Leaving the counter at 0 on an image without a 60 Hz frame repeats the entry."""
    for phase in range(hz // 12):
        n, entries, owed = 0, 0, phase * 60 % hz
        for _ in range(hz // 6):
            owed += 60
            frame, owed = owed // hz, owed % hz
            entries += n == 0
            n = run(hand_words(site), {8: n}, {(16, 0x14): frame})[8]
        assert entries == 1, (site, hz, phase)


@functools.lru_cache(maxsize=None)
def slot(off: int, hz: int) -> float:
    """A slot's value at a logic rate, as logic_slots_fill (runtime/core/boot/patches.c) writes it."""
    text = (ROOT / "recomp" / "patches-mkw-190.txt").read_text(encoding="utf-8")
    found = re.search(rf"^slot {off:x} (\w+) ([0-9a-f]{{8}})", text, re.M)
    assert found, hex(off)
    value, r = struct.unpack("<f", bytes.fromhex(found[2])[::-1])[0], 60 / hz
    return {"scale": value * r, "decay": value**r, "lerp": 1 - (1 - value) ** r}[found[1]]


def frun(site: str, regs: dict[int, float], hz: int, out: int = 2) -> float:
    """The register that the line of a float operation leaves its result in: what it adds, multiplies and loads."""
    words = hand_words(site)
    s, stack = dict(regs), {}
    for w in words:
        d, n, m, a = w & 31, w >> 5 & 31, w >> 16 & 31, w >> 10 & 31
        if w in (0xF81F0FF0, 0xF84107F0):  # x16 pushed and popped
            continue
        if w >> 22 in (0x2F4, 0x2F5) and n == 31:
            if w >> 22 == 0x2F4:
                stack[w >> 10 & 0xFFF] = s.get(d, 0.0)
            else:
                s[d] = stack[w >> 10 & 0xFFF]
        elif w >> 22 == 0x2F5 and n == 16:
            s[d] = slot((w >> 10 & 0xFFF) * 4, hz)
        elif w & 0xFFFFFFE0 == 0x1E2E1000:  # fmov, #1.0
            s[d] = 1.0
        elif w & 0xFFE0FC00 == 0x1E200800:
            s[d] = s[n] * s[m]
        elif w & 0xFFE0FC00 == 0x1E203800:
            s[d] = s[n] - s[m]
        elif w & 0xFFFFFFE0 == 0x1E2C1000:  # fmov, #0.5
            s[d] = 0.5
        elif w & 0xFFFFFC00 == 0x1E20C000:
            s[d] = abs(s[n])
        elif w & 0xFFE0FC00 == 0x1E202800:
            s[d] = s[n] + s[m]
        elif w & 0xFFE0FC00 == 0x1E206800:
            s[d] = max(s[n], s[m])
        elif w & 0xFFE0FC00 == 0x1E201800:
            s[d] = s[n] / s[m]
        elif w & 0xFFE00C00 == 0x1E200C00:  # fcsel, the condition true
            s[d] = s[n]
        elif w & 0xFFE08000 == 0x1F000000:
            s[d] = s[a] + s[n] * s[m]
        else:
            raise AssertionError(f"{w:08x}")
    changed = {k for k in regs if s[k] != regs[k]}
    assert len(changed) <= 1, (site, changed)  # the registers it borrowed are back
    return s[out]


# (input's add, the two of the first stage, the two of the second, the second stage's decay), 0x649a70 and 0x1de350
SPRINGS = [("649f24", "649f50", None, "649f80", "649f84", 0.9462), (None, "1de934", "1de938", "1de96c", "1de970", 0.9)]


@pytest.mark.parametrize("hz", [120, 144, 240])
@pytest.mark.parametrize("spring", SPRINGS)
def test_a_spring_of_the_kart_follows_the_same_curve_at_every_rate(spring: tuple, hz: int) -> None:
    """The angle that a drift opens (+0x3a8 of the kart) and the lean of its body are springs of two stages, each a decay
    and an add a step. With the second decay of the first left as it was, a drift opened to 60 % of its angle at 120 Hz;
    with the adds of the other, the body turned further than at 60."""
    push, decay1, add1, decay2, add2, second = spring

    def curve(rate: int) -> list[float]:
        x = v = 0.0
        out = []
        for i in range(rate * 2):
            if rate == 60:
                v = 0.9 * v + 0.01
                x = second * x + v
            else:
                kick = 0.01 if push is None else frun(push, {0: 0.01, 2: 0.0}, rate)
                v = frun(decay1, {1: 0.9, 2: v}, rate)
                v = v + kick if add1 is None else frun(add1, {2: v, 3: kick}, rate)
                x = frun(add2, {2: frun(decay2, {1: second, 2: x}, rate), 3: v}, rate)
            if (i + 1) * 12 % rate == 0:
                out.append(x)
        return out

    top = max(curve(60))
    assert curve(hz) == pytest.approx(curve(60), abs=0.06 * top)


@pytest.mark.parametrize("hz", [120, 144, 240])
@pytest.mark.parametrize("add", [("649e64", 1, 2), ("64a094", 1, 2), ("64a24c", 0, 1), ("20a56c", 0, 2)])
def test_a_spring_turns_the_body_as_far_at_every_rate(add: tuple, hz: int) -> None:
    """The integrator turns the body by +0x314 times the step. The springs of 0x649a70 add how far they moved in the step:
    added as it is, that counted for half at 120 Hz, and a drift's hop turned the kart a third less."""
    site, moved, turn = add
    r = 60 / hz
    steering, whole = 0.002, 0.3
    turned = sum(frun(site, {moved: whole * r / 60, turn: steering}, hz, moved) * r for _ in range(hz))
    assert turned == pytest.approx(whole + 60 * steering)


# (target - stick, the limit's step with the last change in its third register, the stick's add) with their registers:
# x and y of f_4a0fc0 and of f_4ac020
STICKS = [
    (("4a2360", 11, 0, 1), ("4a2370", 4, 3, 6, 5), ("4a23ac", 0, 1, 1)),
    (("4a2388", 8, 2, 16), ("4a23b8", 4, 3, 7, 3), ("4a23ec", 2, 3, 0)),
    (("4ac048", 2, 1, 2), ("4ac064", 5, 4, 7, 6), ("4ac09c", 1, 2, 1)),
    (("4ac04c", 3, 0, 3), ("4ac0a8", 5, 4, 16, 4), ("4ac0dc", 0, 3, 0)),
]


@pytest.mark.parametrize("hz", [120, 144, 240])
@pytest.mark.parametrize("stick", STICKS)
def test_the_stick_of_a_bot_turns_as_fast_at_every_rate(stick: tuple, hz: int) -> None:
    """A bot's stick speeds up by at most 0.1 a step: from full lock it is back at the centre after 4 steps of 1/60 s, and
    a bot steers against its drift from there. Taken once per logic step that was 2.2 of them at 120 Hz."""
    (left, a, b, e), (limit, n, m, last, g), (add, base, v, x) = stick

    def centre(rate: int) -> float:
        """When the stick passes the centre, in 1/60 s; it must stop at the other lock, not past it."""
        at, speed, when = 1.0, 0.0, 0.0
        for i in range(rate // 2):
            gap = -1.0 - at if rate == 60 else frun(left, {a: -1.0, b: at}, rate, e)
            step = 0.1 if rate == 60 else frun(limit, {n: 0.1, m: 0.1, last: speed}, rate, g)
            speed = max(min(speed - step, 0.0), gap)  # the game's fcsel chain, for a gap below 0
            new = at + speed if rate == 60 else frun(add, {base: at, v: speed}, rate, x)
            if new <= 1e-6 < at:
                when = (i + at / (at - new)) * 60 / rate
            at = new
            assert at > -1.0 - 1e-5
        assert at == pytest.approx(-1.0, abs=1e-5)
        return when

    assert centre(60) == pytest.approx(4.0, abs=0.01)
    assert centre(hz) == pytest.approx(4.0, abs=0.1)
