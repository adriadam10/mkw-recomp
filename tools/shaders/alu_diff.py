#!/usr/bin/env python3
"""Differential test of the translator's arithmetic, instruction by instruction: every form of every arithmetic opcode
the game's programs use, its GLSL (sm86/translate) run as C++ on edge and random inputs, against a model of the
instruction written apart.

Why: a wrong translation only showed as a broken picture in a run (01/11/2026: three translator bugs behind the HUD's
digits). The model reads nvdisasm's text and not our decoder's fields, so a modifier the translator reads from a field
that does not exist, or drops, differs too: .EX, .WIDE and FMUL's .D2 were lost that way.

The model is Mesa NAK's (src/nouveau/compiler/nak/ir.rs `impl Foldable`, MIT, checked by its authors on real GPUs with
hw_tests.rs) for the integer instructions, the PTX ISA for the rest. A form is an instruction with its register numbers,
constant addresses and plain immediates taken out; lookup tables, masks and shifts by an immediate stay in it.

What GLSL leaves open runs as the GPUs do it: a float out of range saturates when converted and clamp(NaN) gives its
low bound. Differences are told apart: `value` is a wrong result, `nan` one only a NaN input gives, `round` one unit in
the last place under a rounding mode GLSL cannot ask for (or FMUL's scale next to the ends of the range, where the
product rounds before it), `denorm` a denormal .FTZ flushes, `zero` the sign of a zero.

Usage: uv run tools/shaders/alu_diff.py [--op REGEX] [--cases N] [--kinds value,nan]   (needs extract.py, census.py)
Exit: 1 when a form differs in one of --kinds or the model does not know it.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import csv
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
for _p in ("sm86/translate/frontend", "sm86/translate", "sm86/decode"):
    sys.path.insert(0, str(ROOT / _p))

OPS = """FMUL FADD FFMA MOV UMOV MUFU FMNMX IADD3 UIADD3 IMAD UIMAD I2FP LOP3 ULOP3 ISETP UISETP FSETP FSEL F2I SEL USEL
FRND FSET SHF USHF IABS CS2R LEA ULEA HADD2 HMNMX2 HSETP2 R2P P2R UP2UR PLOP3 UPLOP3 PRMT IMNMX F2FP I2F SGXT FLO UFLO
POPC UPOPC UBREV R2UR""".split()
LINE = re.compile(r"/\*([0-9a-f]{4,})\*/\s+(?:@!?U?P[T0-9]+\s+)?((" + "|".join(OPS) + r")(?:\.[A-Z0-9_]+)*)\s+(.*?)\s*;")
KEEP_IMM = {"LOP3", "ULOP3", "PLOP3", "UPLOP3", "PRMT", "R2P", "P2R", "UP2UR", "SHF", "USHF", "LEA", "ULEA", "SGXT"}
KINDS = ("value", "nan", "round", "denorm", "zero")


class Unknown(Exception):
    pass


# ---- the model: nvdisasm's text -> C++ over S.r, S.ur, S.p, S.up and the constants K()
class Text:
    """One instruction's text as C++ operands."""

    def __init__(self, mnemonic: str, args: str) -> None:
        self.op, *self.mods = mnemonic.split(".")
        self.args = [a.strip() for a in args.split(",")]
        self.used: set[str] = set()

    def take(self, *names: str) -> str:
        """The one modifier of names the text has ("" for none), counted as understood."""
        got = [m for m in self.mods if m in names]
        self.used.update(got)
        if len(got) > 1:
            raise Unknown(f"{got}")
        return got[0] if got else ""

    def pred(self, a: str) -> str:
        m = re.fullmatch(r"(!?)(U?)P([0-6T])", a)
        if not m:
            raise Unknown(f"predicate {a}")
        e = "true" if m[3] == "T" else f"S.{'up' if m[2] else 'p'}[{m[3]}]"
        return f"(!{e})" if m[1] else e

    def raw(self, a: str) -> tuple[str, str, str]:
        """(32-bit word, sign and |x| marks, lane suffix) of an operand."""
        marks = ""
        if m := re.match(r"^([-~]?)(\|?)", a):
            marks, a = m[1] + m[2], a[m.end() :].replace("|", "", 1) if m[2] else a[m.end() :]
        lane = "".join(re.findall(r"\.(H[01]_H[01]|H[01]|B[0-3])", a))
        core = re.sub(r"\.(reuse|H[01]_H[01]|H[01]|B[0-3])", "", a)
        if core in ("RZ", "URZ"):
            return "0u", marks, lane
        if m := re.fullmatch(r"(U?)R(\d+)", core):
            return f"S.{'u' if m[1] else ''}r[{m[2]}]", marks, lane
        if m := re.fullmatch(r"c\[(0x[0-9a-f]+)\]\s*\[(-?0x[0-9a-f]+)\]", core):
            return f"K({int(m[1], 16)},{int(m[2], 16) & 0xFFFF})", marks, lane   # past 32 KiB it is printed negative
        if re.fullmatch(r"0x[0-9a-f]+", core):
            return f"{int(core, 16):#x}u", marks, lane
        raise Unknown(f"operand {a}")

    def u(self, a: str, neg: bool = True) -> str:
        e, marks, lane = self.raw(a)
        if lane or "|" in marks or (marks and not neg):
            raise Unknown(f"operand {a}")
        return f"(0u-{e})" if marks == "-" else f"(~{e})" if marks == "~" else e

    def f(self, a: str) -> str:
        """A float operand's bits, with |x| and - applied to the sign bit."""
        if re.fullmatch(r"-?(\d[\d.]*(e[-+]?\d+)?|\+?INF|\+?QNAN)|\+(INF|QNAN|SNAN)", a):
            v = a.replace("INF", "inf").replace("QNAN", "nan").replace("SNAN", "nan")
            return f"{struct.unpack('<I', struct.pack('<f', float(v)))[0]:#x}u"
        e, marks, lane = self.raw(a)
        if lane or "~" in marks:
            raise Unknown(f"operand {a}")
        if "|" in marks:
            e = f"({e}&0x7fffffffu)"
        return f"({e}^0x80000000u)" if "-" in marks else e

    def h(self, a: str) -> str:
        """A pair of halves as h2{low, high} of floats."""
        if re.fullmatch(r"-?\d[\d.]*(e[-+]?\d+)?", a):
            return f"h2{{{float(a)}f, {float(a)}f}}"
        e, marks, lane = self.raw(a)
        if lane not in ("", "H0_H0", "H1_H1"):
            raise Unknown(f"operand {a}")
        lo, hi = {"": (0, 1), "H0_H0": (0, 0), "H1_H1": (1, 1)}[lane]
        return f"h2of({e},{lo},{hi},{int('|' in marks)},{int('-' in marks)})"

    def d(self, k: int, e: str, kind: str) -> str:
        a = self.args[k]
        if a in ("RZ", "URZ"):
            return ""
        m = re.fullmatch(r"(U?)R(\d+)", a)
        if not m:
            raise Unknown(f"destination {a}")
        return f"out(S.{'u' if m[1] else ''}r[{m[2]}], {e}, '{kind}');"

    def dp(self, a: str, e: str) -> str:
        if a in ("PT", "UPT"):
            return ""
        m = re.fullmatch(r"(U?)P([0-6])", a)
        if not m:
            raise Unknown(f"destination {a}")
        return f"S.{'up' if m[1] else 'p'}[{m[2]}] = {e};"


