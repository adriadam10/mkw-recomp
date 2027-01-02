"""A replay does not give a model an animation it does not have (set replayanim of recomp/patches-mkw*.txt, #600), in the
three game versions: the game stored the recorded number as it came and then read the model's table of animations with it.

- the lines, run word by word: a number the model has stays, one past its last (or any, in a model without animations)
  becomes -1, the game's "none", and so does nothing else; only the number's register and w9 change.
- with the game's copies here: the word each replaces is the read of the recorded number, the next one is the game's own
  branch for "none", and w9 is written again before it is read on both ways out.

Usage: uv run pytest tests/recomp/test_patches_replay_anim.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "recomp"))
COPIES = Path(os.environ.get("MKW_COPIES", Path.home() / "Juegos/mkw-copias"))
TABLES = {"1.0.0": "patches-mkw.txt", "1.8.0": "patches-mkw-180.txt", "1.9.0": "patches-mkw-190.txt"}
RECORD = {"1.0.0": 23, "1.8.0": 22, "1.9.0": 22}  # the register with the recorded values' address
MODEL, COUNT = 20, 0x188  # the model's register, and its number of animations


def sites(version: str) -> list[tuple[int, int, list[int]]]:
    table = (ROOT / "recomp" / TABLES[version]).read_text(encoding="utf-8")
    assert "\nset replayanim MKW_REPLAY_ANIM_CHECK 1\n" in table
    rows = re.findall(r"^site replayanim main ([0-9a-f]+) ([0-9a-f]{8})((?: [0-9a-f]{8})+) ", table, re.M)
    return [(int(at, 16), int(orig, 16), [int(w, 16) for w in new.split()]) for at, orig, new in rows]


def signed(v: int) -> int:
    return v - (1 << 32) if v >> 31 else v


def run(words: list[int], recorded: int, count: int, record: int) -> dict[int, int]:
    """Run a site's words: the registers they write."""
    memory = {(record, 0): recorded & 0xFFFFFFFF, (MODEL, COUNT): count}
    w: dict[int, int] = {}
    for word in words:
        d, n, m = word & 31, word >> 5 & 31, word >> 16 & 31
        if word >> 22 == 0x2E5:  # ldr wD, [xN, #offset]
            w[d] = memory[n, (word >> 10 & 0xFFF) * 4]
        elif word & 0xFFE0FC00 == 0x4B000000:  # sub wD, wN, wM
            w[d] = (w[n] - w[m]) & 0xFFFFFFFF
        elif word & 0xFFE0FC00 == 0x2AA07C00:  # orn wD, wN, wM, asr #31
            w[d] = (w[n] | ~(signed(w[m]) >> 31)) & 0xFFFFFFFF
        else:
            raise AssertionError(f"{word:08x}")
    return w


@pytest.mark.parametrize("version", TABLES)
def test_a_number_past_the_models_animations_is_none(version: str) -> None:
    both = sites(version)
    assert len(both) == 2
    for _, orig, new in both:
        out = orig & 31
        for count in (0, 1, 7, 30):
            for recorded in (-2, -1, 0, 1, 6, 7, 29, 30):
                w = run(new, recorded, count, RECORD[version])
                want = recorded if recorded < count else -1
                assert signed(w.pop(out)) == want, (count, recorded)
                assert w.keys() == {9}


@pytest.mark.parametrize("version", TABLES)
def test_the_sites_are_the_reads_of_the_recorded_number(version: str) -> None:
    main = COPIES / version / "exefs/main"
    if not main.is_file():
        pytest.skip("no copy of this version here")
    from nso import Nso  # noqa: PLC0415 - only with a copy

    image = bytes(Nso(str(main)).image)

    def word(at: int) -> int:
        return int.from_bytes(image[at : at + 4], "little")

    for at, orig, _ in sites(version):
        out = orig & 31
        assert word(at) == orig == 0xB9400000 | RECORD[version] << 5 | out  # ldr wOUT, [record]
        branch = word(at + 4)
        assert branch & 0xFFF8001F == 0x37F80000 | out  # tbnz wOUT, #31: the game's way for "none"
        assert word(at + 8) & 0xFFC0001F == 0x39400009  # ldrb w9: written again before any read
        none = at + 4 + (branch >> 5 & 0x3FFF) * 4
        body = [word(none + 4 * i) for i in range(10)]
        reads = [w for w in body if w >> 24 not in (0x94, 0x97) and (w >> 5 & 31 == 9 or w >> 16 & 31 == 9 and w >> 28 != 3)]
        assert not reads, [f"{w:08x}" for w in reads]
