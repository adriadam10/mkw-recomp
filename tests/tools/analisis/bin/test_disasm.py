"""tools/analisis/bin/disasm.py over a model symbol database and module image:

- --db reads the database it names (build/bindb-180.sqlite for 1.8.0), not the 1.0.0 one in build/ (23ad8287, #425:
  1.8.0's Knockout Tour checkpoint was read at 1.0.0's addresses).
- MODULE+0xOFF disassembles the whole function that holds the address, and a call to a named function says its module,
  offset and name; --count N takes N instructions from the address instead, and MODULE+0xFROM..0xTO a stretch.
- several places in one call, and --game N for a version's database and copy.

disasm.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/analisis/bin/test_disasm.py
"""

from __future__ import annotations

from pathlib import Path
import sqlite3
import struct
import sys
from types import ModuleType, SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "tools/analisis/bin/disasm.py"

BASE = 0x8000000
NOP, RET = 0xD503201F, 0xD65F03C0


def bl(at: int, to: int) -> int:
    return 0x94000000 | ((to - at) >> 2 & 0x3FFFFFF)


# main: "body" 0x0-0x10 (nop, nop, bl helper, ret), then "helper" 0x10 (ret)
WORDS = [NOP, NOP, bl(0x8, 0x10), RET, RET]


@pytest.fixture
def tool(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    # run as if from its place in the repo: its ROOT (parents[3]) and recomp/nso.py, also for a copy in a temp folder
    mod = ModuleType("disasm_under_test")
    mod.__file__ = str(ROOT / "tools/analisis/bin/disasm.py")
    exec(compile(SOURCE.read_text(encoding="utf-8"), str(SOURCE), "exec"), mod.__dict__)
    image = b"".join(struct.pack("<I", w) for w in WORDS)
    monkeypatch.setattr(mod, "Nso", lambda _path: SimpleNamespace(image=bytearray(image)))
    monkeypatch.setattr(mod, "demangle", lambda names: names)  # c++filt is not on every host
    return mod


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "bindb-180.sqlite"
    with sqlite3.connect(path) as c:
        c.execute("CREATE TABLE module (name TEXT, base INTEGER)")
        c.execute("CREATE TABLE func (addr INTEGER, end INTEGER, name TEXT)")
        c.execute("CREATE TABLE plt (addr INTEGER, name TEXT)")
        c.execute("INSERT INTO module VALUES ('main', ?)", (BASE,))
        c.executemany(
            "INSERT INTO func VALUES (?, ?, ?)", [(BASE, BASE + 0x10, "body"), (BASE + 0x10, BASE + 0x14, "helper")]
        )
    c.close()
    return path


def run(tool: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *args: str) -> list[str]:
    monkeypatch.setattr(sys, "argv", ["disasm.py", *args])
    tool.main()
    return capsys.readouterr().out.splitlines()


def test_db_names_the_database(tool, db, tmp_path, monkeypatch, capsys) -> None:
    out = run(tool, monkeypatch, capsys, "main+0x8", "--db", str(db), "--exefs", str(tmp_path))  # 23ad8287, #425
    assert out[0] == "main+0x0..0x10"
    assert [line.split()[1] for line in out[1:]] == ["nop", "nop", "bl", "ret"]
    assert out[3].endswith("; main+0x10 helper")


def test_count_takes_instructions_from_the_address(tool, db, tmp_path, monkeypatch, capsys) -> None:
    out = run(tool, monkeypatch, capsys, "main+0xc", "--count", "2", "--db", str(db), "--exefs", str(tmp_path))
    assert out[0] == "main+0xc..0x14"
    assert [line.split()[1] for line in out[1:]] == ["ret", "ret"]


def test_several_places_of_a_version(tool, db, monkeypatch, capsys) -> None:
    asked = []
    monkeypatch.setattr(sys.modules["version_files"], "version_files", lambda n: asked.append(n) or (db, Path("copy")))
    out = run(tool, monkeypatch, capsys, "main+0x4..0xc", "main+0x10", "--game", "190")
    assert asked == [190]
    assert [line for line in out if line.startswith("main+")] == ["main+0x4..0xc", "main+0x10..0x14"]
    assert [line.split()[1] for line in out if line.startswith(" ")] == ["nop", "bl", "ret"]


def test_an_address_in_no_function(tool, db, tmp_path, monkeypatch, capsys) -> None:
    with pytest.raises(SystemExit, match="in no function"):
        run(tool, monkeypatch, capsys, "main+0x40", "--db", str(db), "--exefs", str(tmp_path))
