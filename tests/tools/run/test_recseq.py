"""tools/run/recseq.py, the repetition census of MKW_REC_DUMP's big submits, over dumps written here in its format
(MKWSEQ1, the op names, then SUB1 records of {u32 op, u32 size, payload}):

- an op is the same exactly, or in shape when the fields --data names (a BIND_UBO's address...) are left out; a dump
  of another format is refused.
- ops unique in both submits anchor the alignment (the longest run in order); between two anchors ops are compared
  one for one when both gaps are as long, else they count as added or dropped (-1).
- a segment of --seg draws is clean when all its ops are the same; with --struct a pass, barrier or copy op ends the
  segment and is in none.
- --keyed cuts segments every --seg draws, or with --cdc by content between a quarter and four times that, and finds
  a segment when an earlier frame made the same one.

recseq.py is loaded from its file (SOURCE), so a copy with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/run/test_recseq.py
"""

from __future__ import annotations

from pathlib import Path
import struct
import sys
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/run/recseq.py"

NAMES = ["END", "BEGIN", "DRAW", "BIND_UBO", "SET_RT", "BIND_TEX"]
END, BEGIN, DRAW, UBO, RT, TEX = range(6)


def op(kind: int, payload: bytes = b"") -> bytes:
    payload += bytes(-len(payload) % 8)
    return struct.pack("<II", kind, 8 + len(payload)) + payload


def ubo(addr: int, size: int = 256) -> bytes:
    return op(UBO, struct.pack("<iiQQ", 0, 0, addr, size))


def draw(n: int) -> bytes:
    return op(DRAW, struct.pack("<ii", n, 0))


def dump(path: Path, subs: list[bytes], header: bytes = b"MKWSEQ1\n") -> str:
    b = header + struct.pack("<I", len(NAMES))
    for n in NAMES:
        b += bytes([len(n)]) + n.encode()
    for i, ops in enumerate(subs):
        b += b"SUB1" + struct.pack("<QI", i + 1, len(ops)) + ops
    path.write_bytes(b)
    return str(path)


@pytest.fixture
def tool() -> ModuleType:
    return toolmod.load(SOURCE)


def frame(addrs: list[int], draws: int = 3) -> bytes:
    """A pass, then per address a UBO bind and `draws` draws."""
    return op(BEGIN) + op(RT, bytes(72)) + b"".join(ubo(a) + b"".join(draw(i) for i in range(draws)) for a in addrs) + op(END)


def test_shape_leaves_out_the_named_fields(tool: ModuleType, tmp_path: Path) -> None:
    names, subs = tool.read(dump(tmp_path / "d", [ubo(0x1000), ubo(0x2000), ubo(0x2000, 512)]), ["ubo"])
    a, b, c = subs
    assert names == NAMES and [s.number for s in subs] == [1, 2, 3]
    assert a.exact != b.exact and a.shape == b.shape  # only the address differs
    assert b.shape != c.shape  # the size is not left out
    _, raw = tool.read(dump(tmp_path / "d", [ubo(0x1000), ubo(0x2000)]), [])
    assert raw[0].shape != raw[1].shape


