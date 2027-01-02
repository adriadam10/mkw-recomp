"""The pieces of tools/shaders/extract.py that carry a program's data beyond its code, over model control sections and
code blobs, and the SARC reader the resolution overlay shares:

- constants: a program's own constant bank c[1] (size and offset at control +0x3C) from its untrimmed blob, where a
  BRX's jump table lives (e3f3b995, #36: one switch case per instruction without it); none when absent or past the
  blob's end.
- mesh_primitive_header: a mesh program (control +0x56 = 7) keeps the passthrough GS header of its per-primitive
  outputs at the offset in control +0x64 (3ae8d80e, #1064); other programs have none.
- sarc_members: the members of a SARC by name.

extract.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/shaders/test_extract.py
"""

from __future__ import annotations

from pathlib import Path
import struct

import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/shaders/extract.py"
extract = toolmod.load(SOURCE)


def control(**words: tuple[str, int, int]) -> bytes:
    ctl = bytearray(extract.CONTROL_SIZE)
    for fmt, at, value in words.values():
        struct.pack_into(fmt, ctl, at, value)
    return bytes(ctl)


BLOB = bytes(range(256)) * 4


def test_constants_come_from_the_untrimmed_blob() -> None:
    ctl = control(size=("<I", 0x3C, 16), off=("<I", 0x40, 0x300))
    assert extract.constants(ctl, BLOB) == BLOB[0x300:0x310]  # e3f3b995
    assert extract.constants(control(), BLOB) == b""
    past = control(size=("<I", 0x3C, 0x200), off=("<I", 0x40, 0x300))
    assert extract.constants(past, BLOB) == b""


def test_a_mesh_program_keeps_its_primitive_header() -> None:
    mesh = control(kind=("<B", 0x56, 7), off=("<I", 0x64, 0x100))
    assert extract.mesh_primitive_header(mesh, BLOB) == BLOB[0x100 : 0x100 + extract.SPH_SIZE]  # #1064
    other = control(kind=("<B", 0x56, 1), off=("<I", 0x64, 0x100))
    assert extract.mesh_primitive_header(other, BLOB) == b""
    past = control(kind=("<B", 0x56, 7), off=("<I", 0x64, len(BLOB) - 0x10))
    assert extract.mesh_primitive_header(past, BLOB) == b""


def test_sarc_members_by_name() -> None:
    names = [b"a/one.bin\0\0\0", b"two\0"]
    datas = [b"first", b"second!"]
    sfnt = b"SFNT" + struct.pack("<HH", 8, 0) + b"".join(names)
    nodes, lo, name_at = b"", 0, 0
    for n, d in zip(names, datas, strict=True):
        nodes += struct.pack("<4I", 0, 0x01000000 | name_at // 4, lo, lo + len(d))
        lo += len(d)
        name_at += len(n)
    sfat = b"SFAT" + struct.pack("<HHI", 12, len(datas), 0x65) + nodes
    start = 0x14 + len(sfat) + len(sfnt)
    head = b"SARC" + struct.pack("<HHIIHH", 0x14, 0xFEFF, start + lo, start, 0x100, 0)
    sarc = head + sfat + sfnt + b"".join(datas)
    assert extract.sarc_members(sarc) == {"a/one.bin": b"first", "two": b"second!"}
