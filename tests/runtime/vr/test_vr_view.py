"""The head's place in the game's world (runtime/vr/vr_view.c, the whole file):

- a head at rest looks where the game's view goes, level: its tilt and roll are left out, its eye is not
- the head's turn, nod and lean turn the view the way the player's do, whichever way the game looks
- the head's steps move the eye along the player's own right, up and forward, times the world's scale
- between the flat screen and the view around the player it is dark for a quarter of a second, but not before the first of
  them, and nothing to show for a moment is no change
- the field that covers both eyes is the widest side's, as each eye's field is wider outwards
- a picture's head is told by the camera it was drawn with (either of the two views asked for in a frame), not by a number:
  the closest view, the latest of equal ones, and none for a camera of the game's own, however near (1.8.0, 26/12/2026: it
  goes to the race's from 0.2 off; told by the number, 424 of 435 pictures had another than their simulation)
- a headset's lines per eye become the Resolution setting's nearest below them, never under 720 nor over 2880

Usage: uv run pytest tests/runtime/vr/test_vr_view.py
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/vr/vr_view.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include "view.inc"
int main(int argc, char **argv) {
    float a[20];
    for (int i = 1; i < argc; i++) a[i - 1] = (float)atof(argv[i]);
    if (argc == 18) {   // pos(3) rot(4) scale packet(9)
        VrPose p = {{a[0], a[1], a[2]}, {a[3], a[4], a[5], a[6]}};
        vr_view_packet(&p, a[7], a + 8);
        for (int i = 8; i < 17; i++) printf("%.5f ", a[i]);
    } else if (argc == 17) {   // kind and milliseconds, eight times
        VrDark d = {0};
        for (int i = 0; i < 16; i += 2) printf("%d ", vr_view_shows(&d, (int)a[i], (uint64_t)a[i + 1] * 1000000 + 1));
    } else if (argc == 5) {   // the camera's eye x and look angle; how far ahead the second views are; views asked
        VrGiven g[4] = {0};
        for (int i = 0; i < 3; i++) {   // heads 1 to 3 on a kart going 0.5 a frame; the last two views are equal
            float at = 10 + 0.5f * (i < 2 ? i : 1), pk[9] = {at, 2, 3, at, 2, 11, 0, 1, 0};
            for (int k = 0; k < (int)a[3]; k++) vr_view_given(&g[i + 1], pk), pk[0] += a[2], pk[3] += a[2];
            g[i + 1].at = 7 + (uint64_t)i;
        }
        float off, eye[3] = {a[0], 2, 3}, look[3] = {sinf(a[1]), 0, cosf(a[1])};
        printf("%d", vr_view_drawn(g, 4, eye, look, &off));
    } else if (argc == 2) printf("%d", vr_view_lines((uint32_t)a[0]));
    else {
        const float f[2][4] = {{a[0], a[1], a[2], a[3]}, {a[4], a[5], a[6], a[7]}};
        float w, h;
        vr_view_cover(f, &w, &h);
        printf("%.5f %.5f", w, h);
    }
    return 0;
}
"""

REST = (0.0, 0.0, 0.0, 1.0)


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = SOURCE.read_text(encoding="utf-8")
    flags = ("-std=gnu11", f"-I{SOURCE.parent}")
    return srccut.build(tmp_path_factory.mktemp("vr_view"), HARNESS, {"view.inc": cut}, flags=flags)


def turn(axis: str, degrees: float) -> tuple[float, ...]:
    h = math.radians(degrees) / 2
    return tuple(math.sin(h) if a == axis else 0.0 for a in "xyz") + (math.cos(h),)


def view(
    exe: Path,
    look: tuple[float, ...],
    rot: tuple[float, ...] = REST,
    pos: tuple[float, ...] = (0, 0, 0),
    scale: float = 1,
    up: tuple[float, ...] = (0, 1, 0),
) -> tuple[list[float], list[float], list[float]]:
    """The eye, the unit look and the up of a view from (10, 20, 30) towards look."""
    eye = (10, 20, 30)
    at = [e + d for e, d in zip(eye, look, strict=True)]
    r = srccut.run(exe, *(f"{v:.7f}" for v in (*pos, *rot, scale, *eye, *at, *up)))
    v = [float(x) for x in r.stdout.split()]
    d = [v[3 + i] - v[i] for i in range(3)]
    n = math.sqrt(sum(x * x for x in d))
    return [v[i] - eye[i] for i in range(3)], [x / n for x in d], v[6:]


