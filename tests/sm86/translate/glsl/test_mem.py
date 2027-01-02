"""The translator's constant bank and shared memory reads (sm86/translate/glsl/mem.py) on instructions built by hand,
the GLSL they give run as C++ with the helpers head.py declares for them:

- LDC with a register base reads the bank through cbNw_at, 0 past the bound range as the console's bank, not straight
  from the word array (86e4204f, #22: NVIDIA lost the device on vertex shaders reading a bank at a computed index);
  a negative base still lands where base + offset does (the arithmetic shift of cb_word).
- LDS/STS go through SMEM, which wraps an array over 32 KiB inside the words the runtime keeps when it cuts it
  (78fe6d10: Adreno 7xx, 32 KiB; each workgroup past the 10th wrote past the cut array), also with a negative offset
  and for a sign-extended byte.

mem.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs; the
word arrays of the harness end the program on an index past them.

Usage: uv run pytest tests/sm86/translate/glsl/test_mem.py
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import toolmod

import srccut
from sass_insn import Item, ins, signed

from glsl import core, head
from glsl.common import SMEM_PORTABLE_WORDS, SMEM_WRAP_SENTINEL

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "sm86/translate/glsl/mem.py"
mem = toolmod.load(SOURCE)


class Builder(mem.MemOps, core.Builder):  # the translator with mem.py's methods from SOURCE
    pass


CB_WORDS = 64  # the bound range of bank 0, in words
SMEM_BYTES = 48 * 1024  # a skinning program's workgroup memory (78fe6d10), over the portable 32 KiB
KEPT = SMEM_PORTABLE_WORDS  # the words the runtime keeps where it cuts the array


def ldc(sz: str, off: int) -> object:
    bank = Item(0, slot_values=[(SimpleNamespace(width=5), 0), (SimpleNamespace(width=14), off)])
    return ins("LDC", 0x10, Rd=1, Ra=4, sz=sz, ConstBankAddress0_Sb_bank=bank)


def translate(*insns: object) -> tuple[str, list[str]]:
    """The body of insns and the head lines the harness takes from head.py: the bank's bounded reader and SMEM."""
    b = Builder(None, "cs")
    body = "\n".join(b.insn(i) for i in insns)
    lines = head.declarations(b, "cs", (64, 1, 1, SMEM_BYTES))
    keep = [ln for ln in lines if ln.startswith(("uint cb0w_at(", "const uint SMEM_W", "#define SMEM("))]
    return body, [ln.replace(f"{SMEM_WRAP_SENTINEL:#x}u", f"{KEPT}u") for ln in keep]  # as spirv_clamp_shared


LDC32, LDC_HEAD = translate(ldc("32", 0x40))
LDC64, _ = translate(ldc("64", 0x8))
SHARED, SMEM_HEAD = translate(
    ins("STS", 0x10, Ra=4, Rb=5, sz="32", Ra_offset=signed(0)),
    ins("LDS", 0x20, Rd=1, Ra=6, sz="32", Ra_offset=signed(-4)),
    ins("LDS", 0x30, Rd=2, Ra=6, sz="S8", Ra_offset=signed(-2)),
)

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
using uint = uint32_t;

struct Words {  // a GLSL array: past its end the program stops, as a read past a bound buffer is undefined
    uint *p;
    uint n;
    uint &operator[](uint i) const {
        if (i >= n) {
            printf("past %u\n", i);
            exit(3);
        }
        return p[i];
    }
    uint length() const { return n; }
};
static int bitfieldExtract(int v, int off, int bits) { return (int)((uint)v << (32 - off - bits)) >> (32 - bits); }
static uint cb_store[64];
static struct { Words w; } cb0w = {{cb_store, 64}};
static uint smem_store[8192];
static Words smem = {smem_store, 8192};

#include "ldc_head.inc"
#include "smem_head.inc"

static uint ldc32(uint r4) {
    uint r1 = 0;
#include "ldc32.inc"
    return r1;
}
static void ldc64(uint r4) {
    uint r1 = 0, r2 = 0;
#include "ldc64.inc"
    printf("%u %u\n", r1, r2);
}
static void shared(uint r4, uint r5, uint r6) {
    uint r1 = 0, r2 = 0;
#include "shared.inc"
    printf("%u %u\n", r1, r2);
}

int main(int argc, char **argv) {
    for (uint i = 0; i < 64; i++) cb_store[i] = 0x1000 + i;
    uint a = (uint)strtoul(argv[2], NULL, 0);
    if (argv[1][0] == 'l') {
        uint v = ldc32(a);
        printf("%u\n", v);
    } else if (argv[1][0] == 'w') {
        ldc64(a);
    } else {  // s A VALUE A+4: VALUE stored at byte A, read back from (A + 4) - 4 and its byte 2 from (A + 4) - 2
        shared(a, (uint)strtoul(argv[3], NULL, 0), (uint)strtoul(argv[4], NULL, 0));
    }
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "ldc_head.inc": "\n".join(LDC_HEAD) + "\n",
        "smem_head.inc": "\n".join(SMEM_HEAD) + "\n",
        "ldc32.inc": LDC32 + "\n",
        "ldc64.inc": LDC64 + "\n",
        "shared.inc": SHARED + "\n",
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("mem"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[int]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return [int(v) for v in r.stdout.split()]


def test_the_head_gives_the_helpers() -> None:
    assert len(LDC_HEAD) == 1 and any(ln.startswith("#define SMEM(i) smem[(i) % SMEM_WRAP]") for ln in SMEM_HEAD)


@pytest.mark.parametrize(
    ("base", "word"),
    [
        (0, 16),
        (4 * 10, 26),
        (-16, 12),  # a negative base: (base >> 2) + 16 with an arithmetic shift
        (-0x40, 0),
        (4 * (CB_WORDS - 16), None),  # the word past the bound range
        (0x7FFFFFF0, None),
    ],
)
def test_ldc_reads_the_bank_and_0_past_it(exe: Path, base: int, word: int | None) -> None:
    assert out(exe, "l", str(base & 0xFFFFFFFF)) == [0 if word is None else 0x1000 + word]  # 86e4204f


def test_ldc_64_reads_two_words_up_to_the_bound(exe: Path) -> None:
    assert out(exe, "w", str(4 * 60)) == [0x1000 + 62, 0x1000 + 63]
    assert out(exe, "w", str(4 * 62)) == [0, 0]  # 86e4204f


@pytest.mark.parametrize("word", [5, KEPT - 1, KEPT + 7, SMEM_BYTES // 4 - 1])
def test_shared_memory_wraps_inside_the_kept_words(exe: Path, word: int) -> None:
    # stored at the word, read back through the next word's address and offset -4, and its byte 2 (0x80) sign-extended
    a = 4 * word
    assert out(exe, "s", str(a), str(0x12807F34), str(a + 4)) == [0x12807F34, 0xFFFFFF80]  # 78fe6d10
