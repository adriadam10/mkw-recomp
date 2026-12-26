"""The submap set (MKW_HIDE_FREE_MAP, #1033) in the three patch tables: free roam's second view is asked for as 0.

- each version's table has one site, over the load of the request's second-view field (`ldr w10, [x10, #8]`), and the
  replacement writes the register that load writes with 0;
- in the game's own code (skipped without the copies) the next instruction stores that register in the manager's
  second-view field, after the test of the field's "set" byte: the request still arrives as set, with 0.

Usage: uv run pytest tests/recomp/test_patches_submap.py
"""

from __future__ import annotations

import os
import re
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
TABLES = {"1.0.0": "patches-mkw.txt", "1.8.0": "patches-mkw-180.txt", "1.9.0": "patches-mkw-190.txt"}
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
LOAD, ZERO, STORE = 0xB940094A, 0x2A1F03EA, 0xB9000A6A


def site(version: str) -> tuple[int, int, int]:
    text = (ROOT / "recomp" / TABLES[version]).read_text()
    assert re.search(r"^set submap MKW_HIDE_FREE_MAP 0$", text, re.M)
    rows = re.findall(r"^site submap main (\w+) (\w+) (\w+)\s", text, re.M)
    assert len(rows) == 1
    return tuple(int(x, 16) for x in rows[0])


@pytest.mark.parametrize("version", TABLES)
def test_site_zeroes_the_loaded_register(version):
    _, original, replacement = site(version)
    assert original == LOAD
    assert replacement == ZERO  # orr w10, wzr, wzr
    assert original & 31 == replacement & 31


@pytest.mark.parametrize("version", TABLES)
def test_site_is_the_requests_second_view(version):
    main = COPIES / version / "exefs/main"
    if not main.exists():
        pytest.skip(f"no {version} copy")
    from nso import Nso

    off, _, _ = site(version)
    load, store = struct.unpack_from("<2I", Nso(str(main)).image, off)
    assert (load, store) == (LOAD, STORE)
    before = struct.unpack_from("<3I", Nso(str(main)).image, off - 12)
    assert 0x3940314B in before  # ldrb w11, [x10, #0xc]: the field's "set" byte
