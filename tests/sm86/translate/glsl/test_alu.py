"""The translator's integer and half-float instructions (sm86/translate/glsl/alu.py) on instructions built by hand, the
GLSL they give run as C++ over edge values:

- IABS is |x| for every int, INT_MIN too, written as x times its sign and not abs() or a select: NVIDIA's compiler
  faulted the GPU on those forms (0f7038ea, #22: the title-screen particles lost the device on their first draw).
- ISETP.EX compares the high words and leaves equal ones to the low words' result in Pr, so a pair of ISETPs is a
  64-bit compare, signed or unsigned (89bdb915: .EX was dropped and only the high words compared).
- HADD2.SAT saturates with nclamp, which takes a NaN to 0 (3cd0d744).
- ULOP3 writes and reads uniform predicates: its result went to p4 instead of up4, so the feature bits 25 particle VS and
  21 programs of the drive pass test were always off.
- the carries of IADD3 and LEA are those of the 64-bit sum with -x as ~x + 1: x - 0 carries, 2 << 32 sets both.

alu.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/sm86/translate/glsl/test_alu.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

import srccut
from sass_insn import Item, ins

from glsl import core

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "sm86/translate/glsl/alu.py"
_spec = importlib.util.spec_from_file_location("glsl.alu_under_test", SOURCE)
assert _spec and _spec.loader
alu = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(alu)


class Builder(alu.AluOps, core.Builder):  # the translator with alu.py's methods from SOURCE
    pass


def glsl(*insns: object) -> str:
    b = Builder(None, "cs")
    return "\n".join(b.insn(i) for i in insns)


IABS = glsl(ins("IABS", 0x30, Rd=1, Rb=2))
# the low words (U32) into P2, then the high words with .EX into P1: a 64-bit a < b
LT64 = {
    fmt: glsl(
        ins("ISETP", 0x40, Pu=2, Pv=7, Ra=2, Rb=4, Pp=7, icmp="LT", fmt="U32", bop="AND"),
        ins("ISETP", 0x50, Pu=1, Pv=7, Ra=3, Rb=5, Pp=7, Pr=2, icmp="LT", fmt=fmt, bop="AND", ex="EX"),
    )
    for fmt in ("U32", "S32")
}

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
using uint = uint32_t;

static uint iabs(uint r2) {
    uint r1 = 0;
#include "iabs.inc"
    return r1;
}
static int lt64(int s, uint r2, uint r3, uint r4, uint r5) {
    bool p1 = false, p2 = false;
    if (s) {
#include "lt64_s.inc"
    } else {
#include "lt64_u.inc"
    }
    (void)p2;
    return p1;
}

int main(int argc, char **argv) {
    if (argv[1][0] == 'a') {
        printf("%u\n", iabs((uint)strtoul(argv[2], NULL, 0)));
    } else {   // l S A B: a < b for 64-bit a and b, signed when S is 1
        uint64_t a = strtoull(argv[3], NULL, 0), b = strtoull(argv[4], NULL, 0);
        printf("%d\n", lt64(atoi(argv[2]), (uint)a, (uint)(a >> 32), (uint)b, (uint)(b >> 32)));
    }
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"iabs.inc": IABS + "\n", "lt64_s.inc": LT64["S32"] + "\n", "lt64_u.inc": LT64["U32"] + "\n"}
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("alu"), HARNESS, cuts, flags=flags)


def run(exe: Path, *args: str) -> int:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return int(r.stdout)


@pytest.mark.parametrize("x", [0, 1, 7, -1, -5, 0x7FFFFFFF, -0x80000000])
def test_iabs_is_the_absolute_value(exe: Path, x: int) -> None:
    assert run(exe, "a", str(x & 0xFFFFFFFF)) == abs(x) & 0xFFFFFFFF


def test_iabs_avoids_the_forms_nvidia_faults_on() -> None:
    body = IABS.split("=", 1)[1]
    assert "abs(" not in body and "max(" not in body and "?" not in body and " * " in body  # #22


PAIRS = [
    (0x1_00000000, 0x1_00000001),  # equal high words: the low words decide
    (0x1_00000001, 0x1_00000000),
    (0x1_00000005, 0x1_00000005),
    (0x0_FFFFFFFF, 0x1_00000000),
    (0x2_00000000, 0x1_FFFFFFFF),
    (0xFFFFFFFF_00000000, 0x0_00000001),  # -2^32 against 1: the sign of the high word
]


@pytest.mark.parametrize(("a", "b"), PAIRS)
def test_isetp_ex_is_a_64_bit_compare(exe: Path, a: int, b: int) -> None:
    def s64(v: int) -> int:
        return v - (1 << 64) if v >> 63 else v

    assert run(exe, "l", "0", hex(a), hex(b)) == int(a < b)  # 89bdb915
    assert run(exe, "l", "1", hex(a), hex(b)) == int(s64(a) < s64(b))


def test_hadd2_sat_saturates_a_nan_to_zero() -> None:
    b = Builder(None, "cs")
    out = b.insn(ins("HADD2", 0x50, Rd=1, Ra=2, Rc=3, sat="SAT", ofmt="F16", iswzA="H1_H0", iswzB="H1_H0"))
    assert "nclamp(" in out and "clamp(" not in out.replace("nclamp(", "") and b.uses_nminmax  # 3cd0d744


def test_ulop3_writes_a_uniform_predicate() -> None:
    out = glsl(ins("ULOP3", 0x40, UPu=4, URd=63, URa=4, Sb=0x1000, URc=63, imm8=0xC0, pop="POR", UPp=7, **{"UPp@not": Item(1)}))
    assert "up4 = " in out and " p4 = " not in out  # written to p4: the particles' feature bits were always off


CARRY = {
    "sub": glsl(ins("IADD3", 0x10, Rd=1, Pu=1, Pv=7, Ra=2, Rb=3, Rc=255, **{"Rb@negate": 1})),
    "sum": glsl(ins("IADD3", 0x10, Rd=1, Pu=1, Pv=2, Ra=2, Rb=3, Rc=4)),
    "lea": glsl(ins("LEA", 0x10, Rd=1, Pu=1, Ra=2, Rb=3, scaleU5=4, **{"Rb@negate": 1})),
}
CARRY_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
using uint = uint32_t;

int main(int argc, char **argv) {   // which, r2, r3, r4: "r1 p1 p2"
    uint r1 = 0, r2 = (uint)strtoul(argv[2], NULL, 0), r3 = (uint)strtoul(argv[3], NULL, 0), r4 = (uint)strtoul(argv[4], NULL, 0);
    bool p1 = false, p2 = false;
    if (argv[1][1] == 'u' && argv[1][2] == 'b') {
#include "sub.inc"
    } else if (argv[1][0] == 's') {
#include "sum.inc"
    } else {
#include "lea.inc"
    }
    (void)argc, (void)r4;
    printf("%u %d %d\n", r1, p1, p2);
    return 0;
}
"""