FCMP = {"LT": "a<b", "EQ": "a==b", "LE": "a<=b", "GT": "a>b", "GE": "a>=b", "NE": "a<b||a>b", "LTU": "!(a>=b)", "EQU": "a==b||n",
        "LEU": "!(a>b)", "GTU": "!(a<=b)", "GEU": "!(a<b)", "NEU": "a!=b"}  # fmt: skip
ICMP = {"LT": "<", "EQ": "==", "LE": "<=", "GT": ">", "GE": ">=", "NE": "!="}
BOP = {"AND": "&&", "OR": "||", "XOR": "!="}


def model(t: Text) -> str:  # noqa: C901, PLR0912, PLR0915 (one branch an opcode)
    op, a = t.op.removeprefix("U") if t.op not in ("UBREV",) else "UBREV", t.args
    ftz = t.take("FTZ") == "FTZ"
    if op in ("FMUL", "FADD", "FFMA"):
        x = [t.f(v) for v in a[1:]]
        sat, rnd, scale = t.take("SAT"), t.take("RZ", "RM", "RP", "RN"), t.take("D2", "D4", "D8", "M2", "M4", "M8")
        k = {"": "1.0f"}.get(scale) or (f"{1 / int(scale[1])}f" if scale[0] == "D" else f"{scale[1]}.0f")
        x += ["0u"] * (3 - len(x))
        return t.d(0, f"farith('{op[1]}', {x[0]}, {x[1]}, {x[2]}, {k}, {int(ftz)}, {int(bool(sat))}, '{rnd[1:] or 'N'}')", "f")
    if op == "MOV":
        if len(a) == 3 and a[2] == "0xf":
            a = a[:2]
        if len(a) != 2:
            raise Unknown("MOV with a lane mask")
        x = t.u(a[1]) if re.match(r"[-~]?(U?R|c\[|0x)", a[1]) else t.f(a[1])
        return t.d(0, x, "u")
    if op == "MUFU":
        fn = t.take("COS", "SIN", "EX2", "LG2", "RCP", "RSQ", "SQRT")
        return t.d(0, f"mufu(\"{fn}\", {t.f(a[1])})", {"COS": "t", "SIN": "t"}.get(fn, "a"))
    if op == "FMNMX":
        return t.d(0, f"fmnmx({t.f(a[1])}, {t.f(a[2])}, {t.pred(a[3])}, {int(ftz)})", "f")
    if op == "FSEL":
        return t.d(0, f"({t.pred(a[3])} ? {t.f(a[1])} : {t.f(a[2])})", "f")
    if op in ("FSETP", "FSET"):
        cmp, bop = t.take(*FCMP), t.take(*BOP)
        k = 1 if op == "FSET" else 2
        c = f"bool n=isnan(a)||isnan(b), c={FCMP[cmp]}; (void)n;"
        head = f"{{ float a=asf({t.f(a[k])}), b=asf({t.f(a[k + 1])}); " + ("a=flush(a), b=flush(b); " if ftz else "") + c
        acc = t.pred(a[k + 2])
        if op == "FSET":
            if not t.take("BF"):
                raise Unknown("FSET without .BF")
            return f"{head} {t.d(0, f'((c {BOP[bop]} {acc}) ? 0x3f800000u : 0u)', 'u')} }}"
        return f"{head} bool q={acc}; {t.dp(a[0], f'c {BOP[bop]} q')} {t.dp(a[1], f'(!c) {BOP[bop]} q')} }}"
    if op == "ISETP":
        cmp, bop, ex, uns = t.take(*ICMP), t.take(*BOP), t.take("EX"), t.take("U32")
        ty = "uint" if uns else "int"
        c = f"a{ICMP[cmp]}b" if not ex else f"(a==b ? {t.pred(a[5])} : a{ICMP[cmp]}b)"
        return (f"{{ {ty} a=({ty}){t.u(a[2])}, b=({ty}){t.u(a[3])}; bool c={c}, q={t.pred(a[4])}; "
                f"{t.dp(a[0], f'c {BOP[bop]} q')} {t.dp(a[1], f'(!c) {BOP[bop]} q')} }}")  # fmt: skip
    if op == "IADD3":
        carry_in = t.take("X")
        preds = []
        rest = a[1:]
        while re.fullmatch(r"U?P[0-6T]", rest[0]):
            preds.append(rest.pop(0))
        terms = []
        for v in rest[:3]:
            e, marks, _ = t.raw(v)
            if "|" in marks:
                raise Unknown(v)
            terms.append(f"(u64)(uint)~{e}+1" if marks == "-" else f"(u64)(uint)~{e}" if marks == "~" else f"(u64){e}")
        if carry_in:
            terms += [f"(u64){t.pred(v)}" for v in rest[3:]]
        elif len(rest) > 3:
            raise Unknown("IADD3 with carry in and no .X")
        out = [t.dp(p, f"s >= {k + 1}ull << 32") for k, p in enumerate(preds)]
        return f"{{ u64 s={'+'.join(terms)}; {t.d(0, '(uint)s', 'u')} {' '.join(out)} }}"
    if op == "IMAD":
        t.take("MOV", "IADD", "SHL")  # how nvdisasm names a product by 1, 0 or a power of two
        hi, wide, x, uns = t.take("HI"), t.take("WIDE"), t.take("X"), t.take("U32")
        rest = a[1:]
        if re.fullmatch(r"U?P[0-6T]", rest[0]):
            raise Unknown("carry out")
        if not (hi or wide):
            return t.d(0, f"({t.u(rest[0])}*{t.u(rest[1])}+{t.u(rest[2])}" + (f"+(uint){t.pred(rest[3])})" if x else ")"), "u")
        p = f"(u64){t.u(rest[0])}*(u64){t.u(rest[1])}" if uns else f"(u64)((i64)(int){t.u(rest[0])}*(i64)(int){t.u(rest[1])})"
        if hi:
            return t.d(0, f"((uint)(({p})>>32)+{t.u(rest[2])})", "u")
        lo, marks, _ = t.raw(rest[2])   # a 64-bit pair
        m = re.fullmatch(r"(S\.u?r\[|K\(\d+,)(\d+)([\])])", lo)
        up = f"{m[1]}{int(m[2]) + (4 if m[1][0] == 'K' else 1)}{m[3]}" if m else "0u"
        r = re.fullmatch(r"(U?R)(\d+)", a[0])
        if marks or not r:
            raise Unknown(rest[2])
        return (f"{{ u64 w={p}+((u64){up}<<32|{lo}); {t.d(0, '(uint)w', 'u')} "
                f"out(S.{'ur' if r[1] == 'UR' else 'r'}[{int(r[2]) + 1}], (uint)(w>>32), 'u'); }}")  # fmt: skip
    if op == "LOP3":
        t.take("LUT")
        k = 1
        dst = a[0]
        rest = a[1:]
        if re.fullmatch(r"U?P[0-6T]", a[0]):
            k, dst, rest = 2, a[0], a[2:]
        if len(rest) != 5:
            raise Unknown("LOP3 operands")
        body = f"uint r=lut3({t.u(rest[0])}, {t.u(rest[1])}, {t.u(rest[2])}, {rest[3]});"
        out = t.d(k - 1, "r", "u")
        return f"{{ {body} {f'bool q={t.pred(rest[4])};' if k == 2 else ''} {out} {t.dp(dst, 'r != 0 || q') if k == 2 else ''} }}"
    if op in ("SEL", "IMNMX"):
        x, y, p = t.u(a[1]), t.u(a[2]), t.pred(a[3])
        if op == "SEL":
            return t.d(0, f"({p} ? {x} : {y})", "u")
        ty = "uint" if t.take("U32") else "int"
        return f"{{ {ty} x=({ty}){x}, y=({ty}){y}; {t.d(0, f'(uint)(({p}) == (x < y) ? x : y)', 'u')} }}"
    if op in ("F2I", "FRND"):
        rnd = t.take("CEIL", "FLOOR", "TRUNC") or "ROUND"
        x = f"rnd({'flush' if ftz else ''}(asf({t.f(a[1])})), '{rnd[0]}')"
        if op == "FRND":
            return t.d(0, f"asu({x})", "f")
        if not t.take("NTZ"):
            raise Unknown("F2I without .NTZ")
        lo, hi = {"U32": ("0", "4294967295"), "U16": ("0", "65535"), "": ("-2147483648", "2147483647")}[t.take("U32", "U16")]
        return t.d(0, f"(uint)f2i({x}, {lo}.0, {hi}.0)", "u")
    if op in ("I2FP", "I2F"):
        if op == "I2FP":
            t.take("F32")
        src, rnd = t.take("S32", "U32", "U16", "U8"), t.take("RZ")
        e, marks, lane = t.raw(a[1])
        if marks:
            raise Unknown(a[1])
        if src[1:] in ("8", "16"):
            e = f"({e} >> {int(lane[1:] or 0) * int(src[1:])} & {(1 << int(src[1:])) - 1})"
        v = f"(double)({'int' if src[0] == 'S' else 'uint'}){e}"
        return t.d(0, f"asu({'tozero' if rnd else '(float)'}({v}))", "f")
    if op == "SHF":
        way, wrap, fmt, hi = t.take("L", "R"), t.take("W"), t.take("U32", "S32"), t.take("HI")
        return t.d(0, f"shf({t.u(a[1])}, {t.u(a[2])}, {t.u(a[3])}, '{way}', {int(bool(wrap))}, {int(fmt == 'S32')}, {int(bool(hi))})", "u")
    if op == "LEA":
        hi, sx = t.take("HI"), t.take("SX32")
        rest = a[1:]
        carry = rest.pop(0) if re.fullmatch(r"U?P[0-6T]", rest[0]) else None
        x, y, sh = t.u(rest[0]), t.u(rest[1]), rest[-1]
        if hi and carry:
            raise Unknown("LEA.HI with carry")
        if hi:
            up = f"(uint)((int){x}>>31)" if sx else t.u(rest[2])
            return t.d(0, f"((uint)(((u64){up}<<32|{x})>>(32-{sh}))+{y})", "u")
        if len(rest) != 3:
            raise Unknown("LEA operands")
        out = f"{{ u64 s=(u64)(uint)({x}<<{sh})+{y}; {t.d(0, '(uint)s', 'u')} "
        return out + (t.dp(carry, "(s>>32) != 0") if carry else "") + " }"
    if op == "IABS":
        return f"{{ uint x={t.u(a[1])}; {t.d(0, '(x>>31 ? 0u-x : x)', 'u')} }}"
    if op == "CS2R":
        if a[1] != "SRZ":
            raise Unknown(a[1])
        n = t.take("32")
        r = int(a[0][1:])
        return t.d(0, "0u", "u") + ("" if n else f" out(S.r[{r + 1}], 0u, 'u');")
    if op == "HADD2":
        x, y, sat = t.h(a[1]), t.h(a[2]), t.take("SAT")
        if t.take("F32"):
            return t.d(0, f"asu(satf({x}.lo + {y}.lo, {int(bool(sat))}))", "f")
        return t.d(0, f"pack(satf({x}.lo + {y}.lo, {int(bool(sat))}), satf({x}.hi + {y}.hi, {int(bool(sat))}))", "h")
    if op == "HMNMX2":
        if len(a) == 5 and a.pop(2) != a[2]:   # an immediate a lane; the two are the same in every form of the game
            raise Unknown("half immediates apart")
        x, y, p = t.h(a[1]), t.h(a[2]), t.pred(a[3])
        return (f"{{ h2 x={x}, y={y}; bool p={p}; "
                f"{t.d(0, 'pack(minmax(x.lo, y.lo, p), minmax(x.hi, y.hi, p))', 'h')} }}")  # fmt: skip
    if op == "HSETP2":
        cmp, bop = t.take(*FCMP), t.take(*BOP)
        one = lambda s: f"[&]{{ float a=x.{s}, b=y.{s}; bool n=isnan(a)||isnan(b); (void)n; return {FCMP[cmp]}; }}()"  # noqa: E731
        return (f"{{ h2 x={t.h(a[2])}, y={t.h(a[3])}; bool q={t.pred(a[4])}, l={one('lo')}, h={one('hi')}; (void)l; (void)h; "
                f"{t.dp(a[0], f'l {BOP[bop]} q')} {t.dp(a[1], f'h {BOP[bop]} q')} }}")  # fmt: skip
    if op == "R2P":
        e, marks, lane = t.raw(a[1])
        if marks:
            raise Unknown(a[1])
        m = int(a[2], 16)
        return f"{{ uint x={e}>>{8 * int(lane[1:] or 0)}; " + " ".join(f"S.p[{n}]=x>>{n}&1;" for n in range(7) if m >> n & 1) + " }"
    if op in ("P2R", "P2UR"):
        bits = "|".join(f"(uint)S.{'u' if op == 'P2UR' else ''}p[{n}]<<{n}" for n in range(7))
        return t.d(0, f"((({bits})&{a[3]})|({t.u(a[2])}&~{a[3]}))", "u")
    if op == "PLOP3":
        t.take("LUT")
        i = f"((int){t.pred(a[2])}<<2|(int){t.pred(a[3])}<<1|(int){t.pred(a[4])})"
        return f"{{ int i={i}; {t.dp(a[0], f'{a[5]}>>i&1')} {t.dp(a[1], f'{a[6]}>>i&1')} }}"
    if op == "PRMT":
        return t.d(0, f"prmt_({t.u(a[1])}, {t.u(a[2])}, {t.u(a[3])})", "u")
    if op == "F2FP":
        if not t.take("PACK_AB"):
            raise Unknown("F2FP without .PACK_AB")
        return t.d(0, f"pack(asf({t.f(a[2])}), asf({t.f(a[1])}))", "h")
    if op == "SGXT":
        sign = "" if t.take("U32") else "(int)"
        return f"{{ uint n={t.u(a[2])}; {t.d(0, f'(n >= 32 ? {t.u(a[1])} : n == 0 ? 0u : (uint)({sign}({t.u(a[1])}<<(32-n))>>(32-n)))', 'u')} }}"
    if op == "FLO":  # 0 and .SH: PTX bfind.shiftamt gives 0xffffffff when no bit is found
        flip = "" if t.take("U32") else " if (x>>31) x=~x;"
        e = "(uint)__builtin_clz(x)" if t.take("SH") else "31u-__builtin_clz(x)"
        return f"{{ uint x={t.u(a[1])};{flip} {t.d(0, f'(x ? {e} : ~0u)', 'u')} }}"
    if op == "POPC":
        return t.d(0, f"(uint)__builtin_popcount({t.u(a[1])})", "u")
    if op == "UBREV":
        return t.d(0, f"brev({t.u(a[1])})", "u")
    if op == "R2UR":
        return t.d(0, t.u(a[1]), "u")
    raise Unknown(op)


