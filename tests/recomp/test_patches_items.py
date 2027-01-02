"""The lines of recomp/patches-mkw-190.txt for thrown items (#1467), run word by word over a model of an item, its body
and the physics world: at 60, 120, 144 and 240 fps and at a free rate an item covers the console's distance.

- without them the same model goes N / 60 times as far, as the game did;
- a shell's update runs once per 60 Hz frame (main+0x5bb5c0 takes its place on the other images), any other item's on
  each image; a fireball's move and a bob-omb's walk likewise, through main+0x1116540 (br x4);
- a green shell and a fireball keep their own positions and travel the right distance over both steps of a 58 Hz image
- Boo keeps the kart-follow path available between ticks and attempts the handoff once, including on frame zero;
- a boomerang and Kamek's magic do nothing in their phase on an image between two 60 Hz frames;
- the pushes of gravity on a free body are for the image's step.

Usage: uv run pytest tests/recomp/test_patches_items.py
"""

from __future__ import annotations

from collections.abc import Iterator
import functools
import random
import re
import struct
from pathlib import Path

import pytest

TABLE = Path(__file__).resolve().parents[2] / "recomp" / "patches-mkw-190.txt"
BASE, PAGE, ITEM, V, W, NEXT, VT, STACK = 0x7000000000, 0x7003820000, 0x1000, 0x4000, 0x4100, 0x4200, 0x5000, 0x9000
GREEN, COIN, RED, BLUE, BANANA, FIREBALL = 0x5BEF10, 0xA4EF80, 0xA4FD20, 0x20EF150, 0x5BA7E0, 0x2497F0
BRO_HAMMER, BRO_CONTACTS = 0x22B93A0, 0x22BA100
AHEAD, NOTHING, BR_X4 = 0x5BB5C0, 0x20D0E90, 0x1116540


@functools.cache
def line(site: int) -> list[str]:
    found = re.search(rf"^site logichz main {site:x} [0-9a-f]{{8}} ([^#\n]*)", TABLE.read_text(encoding="utf-8"), re.M)
    assert found, hex(site)
    return found[1].split()