def near(a: list[float], b: tuple[float, ...]) -> bool:
    return all(abs(x - y) < 2e-4 for x, y in zip(a, b, strict=True))


def test_at_rest_level(exe: Path) -> None:
    eye, look, up = view(exe, (0, -3, 4), up=(0.5, 0.7, 0.5))
    assert near(eye, (0, 0, 0)) and near(look, (0, 0, 1)) and near(up, (0, 1, 0))


@pytest.mark.parametrize(("look", "right"), [((0, 0, -5), (1, 0, 0)), ((0, -1, 5), (-1, 0, 0)), ((5, 0, 0), (0, 0, 1))])
def test_turns_and_steps(exe: Path, look: tuple[float, ...], right: tuple[float, ...]) -> None:
    ahead = tuple(x / 5 if i != 1 else 0.0 for i, x in enumerate(look))
    assert near(view(exe, look, turn("y", -90))[1], right)  # the head to its right
    assert near(view(exe, look, turn("y", 90))[1], tuple(-x for x in right))
    assert near(view(exe, look, turn("x", 90))[1], (0, 1, 0))  # up to the sky, its top backwards
    assert near(view(exe, look, turn("x", 90))[2], tuple(-x for x in ahead))
    assert near(view(exe, look, turn("z", -90))[2], right)  # leaning to the right shoulder, looking the same way
    assert near(view(exe, look, turn("z", -90))[1], ahead)
    assert near(view(exe, look, pos=(0.5, 0, 0), scale=2)[0], right)
    assert near(view(exe, look, pos=(0, 0.25, -1))[0], tuple(a + (0.25 if i == 1 else 0) for i, a in enumerate(ahead)))


def test_straight_down(exe: Path) -> None:
    assert near(view(exe, (0, -5, 0), up=(1, 0, 0))[1], (1, 0, 0))
    assert near(view(exe, (0, 5, 0), up=(-1, 0, 0))[1], (1, 0, 0))


def test_dark_between_the_screen_and_the_race(exe: Path) -> None:
    steps = [(1, 0), (1, 10), (2, 20), (0, 100), (2, 200), (2, 280), (1, 300), (1, 560)]
    out = srccut.run(exe, *(str(x) for s in steps for x in s)).stdout.split()
    assert out == ["1", "1", "0", "1", "0", "1", "0", "1"]


def test_covers_both_eyes(exe: Path) -> None:
    a = [math.radians(x) for x in (-52, 42, 48, -50, -42, 52, 48, -50)]
    w, h = (float(x) for x in srccut.run(exe, *(f"{x:.7f}" for x in a)).stdout.split())
    assert abs(w - math.tan(math.radians(52))) < 1e-4 and abs(h - math.tan(math.radians(50))) < 1e-4


@pytest.mark.parametrize(
    ("asked", "lines"), [(0, 0), (600, 720), (1200, 1080), (2208, 2160), (2160, 2160), (4100, 2880)]
)
def test_lines_for_a_headset(exe: Path, asked: int, lines: int) -> None:
    assert srccut.run(exe, str(asked)).stdout == str(lines)


@pytest.mark.parametrize(
    ("eye", "turned", "ahead", "asked", "head"),
    [
        (10, 0, 0, 1, 1),  # an earlier frame's, although two heads were given since
        (10.004, 0.004, 0, 1, 1),
        (10.5, 0, 0, 1, 3),  # two alike (the kart stands still): the latest
        (14.5, 0, 4, 2, 3),  # the second view of a frame
        (10.5, 0.5, 0, 1, -1),  # there, but looking elsewhere
        (10.2, 0, 0, 1, -1),  # the game's own camera, on its way to the race's
    ],
)
def test_head_told_by_the_camera(exe: Path, eye: float, turned: float, ahead: float, asked: int, head: int) -> None:
    assert srccut.run(exe, *(str(x) for x in (eye, turned, ahead, asked))).stdout == str(head)