# ---- the forms the game uses
def form(mnemonic: str, op: str, args: str) -> str:
    """The instruction without what does not change how it is translated: register numbers (which operands share one
    does, so they are numbered by first use), constant addresses and, but in KEEP_IMM, immediates."""
    seen: dict[str, str] = {}

    def nth(m: re.Match[str]) -> str:
        return seen.setdefault(m[0], f"{m[1]}{'abcdefgh'[len(seen) % 8]}")

    s = args.replace(".reuse", "")
    s = re.sub(r"c\[0x[0-9a-f]+\]\s*\[-?0x[0-9a-f]+\]", "c", s)
    s = re.sub(r"\b(U?R|U?P)\d+", nth, s)
    if op not in KEEP_IMM:
        s = re.sub(r"(?<![\w.])-?(0x[0-9a-f]+|\d[\d.]*(e[-+]?\d+)?)(?![\w.])", "#", s)
    return f"{mnemonic} {s}"


def scan(job: tuple[str, str, str]) -> dict[str, list]:
    """form -> [uses, (program, stage, pc, mnemonic, arguments)] of one program's disassembly."""
    sha, stage, census = job
    out: dict[str, list] = {}
    for line in Path(census, f"{sha}.sass").read_text().splitlines():
        if m := LINE.search(line):
            e = out.setdefault(form(m[2], m[3], m[4]), [0, (sha, stage, int(m[1], 16), m[2], m[4])])
            e[0] += 1
    return out


