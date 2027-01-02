"""tools/analisis/bin/fields.py, the static census of who reads or writes a field, over a model module (ARM64 words
encoded here) and symbol database:

- --off: every direct [R, #OFF] load or store, by function.
- --via: the fields of a pointer loaded from [R, #VIA], followed through register copies until the register is
  redefined or a call clobbers it (x0-x18); --vcall: of x0 after a call through vtable slot VCALL; --ret: of x0 after a
  bl to a function; --arg: of an argument register from each listed function's entry (--funcs).
- --global: the fields of the object a pointer in the data leads to, reached straight or through its GOT entry, a pair
  load that covers the field included; a reference that never gets to the object is listed apart.

fields.py is run from its text with __file__ in the repo (its ROOT and recomp/nso.py), so a copy with a fix undone
(tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_fields.py
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import struct
import sys
from types import ModuleType, SimpleNamespace

import pytest

pytest.importorskip("capstone")
pytest.importorskip("numpy")

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/fields.py"

BASE = 0x8000000
RET, NOP = 0xD65F03C0, 0xD503201F


def ldr_x(t: int, n: int, off: int) -> int:
    return 0xF9400000 | (off // 8) << 10 | n << 5 | t


def ldr_w(t: int, n: int, off: int) -> int:
    return 0xB9400000 | (off // 4) << 10 | n << 5 | t


def str_w(t: int, n: int, off: int) -> int:
    return 0xB9000000 | (off // 4) << 10 | n << 5 | t


def ldrh(t: int, n: int, off: int) -> int:
    return 0x79400000 | (off // 2) << 10 | n << 5 | t


def ldp_w(t: int, t2: int, n: int, off: int) -> int:
    return 0x29400000 | (off // 4) << 15 | t2 << 10 | n << 5 | t


def add(d: int, n: int, imm: int) -> int:
    return 0x91000000 | imm << 10 | n << 5 | d


def mov(d: int, m: int) -> int:
    return 0xAA0003E0 | m << 16 | d


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


def blr(n: int) -> int:
    return 0xD63F0000 | n << 5


# Each function 0x40 bytes, padded with nops. F0 at 0x000: direct accesses at 0x50c and others.
F = {
    "direct": [ldr_w(1, 0, 0x50C), str_w(2, 3, 0x50C), ldr_w(4, 5, 0x10), ldrh(6, 7, 0x50C - 0x50C % 2), RET],
    # P = [x0, #0x58]: read through x8, then a copy in x9; a bl clobbers both; x8 redefined
    "via": [ldr_x(8, 0, 0x58), ldr_w(1, 8, 8), mov(9, 8), ldr_w(2, 9, 8), bl(0x50, 0x0), ldr_w(3, 9, 8),
            ldr_x(8, 0, 0x58), ldr_x(8, 1, 0), ldr_w(4, 8, 8), RET],  # fmt: skip
    # vt = [x0]; fn = [vt, #0x1a8]; blr fn; x0's field 8 is the result's
    "vcall": [ldr_x(8, 0, 0), ldr_x(8, 8, 0x1A8), blr(8), ldr_w(1, 0, 8), RET],
    # bl helper (the "direct" function); x0's field 8 after it
    "ret": [ldr_w(1, 0, 8), bl(0xC4, 0x0), ldr_w(2, 0, 8), RET],
    # argument x1: its field 8, then x1 redefined
    "arg": [ldr_w(2, 1, 8), mov(1, 3), ldr_w(2, 1, 8), RET],
    # the global's own word: ldr x8, [page, #G] is the object; then its address by an add, one load more
    "straight": [NOP, ldr_x(8, 8, 0), ldr_w(1, 8, 8), ldp_w(2, 3, 8, 4), ldr_w(4, 8, 4), ldr_x(8, 8, 0),
                 ldr_w(5, 8, 8), RET],  # fmt: skip
    "address": [NOP, add(9, 9, 0), ldr_x(8, 9, 0), ldr_w(1, 8, 8), ldr_x(8, 9, 0), str_w(1, 8, 8), RET],
    # through the GOT: the entry, the global, the object
    "got": [NOP, ldr_x(20, 20, 0), ldr_x(8, 20, 0), bl(0x1CC, 0x0), ldr_x(8, 20, 0), ldr_w(1, 8, 8), RET],
    "lost": [NOP, ldr_x(8, 8, 0), bl(0x208, 0x0), RET],
}
ORDER = ["direct", "via", "vcall", "ret", "arg", "straight", "address", "got", "lost"]
GLOBAL = 0x40 * len(ORDER)  # in the data, after the code: the global, then its GOT entry


def image() -> bytes:
    out = b""
    for name in ORDER:
        words = F[name] + [NOP] * (16 - len(F[name]))
        out += b"".join(struct.pack("<I", w) for w in words)
    return out + struct.pack("<QQ", 0, GLOBAL)


def at(name: str) -> int:
    return BASE + 0x40 * ORDER.index(name)


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    mod = ModuleType("fields_under_test")
    mod.__file__ = str(ROOT / "tools/analisis/bin/fields.py")
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    img = image()
    monkeypatch.setattr(mod, "Nso", lambda _path: SimpleNamespace(image=bytearray(img), data=(GLOBAL, 16)))
    return mod


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "bindb.sqlite"
    n = len(ORDER) * 0x40
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE module (name TEXT, base INTEGER, text_lo INTEGER, text_hi INTEGER)")
        c.execute("CREATE TABLE func (addr INTEGER, end INTEGER, module TEXT)")
        c.execute("CREATE TABLE call (site INTEGER, target INTEGER)")
        c.execute("INSERT INTO module VALUES ('main', ?, ?, ?)", (BASE, BASE, BASE + n))
        c.executemany("INSERT INTO func VALUES (?, ?, 'main')", [(at(f), at(f) + 0x40) for f in ORDER])
        c.execute("INSERT INTO call VALUES (?, ?)", (at("ret") + 4, at("direct")))
        c.execute("CREATE TABLE ref (site INTEGER, target INTEGER)")
        refs = {"straight": GLOBAL, "address": GLOBAL, "got": GLOBAL + 8, "lost": GLOBAL}
        c.executemany("INSERT INTO ref VALUES (?, ?)", [(at(f) + 4, BASE + t) for f, t in refs.items()])
    c.close()
    return path


def run(tool: ModuleType, db: Path, tmp_path: Path, monkeypatch, capsys, *args: str) -> list[str]:  # noqa: ANN001
    monkeypatch.setattr(sys, "argv", ["fields.py", *args, "--db", str(db), "--exefs", str(tmp_path), "--list"])
    tool.main()
    return capsys.readouterr().out.splitlines()


def test_direct_accesses(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--off", "0x50c")
    assert out[0] == "1 functions; #0x50c] ldr: 1, #0x50c] ldrh: 1, #0x50c] str: 1"  # per field and kind, any base
    assert out[1] == "  main+0x0  3"


def test_every_form_of_a_direct_access(tool) -> None:  # noqa: ANN001
    """The ones a list of common opcodes missed: a 128-bit store, either half of a pair, an unscaled offset, a byte vector."""
    forms = {
        0x3D800000 | 0x310 // 16 << 10: 0x310,  # str q0, [x0, #0x310]
        0xAD000000 | 0x310 // 16 << 15: 0x310,  # stp q0, q0, [x0, #0x310]
        ldp_w(1, 2, 0, 0xF8): 0xFC,  # its second half
        0x38000000 | 0xE9 << 12: 0xE9,  # sturb w0, [x0, #0xe9]
        0x3D400000 | 0xE9 << 10: 0xE9,  # ldr b0, [x0, #0xe9]
        ldrh(6, 7, 0x50C): 0x50C,
    }
    words = tool.np.array([NOP, *forms, RET], dtype="<u4")
    for i, off in enumerate(forms.values(), 1):
        assert i in tool.accesses(words, off), f"{words[i]:#x}"
        assert 0 not in tool.accesses(words, off) and len(words) - 1 not in tool.accesses(words, off)
    assert list(tool.accesses(words, 0xF4)) == []


def test_via_follows_copies_until_a_call_or_a_redefinition(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--via", "0x58", "--field", "8")
    assert out[0] == "1 functions; #0x8] ldr: 1"
    # through x8 and its copy x9, not after the bl nor after x8 is loaded from elsewhere
    assert out[2:] == ["      main+0x44  ldr w1, [P, #0x8]", "      main+0x4c  ldr w2, [P, #0x8]"]


def test_vcall_result(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--vcall", "0x1a8", "--field", "8")
    assert out[1:] == ["  main+0x80  1", "      main+0x8c  ldr w1, [P, #0x8]"]


def test_ret_of_a_called_function(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--ret", "main+0x0", "--field", "8")
    assert out[1:] == ["  main+0xc0  1", "      main+0xc8  ldr w2, [P, #0x8]"]  # not the read before the call


def test_arg_from_the_entry(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    funcs = tmp_path / "funcs.txt"
    funcs.write_text("main+0x100\n", encoding="utf-8")
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--arg", "1", "--funcs", str(funcs), "--field", "8")
    assert out[1:] == ["  main+0x100  1", "      main+0x100  ldr w2, [P, #0x8]"]


def test_the_object_of_a_global(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    out = run(tool, db, tmp_path, monkeypatch, capsys, "--global", f"main+{GLOBAL:#x}", "--field", "8")
    assert out[0].startswith("3 functions;")
    assert out[1:] == [
        "  main+0x140  2", "      main+0x148  ldr w1, [P, #0x8]", "      main+0x14c  ldp w2, [P, #0x4]",
        "  main+0x180  2", "      main+0x18c  ldr w1, [P, #0x8]", "      main+0x194  str w1, [P, #0x8]",
        "  main+0x1c0  1", "      main+0x1d4  ldr w1, [P, #0x8]",
        "not followed to the object (1): main+0x204",
    ]  # fmt: skip


def test_arg_needs_funcs(tool, db, tmp_path, monkeypatch, capsys) -> None:  # noqa: ANN001
    with pytest.raises(SystemExit):
        run(tool, db, tmp_path, monkeypatch, capsys, "--arg", "1", "--field", "8")
