"""tools/imagen/clip_pops.py: a tree missing for one frame is found in its view though the whole picture moves, and the
movement alone is not taken for one (#1535: two such frames in a clip of 2,194 passed as clean).

Usage: uv run pytest tests/tools/imagen/test_clip_pops.py
"""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/imagen"))
from clip_pops import H, W, pops, view_boxes  # noqa: E402


def ride(n: int, gone: int = -1) -> np.ndarray:
    """A sky with a red tree in each half that goes one cell aside a frame; the left one is missing in frame `gone`."""
    f = np.full((n, H, W, 3), (90, 140, 230), np.uint8)
    for i in range(n):
        for x in (10, 60):
            if i != gone or x == 60:
                f[i, 10:26, x + i : x + i + 14] = (190, 50, 60)
    return f


def test_a_tree_missing_for_a_frame() -> None:
    share, frame, view = max(pops(ride(9, gone=4), 2))
    assert (frame, view) == (4, 1) and share > 10
    assert max(s for s, i, v in pops(ride(9, gone=4), 2) if v == 2) == 0


def test_the_camera_moving_is_not_one() -> None:
    assert max(pops(ride(9), 2))[0] == 0


@pytest.mark.parametrize("views", [1, 2, 4])
def test_each_view_has_its_scenery(views: int) -> None:
    seen = np.zeros((H, W), int)
    for box in view_boxes(views):
        seen[box] += 1
    assert seen.max() == 1 and len(view_boxes(views)) == views
