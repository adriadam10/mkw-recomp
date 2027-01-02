"""The recompiler's driver recomp/gen.py on hand-assembled code and scripted files:

- discover: an ADRP + ADD pair makes a function start at its target, unless an instruction between them writes the
  register first (`adrp x12, P; add x12, x10, x11; add x12, x12, #0x10` is not P + 0x10: #40, a start in the middle
  of a switch that lost three of its four cases).
- setjmp_owners: the functions that call setjmp through the PLT stub of an imported one, or an exported one directly,
  get a host setjmp point so a guest longjmp comes back into them (discussion 193).
- Emitter.function: a loop whose only calls are to game functions keeps its compiler barrier.
- write_if_changed: an unchanged file keeps its mtime; text with a NUL byte is refused before any write; a temporary
  file that reads back differently is written again, and three times fails without leaving it (#434).
- _emit_chunk: a chunk whose text had a NUL byte is built once more from scratch; twice, it is an error.

Usage: uv run pytest tests/recomp/test_gen.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "recomp"))
import emitter  # noqa: E402
import gen  # noqa: E402
import nso  # noqa: E402

NOP, RET = 0xD503201F, 0xD65F03C0


def adrp(rd: int, pages: int = 0) -> int:
    return 0x90000000 | (pages & 3) << 29 | (pages >> 2 & 0x7FFFF) << 5 | rd


def add_imm(rd: int, rn: int, imm: int) -> int:
    return 0x91000000 | imm << 10 | rn << 5 | rd


def add_reg(rd: int, rn: int, rm: int) -> int:
    return 0x8B000000 | rm << 16 | rn << 5 | rd


def bl(at: int, to: int) -> int:
    return 0x94000000 | (to - at) & 0x03FFFFFF


def module(words: list[int], lo: int = 0x10000, syms=(), relocs=()) -> SimpleNamespace:
    w = np.array(words + [NOP] * (32 - len(words)), dtype=np.uint32)
    return SimpleNamespace(
        words=w,
        lo=lo,
        hi=lo + 4 * len(w),
        base=lo,
        seeds=lambda: [lo],
        nso=SimpleNamespace(syms=list(syms), relocs=list(relocs)),
    )


def test_adrp_add_makes_a_function_start() -> None:
    starts, _ = gen.discover(module([adrp(12), NOP, add_imm(12, 12, 0x40), RET]))
    assert starts.tolist() == [0, 0x40 // 4]


def test_a_register_written_between_adrp_and_add_makes_no_start() -> None:
    # #40: the add takes x10 + x11, not the page
    starts, _ = gen.discover(module([adrp(12), add_reg(12, 10, 11), add_imm(12, 12, 0x40), RET]))
    assert starts.tolist() == [0]


def test_another_register_written_between_keeps_the_pair() -> None:
    starts, _ = gen.discover(module([adrp(12), add_reg(9, 10, 11), add_imm(12, 12, 0x40), RET]))
    assert starts.tolist() == [0, 0x40 // 4]


def plt_stub(slot: int) -> list[int]:
    # ADRP x16, page; LDR x17, [x16, #slot]; ADD x16, x16, #slot; BR x17
    return [adrp(16), 0xF9400211 | (slot // 8) << 10, add_imm(16, 16, slot), 0xD61F0220]


def test_callers_of_an_imported_setjmp_through_its_plt_stub() -> None:
    # function 0 calls the stub at word 8 (its GOT slot 0x10 relocated to _setjmp); function 4 calls nothing of it
    words = [NOP, bl(1, 8), RET, NOP, NOP, bl(5, 12), RET, NOP, *plt_stub(0x10)]
    syms = [("", 0, 0, 0, 0), ("_setjmp", 0x12, 0, 0, 0)]
    mod = module(words, syms=syms, relocs=[(0x10, nso.R_AARCH64_JUMP_SLOT, 1, 0)])
    assert emitter.setjmp_owners(mod, np.array([0x10000, 0x10010, 0x10020])) == {0x10000}


def test_callers_of_an_exported_setjmp() -> None:
    words = [NOP, bl(1, 30), RET, NOP, NOP, bl(5, 12), RET]
    mod = module(words, syms=[("setjmp", 0x12, 1, 30 * 4, 0)])
    assert emitter.setjmp_owners(mod, np.array([0x10000, 0x10010])) == {0x10000}


def test_no_setjmp_no_owners() -> None:
    assert emitter.setjmp_owners(module([bl(0, 8), RET]), np.array([0x10000])) == set()


def test_an_unchanged_file_keeps_its_mtime(tmp_path: Path) -> None:
    p = tmp_path / "c.c"
    assert gen.write_if_changed(p, "int x;\n")
    os.utime(p, (1, 1))
    assert not gen.write_if_changed(p, "int x;\n")
    assert p.stat().st_mtime == 1
    assert gen.write_if_changed(p, "int y;\n") and p.read_text() == "int y;\n"


def test_text_with_a_nul_is_refused_before_writing(tmp_path: Path) -> None:
    p = tmp_path / "c.c"
    with pytest.raises(gen.CorruptText):
        gen.write_if_changed(p, "int\0 x;\n")
    assert list(tmp_path.iterdir()) == []


def flaky_reads(monkeypatch: pytest.MonkeyPatch, bad: int) -> None:
    """The first `bad` reads of a temporary file come back with a byte flipped (#434's NUL)."""
    real = Path.read_bytes
    left = [bad]

    def read(self: Path) -> bytes:
        data = real(self)
        if self.name.endswith(".tmp") and left[0]:
            left[0] -= 1
            return b"\0" + data[1:]
        return data

    monkeypatch.setattr(Path, "read_bytes", read)


def test_a_write_that_reads_back_differently_is_written_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    flaky_reads(monkeypatch, 2)
    p = tmp_path / "c.c"
    assert gen.write_if_changed(p, "int x;\n")
    assert p.read_bytes() == b"int x;\n"
    assert capsys.readouterr().err.count("read back differently") == 2


def test_three_bad_writes_fail_and_leave_no_temporary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    flaky_reads(monkeypatch, 3)
    with pytest.raises(OSError, match="written three times"):
        gen.write_if_changed(tmp_path / "c.c", "int x;\n")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(("callee", "barrier"), [(0x10040, True), (0x20000, False)])
def test_a_loop_whose_only_call_is_a_game_function_keeps_its_barrier(callee: int, barrier: bool) -> None:
    # L: bl callee; ldr w0, [x1]; cbnz w0, L; ret. clang may inline a game function (-O2 and a profile, #1412) and then
    # hoist the load another thread changes; a call through rt_dispatch it cannot see into
    from lifter import Lifter

    words = [bl(0, (callee - 0x10000) // 4), 0xB9400020, 0x35000000 | (-2 & 0x7FFFF) << 5, RET]
    mod = module(words)
    lift = Lifter(mod.base).lift
    mod.lift = lambda a: lift(int(words[(a - mod.lo) // 4]), a)
    text = gen.Emitter(mod, {0x10000, 0x10040}).function(0x10000, 0x10010)
    text = text if isinstance(text, str) else "\n".join(map(str, text))
    assert ("goto L_10000" in text) and ('"" ::: "memory"' in text) == barrier


@pytest.mark.parametrize(("nuls", "error"), [(1, False), (2, True)])
def test_a_chunk_with_a_nul_is_built_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, nuls: int, error: bool
) -> None:
    texts = iter(["bad\0\n"] * nuls + ["good\n"])
    emitter = SimpleNamespace(stats={}, unsupported={})
    monkeypatch.setattr(gen, "_emitter", lambda name: emitter)
    monkeypatch.setattr(gen, "chunk_text", lambda name, number, e, fns: next(texts))
    p = tmp_path / "main_0.c"
    r = gen._emit_chunk(("main", 0, str(p), [1, 2]))
    assert (r["error"] is not None) == error
    assert r["written"] == (not error)
    assert p.exists() == (not error)
