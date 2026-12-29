"""tools/imagen/pieces.py: a small fault is found where it is, though the frame's mean error hardly moves; dircmp.py orders
two folders of frames by it, so that a frame with one broken square comes before one a shade darker all over.

Usage: uv run --with pillow pytest tests/tools/imagen/test_pieces.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

TOOLS = Path(__file__).resolve().parents[3] / "tools/imagen"
sys.path.insert(0, str(TOOLS))
from pieces import worst_piece  # noqa: E402


def test_the_worst_square_and_where() -> None:
    a = np.zeros((360, 640, 3))
    b = a.copy()
    b[100:120, 300:320] = 1
    piece, box = worst_piece(a, b)
    assert piece == pytest.approx(1) and box == (300, 100, 20, 20)
    assert np.abs(a - b).mean() < 0.002
    assert worst_piece(a, a)[0] == 0
    assert worst_piece(a[:7, :5], b[:7, :5])[0] == 0  # smaller than the grid


def test_folders_are_ordered_by_the_worst_piece(tmp_path: Path) -> None:
    Image = pytest.importorskip("PIL.Image")
    for d in ("ours", "ref"):
        (tmp_path / d).mkdir()
    grey = Image.new("RGB", (640, 360), (100, 100, 100))
    for n in ("leaf.png", "darker.png"):
        grey.save(tmp_path / "ref" / n)
    Image.new("RGB", (640, 360), (90, 90, 90)).save(tmp_path / "ours/darker.png")
    leaf = grey.copy()
    leaf.paste((255, 0, 0), (300, 100, 320, 120))
    leaf.save(tmp_path / "ours/leaf.png")
    cmd = [sys.executable, str(TOOLS / "dircmp.py"), str(tmp_path / "ours"), str(tmp_path / "ref")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "worst by their piece: leaf.png" in r.stdout