# ---- both sides as C++
SHIM = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <fenv.h>
typedef uint32_t uint; typedef uint64_t u64; typedef int64_t i64;
struct State { uint r[256], ur[64]; bool p[8], up[8]; };
static uint k_words[64];
static inline uint K(int bank, int byte) { return k_words[(byte / 4 * 7 + bank * 13) & 63]; }
static inline float asf(uint u) { float f; memcpy(&f, &u, 4); return f; }
static inline uint asu(float f) { uint u; memcpy(&u, &f, 4); return u; }
static inline float flush(float f) { return fabsf(f) < 1.17549435e-38f ? copysignf(0.0f, f) : f; }
static float half(uint h) {
    int e = h >> 10 & 31, m = h & 1023; float s = h & 0x8000 ? -1.0f : 1.0f;
    return e == 31 ? (m ? NAN : s * INFINITY) : e ? s * ldexpf((float)(m + 1024), e - 25) : s * ldexpf((float)m, -24);
}
static uint tohalf(float f) {   // to nearest, ties to even
    uint s = asu(f) >> 16 & 0x8000; double x = fabs((double)f);
    if (isnan(f)) return s | 0x7e00;
    if (x >= 65520.0) return s | 0x7c00;
    if (x < ldexp(1, -14)) return s | (uint)nearbyint(ldexp(x, 24));
    int e; frexp(x, &e);
    uint m = (uint)nearbyint(ldexp(x, 11 - e));   // 1024..2048
    return s | (((uint)(e + 14) << 10) + (m - 1024));
}
static uint pack(float lo, float hi) { return tohalf(lo) | tohalf(hi) << 16; }

