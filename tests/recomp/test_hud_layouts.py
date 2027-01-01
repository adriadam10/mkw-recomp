"""recomp/hud_layouts.py reads a layout: the pane tree, and with `places` where each pane stands on its parent.

Usage: uv run pytest tests/recomp/test_hud_layouts.py
"""

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
import hud_layouts  # noqa: E402


def section(magic: bytes, body: bytes = b"") -> bytes:
    return struct.pack("<4sI", magic, 8 + len(body)) + body


def pane(kind: bytes, name: str, place: tuple[float, float], size: tuple[float, float],
         scale: tuple[float, float] = (1, 1), origin: int = 0, rest: bytes = b"") -> bytes:  # fmt: skip
    head = struct.pack("<BBBB24s8x", 1, origin, 255, 0, name.encode())
    return section(kind, head + struct.pack("<3f3f2f2f", *place, 0, 0, 0, 0, *scale, *size) + rest)


def layout() -> bytes:
    part = struct.pack("<Iff", 1, 1, 1) + bytes(40) + b"Button_00\0\0\0"  # one property before the part's name
    parts = [section(b"lyt1", struct.pack("<I2f", 0, 1920, 1080)), pane(b"pan1", "RootPane", (0, 0), (1920, 1080)),
             section(b"pas1"), pane(b"pic1", "P_Belt_00", (960, -4.5), (300, 140), (0.5, 2), origin=2 | 1 << 2),
             pane(b"prt1", "L_Btn_00", (0, 8), (30, 40), rest=part), section(b"pae1")]  # fmt: skip
    head = struct.pack("<4sHH", b"FLYT", 0xFEFF, 0x14) + bytes(8) + struct.pack("<HH", len(parts), 0)
    return head + b"".join(parts)


def test_the_tree_is_names_only() -> None:
    size, lines = hud_layouts.bflyt_tree(layout())
    assert size == (1920, 1080)
    assert lines == ["pan RootPane <>", "  pic P_Belt_00 <RootPane>", "  prt L_Btn_00 <RootPane> part=Button_00"]


def test_places_say_where_each_pane_stands() -> None:
    assert hud_layouts.bflyt_tree(layout(), places=True)[1] == [
        "pan RootPane <> at 0,0 size 1920x1080",
        "  pic P_Belt_00 <RootPane> at 960,-4.5 size 300x140 scale 0.5,2 from its right top",
        "  prt L_Btn_00 <RootPane> part=Button_00 at 0,8 size 30x40",
    ]