def test_another_format_is_refused(tool: ModuleType, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        tool.read(dump(tmp_path / "d", [], header=b"MKWSEQ0\n"), [])


def test_anchors_are_the_longest_run_in_order(tool: ModuleType) -> None:
    # 1..6 unique in both; 9 twice in a, once in b: not an anchor; in b 5 and 6 moved before 2
    a = [1, 2, 3, 9, 4, 9, 5, 6]
    b = [1, 5, 6, 2, 3, 9, 4]
    assert tool.anchors(a, b) == [(0, 0), (1, 3), (2, 4), (4, 6)]


def test_same_exact_shape_and_gaps(tool: ModuleType, tmp_path: Path) -> None:
    base = frame([0x1000, 0x2000])
    moved = frame([0x1000, 0x3000])  # the second UBO bound elsewhere: the same in shape
    longer = op(BEGIN) + op(RT, bytes(72)) + ubo(0x1000) + draw(0) + draw(9) + draw(1) + draw(2) + op(END)
    _, (b, m, l) = tool.read(dump(tmp_path / "d", [base, moved, longer]), ["ubo"])
    s = tool.same(m, b)
    assert s.count(2) == 1 and s[6] == 2 and set(s) == {1, 2}
    s = tool.same(l, b)
    assert -1 in s  # an added draw between two anchors: a gap of another length


def test_segments_clean_and_struct(tool: ModuleType, tmp_path: Path) -> None:
    _, (b, m) = tool.read(dump(tmp_path / "d", [frame([1, 2, 3, 4]), frame([1, 2, 9, 4])]), [])
    s = tool.same(m, b)
    draws = {DRAW}
    # 12 draws in segments of 3, cut before the draw that would make 4: a bind ends the segment before its draws, so
    # the third bind (the one that differs) dirties the second segment
    assert tool.segments(m, s, 3, draws, {1}) == (4, 3, 9)
    # --struct: BEGIN, SET_RT and END are in no segment; END closes the last one, and the end closes an empty one
    assert tool.segments(m, s, 3, draws, {1}, frozenset({BEGIN, RT, END})) == (5, 4, 9)


def test_struct_ops_dirty_no_segment(tool: ModuleType, tmp_path: Path) -> None:
    other_rt = frame([1, 2, 3, 4]).replace(op(RT, bytes(72)), op(RT, bytes([1]) * 72))
    _, (b, m) = tool.read(dump(tmp_path / "d", [frame([1, 2, 3, 4]), other_rt]), [])
    s = tool.same(m, b)
    assert tool.segments(m, s, 3, {DRAW}, {1}) == (4, 3, 9)  # the pass's target dirties the first segment
    assert tool.segments(m, s, 3, {DRAW}, {1}, frozenset({BEGIN, RT, END})) == (5, 5, 12)  # in none with --struct


def test_keyed_segments_every_seg_draws(tool: ModuleType, tmp_path: Path) -> None:
    _, (a,) = tool.read(dump(tmp_path / "d", [frame([1, 2, 3, 4])]), [])
    cut = tool.keyed_segments(a, 4, {DRAW}, frozenset(), False)
    assert [d for _, d in cut] == [4, 4, 4]


def test_keyed_segments_by_content_stay_in_bounds(tool: ModuleType, tmp_path: Path) -> None:
    _, (a,) = tool.read(dump(tmp_path / "d", [frame(list(range(1, 41)))]), [])  # 120 draws
    cut = tool.keyed_segments(a, 8, {DRAW}, frozenset(), True)
    sizes = [d for _, d in cut]
    assert sum(sizes) == 120 and all(d <= 32 for d in sizes)  # at most four times --seg
    assert all(d >= 2 for d in sizes[:-1])  # at least a quarter, but the last


def test_keyed_finds_a_repeated_frame(tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = dump(tmp_path / "d", [frame([1, 2, 3, 4]), frame([1, 2, 3, 4]), frame([5, 2, 3, 4])])
    sys.argv = ["recseq.py", path, "--keyed", "--base", "1", "--seg", "3", "--data", ""]
    tool.main()
    out = capsys.readouterr().out.splitlines()
    # 2 pairs, 8 segments of 3 draws (the pass opens the first), all found but the one with the new bind
    assert out[-1] == "  segments cut every 3 draws, found in the 1 frame(s) before: 87.5 % of draws (7 of 8 segments, 3.0 draws each)"


def test_keyed_looks_back_every_base_frame(
    tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # the third frame repeats the first, not the second
    path = dump(tmp_path / "d", [frame([1, 2]), frame([7, 8]), frame([1, 2])])
    sys.argv = ["recseq.py", path, "--keyed", "--base", "2", "--seg", "3", "--data", ""]
    tool.main()
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "  segments cut every 3 draws, found in the 2 frame(s) before: 100.0 % of draws (2 of 2 segments, 3.0 draws each)"


def test_report(tool: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = dump(tmp_path / "d", [frame([1, 2]), frame([1, 3])])
    sys.argv = ["recseq.py", path, "--base", "1", "--seg", "4", "--data", "ubo"]
    tool.main()
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "2 big submits, 11 ops each; shape leaves out ['ubo']"
    assert out[3] == "  same in order: exact 90.9 % of ops (100.0 % of draws), in shape 100.0 % (100.0 %)"
    assert out[4] == "  clean segments of 4 draws: exact 33.3 % of draws, in shape 100.0 %"  # the 2nd bind: 1st segment
    assert out[-1] == "  ops not the same in shape, by kind: "
