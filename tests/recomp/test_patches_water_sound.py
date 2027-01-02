"""The ocean and water sound updates alternate on the console's 60 Hz clock.

Run both calls in recomp/patches-mkw-190.txt over the same height samples. A step without a tick
must leave the turn and the last height alone, including when the water falls on that step.

Usage: uv run pytest tests/recomp/test_patches_water_sound.py
"""

import re

import pytest

from srccut import bl_target
from test_patches_items import BASE, BR_X4, NOTHING, PAGE, STACK, TABLE, Cpu, images

CALLS = [(0x671FA8, 0x672160), (0x24735C0, 0x2473600)]


@pytest.mark.parametrize(("site", "dispatch"), CALLS)
@pytest.mark.parametrize("frames", [0, 1])
def test_only_the_dispatch_call_changes(site: int, dispatch: int, frames: int) -> None:
    # The first caller releases its job after the call. The second uses s8 again for two other sounds.
    row = re.search(rf"^site logichz main {site:x} (\w+) ", TABLE.read_text(encoding="utf-8"), re.M)
    assert row and bl_target(site, int(row[1], 16)) == dispatch
    c = Cpu()
    c.x = [0x1000 + i for i in range(31)] + [STACK]
    c.s[0] = c.s[8] = 1 / 60
    c.m[PAGE + 0x14] = frames
    x, s, m = c.x.copy(), c.s.copy(), c.m.copy()
    assert c.run(site) == BR_X4
    assert c.x[4] == BASE + (dispatch if frames else NOTHING)
    assert {i for i in range(32) if c.x[i] != x[i]} <= {4, 16, 17}
    assert c.s == s and c.m == m


def test_no_second_scaling_inside_the_two_jobs() -> None:
    # Keep the ocean timeout, both arms of both counters and their crossing test together.
    # The water job's expf(-1/60 / tau) now also runs just as often as on the console.
    sites = {int(a, 16) for a in re.findall(r"^site logichz main (\w+) ", TABLE.read_text(encoding="utf-8"), re.M)}
    ocean = {0x672FE4, 0x67316C, 0x673170, 0x673188, 0x673190, 0x6731A8, 0x6731B0, 0x6731BC, 0x6731C0, 0x6731D8}
    assert sites.isdisjoint(ocean)
    assert 0x68183C not in sites


@pytest.mark.parametrize(("site", "dispatch"), CALLS)
@pytest.mark.parametrize("rate", [60, 90, 120, 144, 240, None])
@pytest.mark.parametrize("water_first", [False, True])
@pytest.mark.parametrize("steady", [True, False])
def test_ocean_height_crossing_and_water_turns(
    site: int, dispatch: int, rate: int | None, water_first: bool, steady: bool
) -> None:
    c = Cpu()
    # A level surface or 10 rises, 20 falls and 30 quiet samples. At 240 Hz the three intervening
    # heights (-5, 35, -5) and then the tick make a fall, rise, fall, rise even on a level surface.
    heights = [10] * 60 if steady else list(range(21, 31)) + list(range(29, 9, -1)) + [0] * 30
    water, ocean, crossings = [], [], []
    water_turn = water_first
    ticks = quiet = up = down = age = 0
    previous = 0
    for i, (_, frames, _) in enumerate(images(rate)):
        c.m[PAGE + 0x14] = frames
        ticks += frames
        height = heights[(ticks - 1) // 2] if frames else (-5 if i % 2 == 0 else 35)
        assert c.run(site) == BR_X4
        if c.x[4] == BASE + dispatch:
            if water_turn:
                water.append(ticks)
            else:
                ocean.append(ticks)
                quiet = 30 if height else quiet - 1
                if quiet == 0:
                    previous = up = down = age = 0
                else:
                    # The center sample at 0x673158, with the defaults at 0x378d2c4/8.
                    fell = height < previous
                    previous = height
                    up = max(0, up - 1) if fell else min(10, up + 1)
                    down = min(10, down + 1) if fell else max(0, down - 1)
                    age = age + 1 if down > up else 0
                    if age == 10:
                        crossings.append(len(ocean))
            water_turn = not water_turn
        if ticks == 120:
            break
    assert water == list(range(2 - water_first, 121, 2))
    assert ocean == list(range(1 + water_first, 121, 2))
    if steady:
        assert not crossings
        assert (quiet, previous, up, down, age) == (30, 10, 10, 0, 0)
    else:
        assert crossings == [25]  # down > up from fall 6. The tenth such sample is fall 15.
        assert (quiet, previous, up, down, age) == (0, 0, 0, 0, 0)