class Cpu:
    """The words these lines use. Memory is 32-bit cells; floats are kept as float32 in S registers."""

    def __init__(self) -> None:
        self.x, self.s = [0] * 32, [0.0] * 32
        self.m: dict[int, int] = {}

    def f(self, a: int) -> float:
        return struct.unpack("<f", struct.pack("<I", self.m[a]))[0]

    def put(self, a: int, *v: float) -> None:
        for i, one in enumerate(v):
            self.m[a + 4 * i] = struct.unpack("<I", struct.pack("<f", one))[0]

    def run(self, site: int, x: dict[int, int] | None = None) -> int | None:
        """Runs the line's words; the target of its final bl, if it has one."""
        self.x[31] = STACK
        for r, v in (x or {}).items():
            self.x[r] = v
        for t in line(site):
            if t.startswith("@page:x"):
                self.x[int(t[7:])] = PAGE
            elif int(t, 16) >> 26 == 0x25:
                imm = (int(t, 16) & 0x3FFFFFF ^ 0x2000000) - 0x2000000
                return site + 4 * imm
            else:
                self.word(int(t, 16), site)
        assert self.x[31] == STACK
        return None

    def word(self, w: int, site: int) -> None:
        d, n, m, a = w & 31, w >> 5 & 31, w >> 16 & 31, w >> 10 & 31
        wide, x, s = w >> 31, self.x, self.s
        mask = (1 << 64) - 1 if wide else 0xFFFFFFFF
        reg = lambda r: 0 if r == 31 else x[r] & mask  # noqa: E731
        imm12, imm6 = w >> 10 & 0xFFF, w >> 10 & 63
        if w & 0xFFE00C00 in (0xF8000C00, 0xF8400400):  # str x, [sp, #-16]! and ldr x, [sp], #16
            if w & 0x400000:
                x[d] = self.m[x[n]] | self.m[x[n] + 4] << 32
                x[n] += 16
            else:
                x[n] -= 16
                self.m[x[n]], self.m[x[n] + 4] = x[d] & 0xFFFFFFFF, x[d] >> 32
        elif w & 0xFFC00000 == 0xF9400000:
            x[d] = self.m[x[n] + 8 * imm12] | self.m[x[n] + 8 * imm12 + 4] << 32
        elif w & 0xFFC00000 == 0xB9400000:
            x[d] = self.m[x[n] + 4 * imm12]
        elif w & 0xFFC00000 == 0xBD400000:
            s[d] = self.f(x[n] + 4 * imm12)
        elif w & 0xFFC00000 == 0xBD000000:
            self.put(x[n] + 4 * imm12, s[d])
        elif w & 0xFFC00000 in (0x2D400000, 0x2D000000):  # ldp, stp of two S registers
            at = x[n] + 4 * (w >> 15 & 63)
            if w & 0x400000:
                s[d], s[a] = self.f(at), self.f(at + 4)
            else:
                self.put(at, s[d], s[a])
        elif w & 0x9F000000 == 0x90000000:  # adrp
            v = (w >> 5 & 0x7FFFF) << 2 | w >> 29 & 3
            x[d] = (BASE + site & ~0xFFF) + ((v ^ 1 << 20) - (1 << 20) << 12)
        elif w & 0x7F800000 in (0x11000000, 0x51000000):  # add, sub of an immediate
            x[d] = x[n] + (-imm12 if w & 0x40000000 else imm12) & mask
        elif w & 0x7FE0FC00 in (0x0B000000, 0x4B000000):
            x[d] = reg(n) + (-reg(m) if w & 0x40000000 else reg(m)) & mask
        elif w & 0x1F000000 == 0x0A000000 and w & 0x60000000 != 0x60000000:  # and, orr, eor, bic; lsl or lsr of wM
            v = reg(m) >> imm6 if w >> 22 & 3 == 1 else reg(m) << imm6 & mask
            v = ~v & mask if w >> 21 & 1 else v
            x[d] = (reg(n) & v, reg(n) | v, reg(n) ^ v)[w >> 29 & 3]
        elif w & 0x7FFFFC00 == 0x5AC01000:
            x[d] = (64 if wide else 32) - reg(n).bit_length()
        elif w & 0xFFC0FC00 == 0xD340FC00:  # lsr x
            x[d] = reg(n) >> (w >> 16 & 63)
        elif w & 0xFFE00000 == 0x52A00000:  # movz w, lsl #16
            x[d] = (w >> 5 & 0xFFFF) << 16
        elif w & 0xFFFFFC00 == 0x1E220000:  # scvtf s, w
            s[d] = float((reg(n) ^ 1 << 31) - (1 << 31))
        elif w & 0xFFFFFC00 == 0x1E270000:  # fmov s, w
            s[d] = struct.unpack("<f", struct.pack("<I", x[n]))[0]
        elif w & 0xFFFFFFE0 == 0x1E2E1000:
            s[d] = 1.0
        elif w & 0xFF20FC00 in (0x1E200800, 0x1E201800, 0x1E202800, 0x1E203800):
            p, q = s[n], s[m]
            s[d] = {0: lambda: p * q, 1: lambda: p / q, 2: lambda: p + q, 3: lambda: p - q}[w >> 12 & 3]()
        elif w & 0xFF208000 in (0x1F000000,) or w & 0xFF208000 == 0x1F008000:  # fmadd, fmsub
            p = s[n] * s[m]
            s[d] = s[a] + (-p if w & 0x8000 else p)
        else:
            raise AssertionError(f"{site:#x}: {w:08x}")


def images(rate: float | None) -> Iterator[tuple[float, int, float]]:
    """(rate, 60 Hz frames, part of the next one already run) of each image; None: a free rate."""
    rnd, part = random.Random(1467), 0.0
    while True:
        n = rate or rnd.uniform(62, 240)
        part += 60 / n
        frames = int(part + 1e-9)
        part = max(part - frames, 0.0)
        yield n, frames, part