// ---- GLSL as the GPUs run it
struct vec2 { float x, y; vec2(float a, float b) : x(a), y(b) {} explicit vec2(float a) : x(a), y(a) {}
              vec2 xx() const { return vec2(x, x); } vec2 yy() const { return vec2(y, y); } };
struct bvec2 { bool x, y; };
static vec2 operator+(vec2 a, vec2 b) { return vec2(a.x + b.x, a.y + b.y); }
static vec2 operator-(vec2 a) { return vec2(-a.x, -a.y); }
static vec2 abs(vec2 a) { return vec2(fabsf(a.x), fabsf(a.y)); }
static inline float abs_(float a) { return fabsf(a); }
static inline vec2 abs_(vec2 a) { return abs(a); }
static inline float uintBitsToFloat(uint u) { return asf(u); }
static inline uint floatBitsToUint(float f) { return asu(f); }
static vec2 unpackHalf2x16(uint u) { return vec2(half(u & 0xffff), half(u >> 16)); }
static uint packHalf2x16(vec2 v) { return pack(v.x, v.y); }
static inline float nmin(float a, float b) { return isnan(a) ? b : isnan(b) ? a : a < b || (a == b && signbit(a)) ? a : b; }
static inline float nmax(float a, float b) { return isnan(a) ? b : isnan(b) ? a : a > b || (a == b && !signbit(a)) ? a : b; }
static inline float nclamp(float x, float l, float h) { return nmin(nmax(x, l), h); }
static inline vec2 nclamp(vec2 x, vec2 l, vec2 h) { return vec2(nclamp(x.x, l.x, h.x), nclamp(x.y, l.y, h.y)); }
static inline float clamp(float x, double l, double h) { return nclamp(x, (float)l, (float)h); }
static inline uint min(uint a, uint b) { return a < b ? a : b; }
static inline uint max(uint a, uint b) { return a > b ? a : b; }
static inline int min(int a, int b) { return a < b ? a : b; }
static inline int max(int a, int b) { return a > b ? a : b; }
static inline float fma_(float a, float b, float c) { return fmaf(a, b, c); }
static inline float roundEven(float x) { return nearbyintf(x); }
static inline float inversesqrt(float x) { return (float)(1.0 / sqrt((double)x)); }
static inline float sin_(float x) { return (float)sin((double)x); }
static inline float cos_(float x) { return (float)cos((double)x); }
static inline float exp2_(float x) { return (float)exp2((double)x); }
static inline float log2_(float x) { return (float)log2((double)x); }
static inline uint U_(uint x) { return x; }
static inline uint U_(int x) { return (uint)x; }
static inline uint U_(bool x) { return x; }
static inline uint U_(u64 x) { return (uint)x; }
static inline uint U_(i64 x) { return (uint)x; }
static inline uint U_(float x) { return isnan(x) || x <= 0 ? 0 : x >= 4294967296.0f ? ~0u : (uint)x; }
static inline int I_(uint x) { return (int)x; }
static inline int I_(int x) { return x; }
static inline int I_(float x) { return isnan(x) ? 0 : x <= -2147483648.0f ? INT32_MIN : x >= 2147483648.0f ? INT32_MAX : (int)x; }
static inline int bitfieldExtract(int v, int o, int n) { return n <= 0 ? 0 : (int)((uint)v << (32 - o - n)) >> (32 - n); }
static inline uint bitfieldExtract(uint v, int o, int n) { return n <= 0 ? 0 : v << (32 - o - n) >> (32 - n); }
static inline uint brev(uint x) { uint r = 0; for (int i = 0; i < 32; i++) r |= (x >> i & 1) << (31 - i); return r; }
static inline uint bitfieldReverse(uint x) { return brev(x); }
static inline int bitCount(uint x) { return __builtin_popcount(x); }
static inline int findMSB(uint x) { return x ? 31 - __builtin_clz(x) : -1; }
static inline int findMSB(int x) { return findMSB((uint)(x < 0 ? ~x : x)); }

