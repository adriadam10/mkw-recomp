"""tools/analisis/bin/q.py's addresses: MODULE+0xOFFSET, a loaded address, and a bare offset, which is main's (it was
answered "is in no function").

Usage: uv run pytest tests/tools/analisis/bin/test_q.py
"""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[4] / "tools/analisis/bin/q.py"


def test_addresses(tmp_path: Path) -> None:
    db = sqlite3.connect(tmp_path / "bin.sqlite")
    db.execute("CREATE TABLE module (name, base, size)")
    db.executemany("INSERT INTO module VALUES (?, ?, ?)", [("main", 0x7000000000, 0x3800000), ("sdk", 0x7004000000, 0xF00000)])
    db.commit()
    db.close()
    spec = importlib.util.spec_from_file_location("q_py", SOURCE)
    assert spec and spec.loader
    q = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(q)
    b = q.Bin(tmp_path / "bin.sqlite")
    want = {"0x24e9a10": 0x70024E9A10, "24e9a10": 0x70024E9A10, "main+0x24e9a10": 0x70024E9A10, "0x70024e9a10": 0x70024E9A10,
            "sdk+0x10": 0x7004000010, "0x7004000010": 0x7004000010}  # fmt: skip
    assert {text: b.addr(text) for text in want} == want
