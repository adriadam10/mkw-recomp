"""tools/imagen/sheet.py puts any pictures on one sheet, each with its name, cut and scaled as asked.

Usage: uv run --with pillow pytest tests/tools/imagen/test_sheet.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import toolmod

Image = pytest.importorskip("PIL.Image")
sheet_py = toolmod.load(Path(__file__).resolve().parents[3] / "tools/imagen/sheet.py")


def test_two_pictures_side_by_side_cut_and_scaled(tmp_path: Path) -> None:
    files = [tmp_path / "a/x.png", tmp_path / "b/x.png"]
    for f, colour in zip(files, ("red", "blue")):
        f.parent.mkdir()
        im = Image.new("RGB", (200, 100), "black")
        im.paste(colour, (100, 0, 200, 100))
        im.save(f)
    names = sheet_py.labels(files)
    assert names == ["a/x.png", "b/x.png"] and sheet_py.labels(files[:1]) == ["x.png"]
    out = sheet_py.sheet(list(zip(names, files)), cols=2, width=50, crop=(100, 100, 100, 0))
    assert out.size == (100, 50 + sheet_py.LABEL)
    assert out.getpixel((25, 40)) == (255, 0, 0) and out.getpixel((75, 40)) == (0, 0, 255)