// ---- the model's helpers
static char why;   // the kind of value the last out() wrote
static inline void out(uint &d, uint v, char kind) { d = v, why = kind; }
static float satf(float x, int on) { return !on ? x : x > 0 ? (x < 1 ? x : 1.0f) : 0.0f; }   // a NaN gives 0
static float tozero(double x) {
    float f = (float)x;
    return fabs((double)f) > fabs(x) ? nextafterf(f, 0.0f) : f;
}
static uint farith(char op, uint a, uint b, uint c, float scale, int ftz, int sat, char rnd) {
    volatile float x = asf(a), y = asf(b), z = asf(c), r;
    if (ftz) x = flush(x), y = flush(y), z = flush(z);
    fesetround(rnd == 'Z' ? FE_TOWARDZERO : rnd == 'M' ? FE_DOWNWARD : rnd == 'P' ? FE_UPWARD : FE_TONEAREST);
    if (op == 'M') r = x * y;
    else if (op == 'A') r = x + y;
    else r = fmaf(x, y, z);
    if (scale != 1.0f) {   // one rounding, of the scaled product
        volatile double p = (double)x * (double)y * scale;
        r = (float)p;
    }
    fesetround(FE_TONEAREST);
    float v = r;
    if (ftz) v = flush(v);
    return asu(satf(v, sat));
}
static uint fmnmx(uint a, uint b, bool lower, int ftz) {
    float x = asf(a), y = asf(b);
    if (ftz) x = flush(x), y = flush(y);
    return asu(lower ? nmin(x, y) : nmax(x, y));
}
static float minmax(float a, float b, bool lower) { return lower ? nmin(a, b) : nmax(a, b); }
static float rnd(float x, char how) { return how == 'C' ? ceilf(x) : how == 'F' ? floorf(x) : how == 'T' ? truncf(x) : nearbyintf(x); }
static i64 f2i(float x, double lo, double hi) { return isnan(x) ? 0 : x <= lo ? (i64)lo : x >= hi ? (i64)hi : (i64)x; }
static uint mufu(const char *fn, uint a) {
    double x = flush(asf(a)), r;
    if (!strcmp(fn, "RCP")) r = 1.0 / x;
    else if (!strcmp(fn, "RSQ")) r = 1.0 / sqrt(x);
    else if (!strcmp(fn, "SQRT")) r = sqrt(x);
    else if (!strcmp(fn, "LG2")) r = log2(x);
    else if (!strcmp(fn, "EX2")) r = exp2(x);
    else { x = remainder(x, 1.0) * 6.283185307179586; r = fn[0] == 'S' ? sin(x) : cos(x); }
    return asu(flush((float)r));
}
static uint lut3(uint a, uint b, uint c, uint l) {
    uint r = 0;
    for (int i = 0; i < 32; i++) r |= (l >> ((a >> i & 1) << 2 | (b >> i & 1) << 1 | (c >> i & 1)) & 1) << i;
    return r;
}
static uint shf(uint low, uint shift, uint high, char way, int wrap, int sign, int hi) {
    u64 x = (u64)high << 32 | low;
    shift = wrap ? shift & 31 : shift < 32 ? shift : 32;
    x = way == 'L' ? x << shift : sign ? (u64)((i64)x >> shift) : x >> shift;
    return hi ? (uint)(x >> 32) : (uint)x;
}
static uint prmt_(uint a, uint sel, uint b) {
    unsigned char s[8]; memcpy(s, &a, 4), memcpy(s + 4, &b, 4);
    uint r = 0;
    for (int k = 0; k < 4; k++) {
        uint n = sel >> 4 * k & 15, v = s[n & 7];
        r |= (n & 8 ? (v & 128 ? 255u : 0u) : v) << 8 * k;
    }
    return r;
}
struct h2 { float lo, hi; };
static h2 h2of(uint u, int lo, int hi, int ab, int neg) {
    uint h[2] = {u & 0xffff, u >> 16};
    for (int k = 0; k < 2; k++) h[k] = (ab ? h[k] & 0x7fff : h[k]) ^ (neg ? 0x8000 : 0);
    return {half(h[lo]), half(h[hi])};
}

