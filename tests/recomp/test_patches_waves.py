"""The water's waves (the rings and wakes of the karts) run as far in a second at every frame rate.

They are a 256x256 compute pass that the game dispatches once per step of the image, so above 60 fps once per image. Two
lines by hand in recomp/patches-mkw-190.txt (main+0x4335a0, which fills the pass's uniforms on each image) give it the
image's step. The lines are run word by word here, and the pass's formulas in one dimension with what they leave.

Usage: uv run pytest tests/recomp/test_patches_waves.py
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LINES = (ROOT / "recomp/patches-mkw-190.txt").read_text(encoding="utf-8")


def frun(site: str, hz: int, memory: dict[int, float]) -> dict[int, float]:
    """Run a line with the given memory relative to x8 and return the float registers."""
    found = re.search(rf"^site logichz main {site} [0-9a-f]{{8}} (.+?) +#", LINES, re.M)
    assert found, site
    s: dict[int, float] = {}
    page = False
    for word in found[1].split():
        if word == "@page:x16":
            page = True
            continue
        w = int(word, 16)
        d, n, m = w & 31, w >> 5 & 31, w >> 16 & 31
        if page and w & 0xFFFFFFE0 == 0xBD400A00:  # ldr sD, [x16, #8] loads LogicData.step2
            s[d] = 2 / hz
        elif w >> 22 == 0x2F5 and n == 8:  # ldr sD, [x8, #offset]
            s[d] = memory[(w >> 10 & 0xFFF) * 4]
        elif w >> 22 == 0x2F4 and n == 8:  # str sD, [x8, #offset]
            memory[(w >> 10 & 0xFFF) * 4] = s[d]
        elif w & 0xFFFE1FE0 == 0x1E261000:  # fmov, #16.0 to #31.0
            s[d] = 16.0 + (w >> 13 & 15)
        elif w & 0xFFE0FC00 == 0x1E200800:  # fmul
            s[d] = s[n] * s[m]
        else:
            raise AssertionError(f"{site}: {w:08x}")
    return s


def uniforms(hz: int, scale: float = 1.0) -> tuple[float, float]:
    regs = frun("43370c", hz, {0x158: scale})
    loss: dict[int, float] = {}
    frun("4337b0", hz, loss)
    assert loss.keys() == {0}
    return regs[8], loss[0]


def water(rate: int, scale: float, loss: float, seconds: int = 1) -> list[float]:
    height, speed = [0.0] * 81, [0.0] * 81
    for i in range(rate * seconds):
        push = 1.0 if i * 3 < rate else 0.0  # a third of a second
        near = [height[k - 1] + height[(k + 1) % 81] - 2 * height[k] for k in range(81)]
        for k in range(81):
            add = 0.6 * scale * near[k] + (push * min(1.0, scale) if k == 40 else 0.0)
            speed[k] = (speed[k] + add) * (1 - loss / 60)
            height[k] = (height[k] + speed[k] * scale / 60) * (1 - 0.9 / 60 * scale)
    return height


@pytest.mark.parametrize("hz", [60, 90, 120, 144, 240, 480])
def test_the_waves_of_the_water_run_as_far_at_every_rate(hz: int) -> None:
    assert uniforms(hz, 0.75) == pytest.approx((0.75 * 60 / hz, 0.9 * 60 / hz))
    console = water(60, 1.0, 0.9)
    assert water(hz, *uniforms(hz)) == pytest.approx(console, abs=0.02 * max(map(abs, console)))


def test_the_crest_reaches_the_same_cell_after_two_seconds_at_120_hz() -> None:
    console = water(60, 1.0, 0.9, seconds=2)
    before = water(120, 1.0, 0.9, seconds=2)
    after = water(120, *uniforms(120), seconds=2)
    assert [abs(h.index(max(h)) - 40) for h in (console, before, after)] == [8, 18, 8]
    assert after == pytest.approx(console, abs=0.02 * max(map(abs, console)))
