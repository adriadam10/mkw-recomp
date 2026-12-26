"""The photo mode's pointer moved by the PC's mouse (runtime/core/boot/photo_pointer.c, MKW_MOUSE_POINTER): what the
mouse's motion does to the game's pointer object, cut from the real source, and the pointer sites of the 1.8.0 and 1.9.0
patch tables against version.c, without a game.

Why: the photo mode's stickers follow the Joy-Con 2 used as a mouse on the console; here the mouse moved the pointer only
as a right stick, at most 20 units a frame. A wrong offset would write into another field of the game's object.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = srccut.ROOT
SOURCE = ROOT / "runtime/core/boot/photo_pointer.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "defs.inc"
#include "move.inc"
static uint32_t words[0x1510 / 4];
int main(int argc, char **argv) {
    uint8_t *obj = (uint8_t *)words;
    (void)argc;
    *(int32_t *)(obj + 0x14fc) = 960, *(int32_t *)(obj + 0x1500) = 540;
    *(float *)(obj + 0x14e8) = 100, *(float *)(obj + 0x14ec) = -50;
    obj[0x14d9] = 1;
    photo_pointer_move(obj, strtof(argv[1], 0), strtof(argv[2], 0));
    printf("%g %g %d %d %d\n", *(float *)(obj + 0x14e8), *(float *)(obj + 0x14ec), obj[0x14d9],
           *(int32_t *)(obj + 0x14fc), *(int32_t *)(obj + 0x1500));
}
"""


def test_the_pointer_follows_the_mouse(tmp_path: Path) -> None:
    defs = "\n".join(re.findall(r"^#define \w+ .*$", SOURCE.read_text(), re.M))
    cut = srccut.function(SOURCE, "void photo_pointer_move(")
    exe = srccut.build(tmp_path, HARNESS, {"defs.inc": defs + "\n", "move.inc": cut})
    # 1 count is 1 unit of a 1920-wide picture; down on the desk is down on the screen; the idle mark goes
    assert srccut.run(exe, "30", "10").stdout.split() == ["130", "-60", "0", "960", "540"]
    assert srccut.run(exe, "-5", "-2.5").stdout.split() == ["95", "-47.5", "0", "960", "540"]


def bl_target(at: int, word: int) -> int:
    assert word >> 26 == 0x25, f"{word:#x} is not a bl"
    imm = word & 0x3FFFFFF
    return at + 4 * (imm - (1 << 26) if imm >> 25 else imm)


@pytest.mark.parametrize(("table", "row"), [("patches-mkw-180.txt", 180), ("patches-mkw-190.txt", 190)])
def test_sites_call_the_host(table: str, row: int) -> None:
    text = (ROOT / "recomp" / table).read_text()
    fpcam = re.search(r"^site fpcam main ([0-9a-f]+) [0-9a-f]+ ([0-9a-f]+)", text, re.M)
    page = bl_target(int(fpcam[1], 16), int(fpcam[2], 16)) & ~0xFFF
    version = (ROOT / "runtime/core/boot/version.c").read_text()
    block = next(b for b in re.split(r"\n        \.number = ", version) if b.startswith(f"{row},"))
    fn = int(re.search(r"\.pointer_pad_fn = (0x[0-9a-f]+)", block)[1], 16)
    host = int(re.search(r"#define POINTER_HOST (0x[0-9a-f]+)", SOURCE.read_text())[1], 16)
    sites = re.findall(r"^site pointer main ([0-9a-f]+) ([0-9a-f]+) ([0-9a-f]+)", text, re.M)
    assert len(sites) == 2 and re.search(r"^set pointer MKW_POINTER_PATCH 1", text, re.M)
    for at, orig, repl in ((int(a, 16), int(o, 16), int(r, 16)) for a, o, r in sites):
        assert bl_target(at, orig) == fn
        assert bl_target(at, repl) == page + host