// ---- inputs and comparison
static u64 seed = 0x9e3779b97f4a7c15ull;
static u64 rnd64() { seed ^= seed << 13, seed ^= seed >> 7, seed ^= seed << 17; return seed * 0x2545f4914f6cdd1dull; }
static uint pick() {
    static const uint edge[] = {0, 1, 2, 3, 7, 8, 15, 16, 31, 32, 33, 63, 64, 0x7f, 0x80, 0xff, 0x100, 0x7fff, 0x8000, 0xffff, 0x10000,
        0x7ffffffe, 0x7fffffff, 0x80000000, 0x80000001, 0xfffffffe, 0xffffffff, 0x3f800000, 0xbf800000, 0x3f000000, 0xbf000000,
        0x3fc00000, 0x40200000, 0xc0200000, 0x7f7fffff, 0xff7fffff, 0x7f800000, 0xff800000, 0x7fc00000, 0x00800000, 0x007fffff,
        0x80800000, 0x4b800001, 0x4f000000, 0xcf000000, 0x4f800000, 0x477fff00, 0x3c003c00, 0x7c00fc00, 0x7e000001, 0x01000001,
        0xff000003, 0x55555555, 0xaaaaaaaa};
    u64 x = rnd64();
    switch (x >> 60 & 7) {
        case 0: case 1: case 2: return edge[(uint)x % (sizeof edge / sizeof *edge)];
        case 3: return (uint)x;
        case 4: return (uint)x >> (x >> 40 & 31);
        case 5: return asu((float)((int)(x & 0xffff) - 0x8000) * 0.0625f);
        default: return asu(ldexpf(1.0f + (float)(x & 0x7fffff) / 8388608.0f, (int)(x >> 32 & 31) - 16) * (x >> 50 & 1 ? -1 : 1));
    }
}
static bool sub(uint u) { return (u & 0x7f800000) == 0 && (u & 0x7fffff); }
static bool subh(uint h) { return (h & 0x7c00) == 0 && (h & 0x3ff); }
// 0 equal, else 1 + the index in KINDS
static int differ(uint a, uint b, char kind, bool nan_in, bool sub_in, bool rounded, bool scaled, float x0) {
    if (a == b) return 0;
    if (kind == 'h') {
        int w = 0;
        for (int s = 0; s < 32; s += 16) {
            uint p = a >> s & 0xffff, q = b >> s & 0xffff;
            if (p == q || (isnan(half(p)) && isnan(half(q)))) continue;
            int d = !(p << 1 & 0xffff) && !(q << 1 & 0xffff) ? 5 : nan_in ? 2 : sub_in || subh(p) || subh(q) ? 4 : 1;
            if (!w || d < w) w = d;
        }
        return w;
    }
    if (kind == 'u') return nan_in ? 2 : 1;
    float x = asf(a), y = asf(b);
    if (isnan(x) && isnan(y)) return 0;
    if (kind == 't' && fabsf(x - y) <= 4e-7f * (1 + 7 * fabsf(x0))) return 0;
    if (kind == 'a' && fabsf(x - y) <= 6e-7f * fabsf(y)) return 0;
    if (x == 0 && y == 0) return 5;
    if (sub_in || sub(a) || sub(b)) return 4;
    if (rounded && !isnan(x) && !isnan(y) && llabs((long long)(int)a - (long long)(int)b) <= 1) return 3;
    if (rounded && isinf(x) && fabsf(y) == 3.40282347e+38f) return 3;
    if (scaled && !isnan(y) && ((isinf(x) && fabsf(y) > 1e37f) || fabsf(y) < 1e-36f)) return 3;
    return nan_in ? 2 : 1;
}
"""


def helpers() -> str:
    from glsl import common  # noqa: PLC0415 (on the path set above)

    return "\n".join(f"static {fn}" for fn in (common.LOP3_FN, common.PRMT_FN))


def as_cpp(code: str) -> str:
    for a, b in ((r"\buint64_t\(", "(u64)("), (r"\bint64_t\(", "(i64)("), (r"\buint\(", "U_("), (r"(?<!u)\bint\(", "I_("),
                 (r"\bfloat\(", "(float)("), (r"\b(abs|sin|cos|exp2|log2|fma)\(", r"\1_("), (r"\.(xx|yy)\b", r".\1()"),
                 (r"\b(\d+\.\d+(?:e[-+]?\d+)?)(?![\df])", r"\1f"), (r"cb(\d+)\.d\[(\d+)\]\[(\d)\]", None)):  # fmt: skip
        code = re.sub(a, b or (lambda m: f"K({m[1]},{int(m[2]) * 16 + int(m[3]) * 4})"), code)
    code = re.sub(r"\b(ur|up|r|p)(\d+)\b(?!\()", r"S.\1[\2]", code)
    return code


def side_by_side(n: int, uses: int, where: tuple, glsl: str, ref: str) -> str:
    text = f"{where[3]} {where[4]}"
    ours = as_cpp(glsl)
    names = sorted(set(re.findall(r"S\.(ur|r)\[(\d+)\]", ours + ref)), key=str)
    preds = sorted(set(re.findall(r"S\.(up|p)\[(\d+)\]", ours + ref)))
    fill = " ".join(f"A.{k}[{i}] = pick();" for k, i in names) + " ".join(f" A.{k}[{i}] = rnd64() >> 63;" for k, i in preds)
    ins = " ".join(f"see(A.{k}[{i}]);" for k, i in names) + " " + " ".join(f"see({c});" for c in sorted(set(re.findall(r"K\(\d+,\d+\)", ours + ref))))
    x0 = next((f"asf(A.{k}[{i}])" for k, i in names if f"S.{k}[{i}]" in ref.split(", ", 1)[-1]), "0.0f")
    check = " ".join(f"note(differ(B.{k}[{i}], C.{k}[{i}], why, nan_in, sub_in, rounded, scaled, x0), B.{k}[{i}], C.{k}[{i}]);" for k, i in names)
    check += " ".join(f" note(B.{k}[{i}] != C.{k}[{i}] ? (nan_in ? 2 : 1) : 0, B.{k}[{i}], C.{k}[{i}]);" for k, i in preds)
    rounded, scaled = bool(re.search(r"\.(RZ|RM|RP)\b", where[3])), bool(re.search(r"\.[DM][248]\b", where[3]))
    quoted = text.replace("\\", "").replace('"', "'")
    shown = ", ".join(f"A.{k}[{i}]" for k, i in names) or "0u"
    return f"""
