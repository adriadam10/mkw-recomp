"""tools/i18n/game_fonts.py: the bfotf wrapping of the game's fonts, which the setup undoes and redoes around the letters
it composes (a wrong key or header gives the game a font it cannot read)."""

import struct
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/i18n"))
import game_fonts  # noqa: E402


def test_round_trip_and_header() -> None:
    font = b"OTTO" + bytes(range(256)) * 3 + b"\x01"
    data = game_fonts.encrypt(font)
    assert data[:4] == game_fonts.MAGIC
    # the font's size, big-endian, XORed with the key as it falls at offset 4
    assert struct.unpack(">I", bytes(a ^ b for a, b in zip(data[4:8], game_fonts.KEY)))[0] == len(font)
    assert game_fonts.decrypt(data) == font


def test_padding_after_the_font_is_ignored() -> None:
    font = b"OTTO" + b"\x55" * 101
    assert game_fonts.decrypt(game_fonts.encrypt(font) + b"\0") == font


def test_truncated_file_stops() -> None:
    with pytest.raises(ValueError):
        game_fonts.decrypt(game_fonts.encrypt(b"OTTO" * 10)[:-1])


def test_a_font_is_composed_once_and_not_measured_whole(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # every glyph measured three times at the save: 78 to 112 s a language, half a second a font without (02/01/2027)
    made = []

    class Font:
        def __init__(self, data, recalcBBoxes: bool) -> None:  # noqa: N803 - fontTools' own
            assert not recalcBBoxes
            made.append(data.read())

        def save(self, buf) -> None:
            buf.write(b"OTTO composed")

    monkeypatch.setattr(game_fonts, "TTFont", Font)
    monkeypatch.setattr(game_fonts, "compose", lambda font, lack: [c for c in lack if c != "?"])
    monkeypatch.setattr(game_fonts, "grow_box", lambda font, letters: None)
    monkeypatch.setattr(game_fonts, "read_font", lambda d, n: game_fonts.zstd.compress(game_fonts.encrypt(b"OTTO " + n.encode())))
    monkeypatch.setattr(game_fonts, "missing", lambda d, text: {"A": text, "B": ""})
    tr = tmp_path / "tr"
    lines = game_fonts.build(tmp_path, "ğă?", tr)
    assert lines == game_fonts.build(tmp_path, "ğă?", tr) and len(lines) == 1  # the second setup composes nothing
    assert made == [b"OTTO A"]
    data = (tr / "Font/A.bfotf.zs").read_bytes()
    assert game_fonts.decrypt(game_fonts.zstd.decompress(data)) == b"OTTO composed"
    assert lines[0].startswith(f"Font/A.bfotf.zs\t{len(data)}\t") and not (tr / "Font/B.bfotf.zs").exists()
    game_fonts.build(tmp_path, "ğăє", tr)  # another letter: again
    assert len(made) == 2


def test_the_box_holds_the_added_letters() -> None:
    top = types.SimpleNamespace(FontBBox=[-10, -20, 100, 90])
    cff = types.SimpleNamespace(cff=types.SimpleNamespace(topDictIndex=[top]))

    class Font(dict):
        def getGlyphSet(self) -> dict:  # noqa: N802 - fontTools' own
            return {"tall": (0, 0, 50, 120.5), "empty": None, "low": (-11.5, -30, 5, 5)}

        def getBestCmap(self) -> dict:  # noqa: N802
            return {ord("t"): "tall", ord("e"): "empty", ord("l"): "low"}

    hhea = types.SimpleNamespace(advanceWidthMax=100, minLeftSideBearing=-10, minRightSideBearing=0, xMaxExtent=100)
    hmtx = types.SimpleNamespace(metrics={"tall": (40, 0), "empty": (130, 0), "low": (10, -11)})
    font = Font({"CFF ": cff, "head": types.SimpleNamespace(), "hhea": hhea, "hmtx": hmtx})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(game_fonts, "bounds", lambda glyphs, name: glyphs[name])
        game_fonts.grow_box(font, ["t", "e", "l"])
    assert top.FontBBox == [-12, -30, 100, 121]
    assert vars(font["head"]) == {"xMin": -12, "yMin": -30, "xMax": 100, "yMax": 121}
    assert vars(hhea) == {"advanceWidthMax": 130, "minLeftSideBearing": -11, "minRightSideBearing": -10, "xMaxExtent": 100}


def test_a_font_without_recipes_is_left_as_it_is(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(game_fonts, "TTFont", lambda data, recalcBBoxes: None)
    monkeypatch.setattr(game_fonts, "grow_box", lambda font, letters: None)
    monkeypatch.setattr(game_fonts, "compose", lambda font, lack: [])
    monkeypatch.setattr(game_fonts, "read_font", lambda d, n: game_fonts.zstd.compress(game_fonts.encrypt(b"OTTO")))
    monkeypatch.setattr(game_fonts, "missing", lambda d, text: {"A": text})
    assert game_fonts.build(tmp_path, "?", tmp_path / "out") == []
    assert game_fonts.build(tmp_path, "?", tmp_path / "out") == [] and not (tmp_path / "out/Font/A.bfotf.zs").exists()
