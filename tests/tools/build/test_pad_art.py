"""tools/build/pad_art.py draws the HDrumble page's controllers from tools/build/pad_*.svg: every picture the page asks for
is there in its size, a lit part is only the pixels it changes, and build.py makes the file before hdrumble_page.cpp needs it.

Usage: uv run pytest tests/tools/build/test_pad_art.py
"""

from __future__ import annotations

import inspect
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/build"))

import build  # noqa: E402
import pad_art  # noqa: E402


@pytest.fixture(scope="module")
def pictures() -> dict[str, np.ndarray]:
    return pad_art.pictures()


def test_every_picture_of_the_page(pictures: dict[str, np.ndarray]) -> None:
    parts = {"ds": ["grips", "triggers", "speaker"], "xb": ["grips", "triggers"], "sw": ["grips"]}
    large = [f"{pad}_{p}" for pad, lit in parts.items() for p in ["base", *lit]]
    assert {n: p.shape for n, p in pictures.items()} == {n: (480, 690, 4) for n in large} | {f"{p}_icon": (128, 184, 4) for p in parts}


def test_a_part_is_only_what_it_lights(pictures: dict[str, np.ndarray]) -> None:
    def rows(name: str) -> tuple[int, int]:
        used = np.flatnonzero(pictures[name][..., 3].any(1))
        return int(used[0]), int(used[-1])

    assert rows("ds_triggers")[1] < 120 < rows("ds_speaker")[0] < rows("ds_speaker")[1] < 260 <= rows("ds_grips")[1]
    assert not pictures["ds_grips"][:, 300:390].any()   # nothing between the two grips
    base = pictures["ds_base"]
    assert tuple(base[0, 0]) == (0, 0, 0, 0) and base[300, 60, 3] == 255


def test_build_makes_it_before_the_page(tmp_path: Path) -> None:
    body = inspect.getsource(build.ninja_file)
    assert "tools/build/pad_art.py" in body and 'Path("ui/menu/hdrumble_page.cpp")' in body
    tracked = subprocess.run(["git", "-C", str(ROOT), "ls-files", "*hd_pad_art.inc"], capture_output=True, text=True, check=False)
    assert not tracked.stdout.strip()   # generated: never committed