static void ours{n}(State &S) {{ (void)S; {ours} }}
static void model{n}(State &S) {{ (void)S; {ref} }}
static void test{n}(int cases) {{
    static State A, B, C; long bad[6] = {{0}}; uint got[6] = {{0}}, want[6] = {{0}}, in[6][8] = {{{{0}}}};
    const bool rounded = {str(rounded).lower()}, scaled = {str(scaled).lower()};
    for (int c = 0; c < cases; c++) {{
        for (int i = 0; i < 64; i++) k_words[i] = pick();
        {fill}
        B = A, C = A, why = 'u';
        ours{n}(B); model{n}(C);
        bool nan_in = false, sub_in = false;
        auto see = [&](uint u) {{ nan_in |= isnan(asf(u)) || isnan(half(u & 0xffff)) || isnan(half(u >> 16)); sub_in |= sub(u); }};
        {ins}
        float x0 = {x0}; (void)x0;
        auto note = [&](int d, uint g, uint w) {{
            if (d && !bad[d]++) {{ got[d] = g, want[d] = w; uint now[] = {{{shown}}};
                memcpy(in[d], now, sizeof now < sizeof in[d] ? sizeof now : sizeof in[d]); }} }};
        {check}
    }}
    for (int d = 1; d < 6; d++) if (bad[d]) {{
        printf("%d\\t%d\\t%ld\\t%08x\\t%08x\\t", {n}, d, bad[d], got[d], want[d]);
        for (int i = 0; i < 8 && i < {max(1, len(names))}; i++) printf("%08x ", in[d][i]);
        printf("\\n");
    }}
    (void)"{quoted}"; (void){uses};
}}"""


def build_and_run(job: tuple[int, list[tuple[int, str]], int]) -> str:
    part, tests, cases = job
    cc = shutil.which("g++") or shutil.which("clang++")
    if not cc:
        raise SystemExit("alu_diff: no C++ compiler")
    with tempfile.TemporaryDirectory(prefix="alu_diff") as tmp:
        src, exe = Path(tmp, f"p{part}.cpp"), Path(tmp, f"p{part}")
        calls = "\n".join(f"    test{n}({cases});" for n, _ in tests)
        src.write_text(SHIM + helpers() + "".join(c for _, c in tests) + f"\nint main() {{\n{calls}\n}}\n")
        flags = ["-O1", "-w", "-frounding-math", "-ffp-contract=off", "-fsanitize=shift", "-fsanitize-recover=shift"]
        r = subprocess.run([cc, *flags, str(src), "-o", str(exe), "-lm"], capture_output=True, text=True, check=False)
        if r.returncode:
            raise SystemExit(f"alu_diff: part {part} does not build:\n" + "\n".join(r.stderr.splitlines()[:20]))
        r = subprocess.run([str(exe)], capture_output=True, text=True, check=False)
        if r.returncode:
            raise SystemExit(f"alu_diff: part {part} died ({r.returncode}): {r.stderr[-400:]}")
        shifts = Counter(re.sub(r"^.*error: ", "", ln) for ln in r.stderr.splitlines() if "runtime error" in ln)
        return r.stdout + "".join(f"shift\t{k}\t{v}\n" for k, v in shifts.items())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--op", default="", help="only the mnemonics this regex matches")
    ap.add_argument("--cases", type=int, default=20000, help="inputs a form (default %(default)s)")
    ap.add_argument("--kinds", default="value,nan", help="differences that fail (default %(default)s)")
    ap.add_argument("--shaders", type=Path, default=ROOT / "build/shaders")
    ap.add_argument("--census", type=Path, default=ROOT / "build/shader_census")
    ap.add_argument("--spec", type=Path, default=ROOT / "build/sm86/instructions.json")
    args = ap.parse_args()
    from glsl import core  # noqa: PLC0415
    import program  # noqa: PLC0415

    with (args.shaders / "index.csv").open() as f:
        jobs = [(r["sha1"], r["stage"], str(args.census)) for r in csv.DictReader(f)]
    jobs = [j for j in jobs if Path(args.census, f"{j[0]}.sass").is_file()]
    forms: dict[str, list] = {}
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        for part in pool.map(scan, jobs, chunksize=64):
            for k, (n, where) in part.items():
                forms.setdefault(k, [0, where])[0] += n
    if args.op:
        forms = {k: v for k, v in forms.items() if re.search(args.op, v[1][3])}

    dec = program.Decoder(args.spec)
    tests, unknown, refused, table = [], defaultdict(int), defaultdict(int), []
    for uses, where in sorted(forms.values(), key=lambda v: -v[0]):
        sha, stage, pc, mnemonic, text = where
        code = (args.shaders / f"{sha}.code").read_bytes()
        at = pc + (0 if stage == "cs" else program.SPH_SIZE)
        i = dec.program(code[at : at + 16], "cs")[1][0]
        i.pc = pc
        try:
            glsl = core.Builder(None, "cs").insn(i)
        except Exception as e:  # noqa: BLE001 (what the translator refuses is reported, whatever it raises)
            refused[f"{mnemonic}: {e}"] += uses
            continue
        t = Text(mnemonic, text)
        try:
            ref = model(t)
            if left := set(t.mods) - t.used:
                raise Unknown(f"modifiers {sorted(left)}")
        except (Unknown, KeyError, IndexError) as e:
            unknown[f"{mnemonic} {text}: {e}"] += uses
            continue
        tests.append((len(table), side_by_side(len(table), uses, where, glsl, ref)))
        table.append((uses, where, glsl))
    size = max(1, len(tests) // (4 * (os.cpu_count() or 1)))
    parts = [(k, tests[k : k + size], args.cases) for k in range(0, len(tests), size)]
    fails, by_kind = 0, defaultdict(list)
    with ProcessPoolExecutor(os.cpu_count()) as pool:
        for text in pool.map(build_and_run, parts):
            for line in text.splitlines():
                f = line.split("\t")
                if f[0] == "shift":
                    by_kind["shift"].append((int(f[2]), f[1]))
                else:
                    by_kind[KINDS[int(f[1]) - 1]].append((table[int(f[0])], int(f[2]), f[3], f[4], f[5]))
    print(f"{len(tests)} forms of {len({t[1][3] for t in table})} instructions ({sum(t[0] for t in table):,} uses), {args.cases} inputs each")
    for kind in KINDS:
        rows = sorted(by_kind[kind], key=lambda r: -r[0][0])
        if not rows:
            continue
        print(f"\n{kind}: {len(rows)} forms, {sum(r[0][0] for r in rows):,} uses")
        fails += len(rows) if kind in args.kinds.split(",") else 0
        seen: Counter[str] = Counter()
        for (uses, where, glsl), n, got, want, inputs in rows:
            seen[where[3]] += 1
            if seen[where[3]] <= 2:
                print(f"  {uses:>7,}  {where[3]} {where[4]}   {n / args.cases:.1%}: {got}, not {want}, from {inputs}\n           {glsl}")
        if more := {k: v - 2 for k, v in seen.items() if v > 2}:
            print("           and " + ", ".join(f"{v} more of {k}" for k, v in more.items()))
    for n, text in by_kind["shift"]:
        print(f"shift: {text} ({n})")
    for title, d in (("the model does not know", unknown), ("the translator refuses", refused)):
        if d:
            print(f"\n{title}: {len(d)} forms, {sum(d.values()):,} uses")
            for k, v in sorted(d.items(), key=lambda kv: -kv[1])[:25]:
                print(f"  {v:>7,}  {k}")
    return 1 if fails or unknown else 0


if __name__ == "__main__":
    raise SystemExit(main())