def page(c: Cpu, n: float, frames: int, part: float, substeps: int = 1) -> None:
    c.put(PAGE, 1 / n, n)
    c.m[PAGE + 0x14] = frames
    clock = min(part, 1 - 1 / 64)
    # Both steps read the same page. For two steps the first target's influence on the final position is q
    # times the second's, and the first would want an extra q of lead (patches.c, item_bias).
    q = 1 - 60 / n
    bias = part - clock + (q * q / (1 + q) if substeps == 2 else 0)
    c.put(PAGE + 0x30, frames + clock, bias)
    c.put(PAGE + 0xA3C, 60 / n)


def due(c: Cpu, update: int, site: int = 0x4D8D80) -> bool:
    """Whether the state machine calls the item's own update in this image."""
    c.m[VT + 0x368], c.m[VT + 0x36C] = BASE + update & 0xFFFFFFFF, BASE + update >> 32
    c.run(site, {8: VT, 19: ITEM})
    assert c.x[8] - BASE in (update, AHEAD)
    return c.x[8] - BASE == update


def called(c: Cpu, site: int, function: int, other: int = NOTHING) -> bool:
    """Whether a call through main+0x1116540 reaches the function in this image, not the one that takes its place."""
    assert c.run(site, {0: ITEM, 19: ITEM}) == BR_X4
    assert c.x[4] - BASE in (function, other)
    return c.x[4] - BASE == function


# (own position kept by the item, the line of its next position, of its velocity; the direction, speed and fall there)
SHELL = (False, 0, 0x497F6C, 0x52C, 0x574, 0x578)
OWN = (True, 0x5BF850, 0x5BF864, 0x52C, 0x574, 0x578)
FIRE = (True, 0x249FF0, 0x24A004, 0x67C, 0x688, 0x68C)
HAMMER = (False, 0, 0x22BA74C, 0xE0, 0xCC, 0xD4)


def throw(kind: tuple, update: int, rate: float | None, seconds: float, patched: bool = True):
    """An item thrown at 60 m/s: (its distance, the time, its updates, its speed in each image)."""
    own, ahead, velocity, direction, speed, fall = kind
    c = Cpu()
    c.m[ITEM + 0x6C], c.m[ITEM + 0x6E0] = 0, 1
    c.put(ITEM + direction, 0, 0, 1)
    c.put(ITEM + speed, 60)
    c.put(ITEM + fall, 0)
    c.put(ITEM + 0xF0, 0, -1, 0)
    c.put(W, 0, 0, 0)
    body, mine, v, t, updates, speeds = 0.0, 0.0, 0.0, 0.0, 0, []
    for hz, ticks, part in images(rate):
        if t >= seconds:
            return body, t, updates, speeds
        substeps = max(ticks, 1)
        n, frames = hz * substeps, int(ticks > 0)
        page(c, n, frames, part, substeps)
        start = body
        for _ in range(substeps):
            steps = c.m[ITEM + 0x6C]
            if not patched:
                run = True
            elif update == FIREBALL:
                run = called(c, 0x5C13F8, FIREBALL)
            elif update == BRO_HAMMER:
                run = called(c, 0x22B7310, BRO_HAMMER, BRO_CONTACTS)
            else:
                run = due(c, update)
            if run:
                updates += 1
                mine = (body if not own or steps <= 1 else mine) + 1.0  # speed / 60, no time in it
                c.put(NEXT, *[0.0] * 11, mine)
                if patched and own and steps:
                    assert c.run(ahead, {3: NEXT, 19: ITEM}) == 0x48D560
                c.put(V, 0, 0, (c.f(NEXT + 0x2C) - body) * n)  # main+0x48d560: the world's 1 / dt
                if patched:
                    assert c.run(velocity, {1: V, 2: W}) == 0x48CE10
                v = c.f(V + 8)
            body += v / n  # the world's step
            c.m[ITEM + 0x6C] += 1 if not patched else frames or steps == 0  # the tick0 at 0x4d8d58
        t += 1 / hz
        speeds.append((body - start) * hz)


ITEMS = [(SHELL, RED), (SHELL, COIN), (SHELL, BLUE), (OWN, GREEN), (FIRE, FIREBALL), (HAMMER, BRO_HAMMER)]


