"""tools/imagen/pops.py: a thing missing for one frame is found, thumbnails a second apart are not taken for neighbours
(four false pops in 50 frames on a pruned dump), and --ab counts each block's by the run's own `ab` column.

Usage: uv run --with pillow pytest tests/tools/imagen/test_pops.py
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import numpy as np
import pytest

Image = pytest.importorskip("PIL.Image")
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/imagen"))
from pops import ab_blocks, events  # noqa: E402


def dump(d: Path, frames: range, gone: int) -> Path:
    """A still sky with a tree of 40x50 pixels, missing in frame `gone`."""
    for f in frames:
        px = np.full((180, 320, 3), (90, 140, 230), np.uint8)
        if f != gone:
            px[60:110, 100:140] = (190, 50, 60)
        Image.fromarray(px).save(d / f"f{f:06d}.png")
    return d


def test_a_tree_missing_for_a_frame(tmp_path: Path) -> None:
    judged, found = events(dump(tmp_path, range(100, 110), 105), 12)
    assert [f for f, _ in found] == [105]
    assert judged == set(range(102, 108))


def test_thumbnails_a_second_apart_are_not_neighbours(tmp_path: Path) -> None:
    assert events(dump(tmp_path, range(60, 660, 60), 300), 12) == (set(), [])


def test_ab_counts_by_the_runs_own_column(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    judged, found = events(dump(tmp_path, range(100, 110), 105), 12)
    tsv = tmp_path / "frames.tsv"
    rows = "".join(f"{f}\t{int(f >= 104)}\t{int(f >= 104)}\n" for f in range(100, 110))
    tsv.write_text("frame\tab\tab_block\n" + rows)
    ab_blocks(argparse.Namespace(ab=tsv), [judged], [(tmp_path, f) for f, _ in found])
    assert capsys.readouterr().out == "B (on): 1 pops in 4 race frames [105]\nA (off): 0 pops in 2 race frames []\n"
