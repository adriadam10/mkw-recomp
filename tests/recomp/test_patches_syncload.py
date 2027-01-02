"""A load its thread waits for goes before those nobody waits for (set syncload of recomp/patches-mkw*.txt), in the three
game versions: the one instruction of Load(ForSync) that reads the load's priority gives 4, where the game gives 1 (the
same as every other load of a file) but in the stretches of code it marks itself.

- the site is in the three tables, on by default and with its switch, and its word is a move of 4 into the register the
  game's read sets.
- with the game's copies here: the word it replaces is that read, in the function that names itself "Load(ForSync)", and
  the next instruction stores it in the request.

Usage: uv run pytest tests/recomp/test_patches_syncload.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
TABLES = {"1.0.0": "patches-mkw.txt", "1.8.0": "patches-mkw-180.txt", "1.9.0": "patches-mkw-190.txt"}
READ, MOVE, STORE = 0x385993A9, 0x52800089, 0x39010FE9  # ldurb w9, [x29, #-0x67]; mov w9, #4; strb w9, [sp, #0x43]


@pytest.mark.parametrize("version", TABLES)
def test_a_load_waited_for_is_asked_for_at_4(version: str) -> None:
    table = (ROOT / "recomp" / TABLES[version]).read_text(encoding="utf-8")
    assert "\nset syncload MKW_SYNC_LOAD_FIRST 1\n" in table
    ((_, orig, repl),) = srccut.patch_sites(table, "syncload")
    assert (orig, repl) == (READ, MOVE)
    assert repl >> 5 & 0xFFFF == 4 and repl & 31 == orig & 31


@pytest.mark.parametrize("version", TABLES)
def test_the_site_is_where_the_request_gets_its_priority(version: str) -> None:
    main = COPIES / version / "exefs/main"
    if not main.is_file():
        pytest.skip("no copy of this version here")
    from nso import Nso  # noqa: PLC0415 - only with a copy

    image = bytes(Nso(str(main)).image)
    table = (ROOT / "recomp" / TABLES[version]).read_text(encoding="utf-8")
    at = srccut.patch_sites(table, "syncload")[0][0]
    words = [int.from_bytes(image[at + i : at + i + 4], "little") for i in (0, 4)]
    assert words == [READ, STORE]
    assert image.count(READ.to_bytes(4, "little") + STORE.to_bytes(4, "little")) == 1