@pytest.mark.parametrize("rate", [58, 59.5, 60, 120, 144, 240, None])
@pytest.mark.parametrize(("kind", "update"), ITEMS)
def test_an_item_covers_the_same_distance_at_any_rate(kind: tuple, update: int, rate: float | None) -> None:
    far, t, updates, speeds = throw(kind, update, rate, 5.0)
    assert abs(far - 60 * t) <= 1.01  # one step at the most, once, at the throw
    assert abs(updates - 60 * t) <= 1.01
    settled = speeds[12:]
    assert min(settled) == pytest.approx(60, rel=2e-3)
    assert max(settled) == pytest.approx(60, rel=2e-3)


@pytest.mark.parametrize("rate", [120, 144, 240])
def test_without_the_lines_it_goes_n_60ths_as_far(rate: float) -> None:
    far, t, _, _ = throw(SHELL, RED, rate, 5.0, patched=False)
    assert far / (60 * t) == pytest.approx(rate / 60, rel=1e-3)


@pytest.mark.parametrize("site", [0x355EAC, 0x4D8D80])
def test_only_a_shells_update_waits_for_a_60_hz_frame(site: int) -> None:
    c = Cpu()
    for frames, steps in ((1, 3), (0, 3), (0, 0), (1, 0)):
        page(c, 120, frames, 0)
        c.m[ITEM + 0x6C] = steps
        for shell in (GREEN, COIN, RED, BLUE):
            assert due(c, shell, site) == bool(frames or steps == 0)
        for other in (BANANA, 0x5BAEC0, 0x89CF50, 0x4999C0, 0xA8AC70):
            assert due(c, other, site)


@pytest.mark.parametrize("rate", [58, 60, 90, 120, 144, 240, None])
@pytest.mark.parametrize(("reply", "expected"), [(11, (180, 1)), (359, (473, 1)), (None, (362, 4))])
def test_boo_attempts_the_handoff_once_on_the_same_step(
    rate: float | None, reply: int | None, expected: tuple[int, int]
) -> None:
    """Model an early reply, the last step before timeout, or no reply. Handoff is at age 0 of phase 5."""
    c = Cpu()
    c.m[ITEM + 0x520], c.m[ITEM + 0x524] = 0x1234, 0x70
    c.m[ITEM + 0x6C] = total = age = pending = 0
    phase, item = 1, 0
    attempts = []
    for hz, ticks, part in images(rate):
        steps = max(1, ticks)
        page(c, hz * steps, int(ticks > 0), part, steps)
        for _ in range(steps):
            state_age = c.m[ITEM + 0x6C]
            if state_age == reply:
                item = 1  # a reply can arrive between ticks
            c.m[ITEM + 0x514], c.m[ITEM + 0x518], c.m[ITEM + 0x51C] = phase, pending, age
            c.run(0xE2D360, {0: ITEM})
            if c.x[8]:
                assert c.x[8] == 0x7000001234
                c.run(0xE2D398, {8: total})
                total = c.x[8]
                c.run(0xE2D3A0)
                if c.x[8]:
                    phase, pending, age = c.x[8], 0, 0
                    c.m[ITEM + 0x51C] = 0
                if phase == 2:
                    if total > 360:
                        item, pending = 4, 4  # FailedItemType
                    elif item:
                        pending = 3
                elif phase == 3:
                    c.run(0x20F6684)
                    if 110 < c.x[8] < 1 << 31:  # signed, example clip length
                        pending = 4
                elif phase == 4 and total >= 180:
                    pending = 5
                elif phase == 5:
                    c.run(0xE2D430)
                    if c.x[20] == 0:
                        attempts.append((state_age, item))
                c.run(0xE2D46C, {8: age})
                age = c.x[8]
            if phase == 1 and age >= 10:  # attachment update at d85b94
                pending = 2
            c.m[ITEM + 0x6C] += int(ticks > 0 or state_age == 0)
            assert total == c.m[ITEM + 0x6C]
        if total > 480:
            break
    assert attempts == [expected]