@pytest.fixture(scope="module")
def carry_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {f"{k}.inc": v + "\n" for k, v in CARRY.items()}
    return srccut.build(tmp_path_factory.mktemp("carry"), CARRY_HARNESS, cuts, flags=("-x", "c++", "-std=c++17"))


@pytest.mark.parametrize(("which", "words", "want"), [
    ("sub", (5, 0, 0), "5 1 0"),  # x - 0 does not borrow: the carry the high word's .X adds back
    ("sub", (0, 0, 0), "0 1 0"),
    ("sub", (3, 5, 0), f"{2**32 - 2} 0 0"),
    ("sum", (2**32 - 1, 2**32 - 1, 2**32 - 1), f"{2**32 - 3} 1 1"),  # 2 << 32 and over: both carries
    ("sum", (2**32 - 1, 1, 0), "0 1 0"),
    ("lea", (1, 0, 0), "16 1 0"),
    ("lea", (1, 17, 0), f"{2**32 - 1} 0 0"),
])  # fmt: skip
def test_carries_are_those_of_a_64_bit_sum(carry_exe: Path, which: str, words: tuple[int, ...], want: str) -> None:
    r = srccut.run(carry_exe, which, *(str(w) for w in words))
    assert r.returncode == 0 and r.stdout.strip() == want, r.stdout + r.stderr