def test_boo_keeps_the_kart_follow_path_available_between_ticks() -> None:
    c = Cpu()
    c.m[ITEM + 0x520], c.m[ITEM + 0x524] = 0x1234, 0x70
    for tick, state_age in ((0, 0), (0, 10), (1, 10)):
        page(c, 120, tick, 0)
        c.m[ITEM + 0x6C] = state_age
        step = bool(tick or not state_age)
        for phase in range(1, 7):
            pending = phase + 1 if phase < 6 else 0
            for age in (0, 3, 107):
                c.m[ITEM + 0x514], c.m[ITEM + 0x518], c.m[ITEM + 0x51C] = phase, pending, age
                c.run(0xE2D360, {0: ITEM})
                assert bool(c.x[8]) == (step or (age > 0 and phase in (3, 5, 6)))
                c.run(0xE2D3A0)
                assert c.x[8] == (pending if step else 0)
                for site, reg in ((0x20F6684, 8), (0x20F6960, 9), (0xE2D430, 20), (0xE2D44C, 8), (0xE2E37C, 19)):
                    c.run(site, {19: ITEM})
                    assert c.x[reg] == (age if step else age | 1 << 31)
        for site, offset, reg in ((0x20F6D34, 0x468, 8), (0xE2D788, 0x468, 8), (0xE2E31C, 0x328, 1)):
            c.m[VT + offset], c.m[VT + offset + 4] = 0x1234, 0x70
            c.run(site, {0: ITEM, 8: VT})
            assert c.x[reg] == BASE + (0x1234 if step else NOTHING)


BOMB = [
    (0x89D19C, 0x89DC10),
    (0x89D7B0, 0x20DB9E0),
    (0x89D7F4, 0x20DB480),
    (0x89D808, 0x20DBAC0),
    (0x20DBEE8, 0x89DC10),
    (0x20DC0D8, 0x20DB9E0),
    (0x20DC110, 0x20DBAC0),
    (0x20DC17C, 0x20DB480),
]


@pytest.mark.parametrize(("site", "function"), BOMB)
def test_a_bob_ombs_phase_runs_once_per_step_it_counts(site: int, function: int) -> None:
    """The count +0x52c leaves 0 on the first image (tick0), and each later value has one image with a 60 Hz frame."""
    c = Cpu()
    c.m[ITEM + 0x52C] = count = 0
    ran = []
    for (n, frames, part), _ in zip(images(144), range(144), strict=False):
        page(c, n, frames, part)
        if called(c, site, function):
            ran.append(count)
        count += frames or count == 0
        c.m[ITEM + 0x52C] = count
    assert ran == list(range(len(ran)))
    assert abs(len(ran) - 60) <= 1


@pytest.mark.parametrize(
    ("reg", "field", "lines"),
    [
        (19, 0x57C, {0x499F2C: 0x578, 0x499F34: 0x57C, 0x499F3C: 0x574}),
        (20, 0x528, {0xA56FA0: 0x524, 0xA56FA8: 0x528, 0xA56FB0: 0x520}),
    ],
)
def test_a_phase_stands_still_between_two_60_hz_frames(reg: int, field: int, lines: dict[int, int]) -> None:
    """The next phase reads 0 (none), the count not 0 (no entry), the phase itself one that neither has a step for."""
    pending, count, phase = lines
    c = Cpu()
    for value in (0, 1, 2, 3, 4, 5):
        for off in lines.values():
            c.m[ITEM + off] = value
        c.m[ITEM + 0x6C] = 7
        page(c, 120, 1, 0)
        assert [c.run(s, {reg: ITEM}) or c.x[8] for s in lines] == [value] * 3
        page(c, 120, 0, 0.5)
        assert not c.run(pending, {reg: ITEM}) and c.x[8] == 0
        assert not c.run(count, {reg: ITEM}) and c.x[8] != 0
        assert not c.run(phase, {reg: ITEM}) and (c.x[8] == 0 if reg == 19 else c.x[8] > 5)
        c.run(0x49A038 if field == 0x57C else 0xA5750C, {reg: ITEM, 8: value})
        assert c.x[8] == value


@pytest.mark.parametrize("site", [0x5BC368, 0x89D648, 0xA8B804, 0x20DBF3C, 0x20F547C])
def test_gravity_pushes_a_free_body_by_the_images_step(site: int) -> None:
    """impulse = mass * acceleration / 60, given anew in each image: / N."""
    c = Cpu()
    page(c, 144, 0, 0)
    c.run(site)
    assert struct.unpack("<f", struct.pack("<I", c.x[8]))[0] == 144
