"""Who reads or writes a field, per function, from the binary alone: direct accesses [R, #OFF], the fields of a pointer
loaded from [R, #VIA], or of the pointer a virtual call through vtable slot offset VCALL returns.

Why: a census of the consumers of a value (the ModuleSystem's step record and its interval, fps-libres) has to see the
whole game, not the code one run happens to execute (Adrià 19/11/2026: censuses are static; the perf watchpoints of
lhzwp/lhzwp2 missed every writer). The pointer is followed inside one function only: through register copies, until
the register is redefined or a call clobbers it (x0-x18); spills to the stack and copies into other objects are not
followed, so a consumer that receives the value as an argument shows up as a caller of one listed here.

Usage: uv run tools/analisis/bin/fields.py --off 0x50c [--off 0x214]              direct [R, #OFF]
       uv run tools/analisis/bin/fields.py --via 0x58 --field 0 --field 4 --field 8   fields of P = [R, #0x58]
       uv run tools/analisis/bin/fields.py --vcall 0x1a8 --field 8                  fields of x0 after blr via [vt, #0x1a8]
       uv run tools/analisis/bin/fields.py --arg 1 --funcs F --field 8             fields of argument x1 from each entry
       uv run tools/analisis/bin/fields.py --global main+0x3801328 --field 8       fields of the object a global points to
       [--list] every site; [--game 190] the version's files, or [--exefs DIR] [--db DB]

--global is for a manager or a table the code reaches through a pointer in the data, straight or through its GOT entry
(who uses the 24 racers, 01/01/2027: four scripts by hand until one saw them all). It starts at each reference to the
pointer; the references it could not follow to a load are listed at the end, to read by hand.
"""

import argparse
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from capstone.arm64 import ARM64_OP_MEM, ARM64_OP_REG

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT / "recomp")]
from nso import Nso  # noqa: E402
from version_files import game_args, game_files  # noqa: E402

LDR_X = 0xF9400000  # ldr x, [R, #imm]: opcode under the mask 0xFFC00000
CLOBBER = {f"x{i}" for i in range(19)}


def reg64(name: str) -> str:
    return "x" + name[1:] if name[0] in "wx" and name[1:].isdigit() else name


def pointer_loads(words: np.ndarray, off: int) -> np.ndarray:
    """Word indexes of LDR Xt, [Rn, #off]."""
    return np.nonzero(words & 0xFFFFFC00 & ~np.uint32(0x3E0) == LDR_X | off // 8 << 10)[0] if off % 8 == 0 else np.empty(0, int)


def accesses(words: np.ndarray, off: int) -> np.ndarray:
    """Word indexes of every load or store that touches [Rn, #off]: unsigned or unscaled offset, or either half of a
    pair, of any size, vectors included. By encoding, so only the hits are disassembled: the functions of a few common
    opcodes were read whole instead, 18 s a question, and a field reached only through a pair, a 128-bit store or an
    unscaled offset was missing from the list (11 of 111 sites of +0xe9, 47 of 1775 of +0x310, 02/01/2027)."""
    def those(mask: int, value: int) -> tuple[np.ndarray, np.ndarray]:
        at = np.nonzero(words & np.uint32(mask) == value)[0]
        return at, words[at].astype(np.int64)

    at, w = those(0x3B000000, 0x39000000)  # unsigned offset, in units of the access
    scale = np.where((w >> 26 & 1) & (w >> 23 & 1), 4, w >> 30)
    found = [at[(w >> 10 & 0xFFF) << scale == off]]
    if off < 256:
        found.append(those(0x3B3FFC00, 0x38000000 | off << 12)[0])
    at, w = those(0x3A000000, 0x28000000)  # pairs: a signed offset, in units of one of the two
    first = (w >> 15 & 0x7F ^ 0x40) - 0x40
    each = np.where(w >> 26 & 1, 2 + (w >> 30), np.where(w >> 30 == 2, 3, 2))
    found.append(at[(first << each == off) | (first + 1 << each == off)])
    return np.sort(np.concatenate(found))


def mem_access(ins) -> tuple[str, int, str] | None:
    """(base register, displacement, 'ld'/'st' + size) of a load or store, or None."""
    m = ins.mnemonic
    if not (m.startswith("ld") or m.startswith("st")) or m.startswith(("ldx", "stx", "lda", "stl")):
        return None
    mems = [o for o in ins.operands if o.type == ARM64_OP_MEM]
    if not mems or ins.writeback:
        return None
    base = reg64(ins.reg_name(mems[0].mem.base))
    return base, mems[0].mem.disp, f"{m} {ins.reg_name(ins.operands[0].reg)}"


def defs(ins) -> list[str]:
    """Registers an instruction writes (64-bit names)."""
    _, written = ins.regs_access()
    return [reg64(ins.reg_name(r)) for r in written]


def got_entries(img: bytes, data: tuple[int, int], off: int) -> list[int]:
    """Offsets of the data words that hold the address of `off`: its GOT entries."""
    lo = data[0] + 7 & ~7
    words = np.frombuffer(img[lo : lo + (data[0] + data[1] - lo) // 8 * 8], dtype="<u8")
    return [lo + 8 * int(i) for i in np.nonzero(words == off)[0]]


def object_fields(code, steps: int, fields: list[int]) -> tuple[list[tuple[int, str]], bool]:
    """The accesses to `fields` of the object whose pointer the first instruction goes for, `steps` loads away from
    what it writes, and whether the object was reached at all. Linear, to the end of `code`."""
    left: dict[str, int] = {}  # register -> loads left to the object (0: it holds the object)
    out: list[tuple[int, str]] = []
    reached = False
    for n, ins in enumerate(code):
        if n == 0:
            left = {r: steps - ins.mnemonic.startswith("ldr") for r in defs(ins)}
            continue
        acc = mem_access(ins)
        new: dict[str, int] = {}
        if acc and acc[0] in left:
            if left[acc[0]] == 0:
                reached = True
                size = 8 if acc[2].split()[1][0] in "xd" else 4
                span = size * (2 if acc[2].startswith(("ldp", "stp")) else 1)
                out += [(ins.address, f"{acc[2]}, [P, #{acc[1]:#x}]") for f in fields if acc[1] <= f < acc[1] + span]
            elif acc[1] == 0 and acc[2].startswith("ldr x"):
                new = {acc[2].split()[1]: left[acc[0]] - 1}
        elif ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == ARM64_OP_REG:
            if (src := reg64(ins.reg_name(ins.operands[1].reg))) in left:
                new = {reg64(ins.reg_name(ins.operands[0].reg)): left[src]}
        gone = set(defs(ins)) | (CLOBBER if ins.mnemonic.startswith("bl") else set())
        left = {r: k for r, k in left.items() if r not in gone} | new
        if not left:
            break
    return out, reached


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--off", type=lambda s: int(s, 0), action="append", default=[])
    ap.add_argument("--via", type=lambda s: int(s, 0))
    ap.add_argument("--vcall", type=lambda s: int(s, 0))
    ap.add_argument("--ret", type=lambda s: int(s.split("+")[-1], 0), help="main+OFF: fields of x0 after bl OFF")
    ap.add_argument("--arg", type=int, help="fields of argument register xN from each function's entry (with --funcs)")
    ap.add_argument("--field", type=lambda s: int(s, 0), action="append", default=[])
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--funcs", type=Path, help="only these functions: a file of main+0xOFF, one per line")
    ap.add_argument("--global", dest="glob", type=lambda s: int(s.split("+")[-1], 0), help="main+OFF: a pointer in the data")
    game_args(ap)
    a = ap.parse_args()
    a.db, a.exefs = game_files(a)
    db = sqlite3.connect(a.db)
    base, text_lo, text_hi = db.execute("SELECT base, text_lo, text_hi FROM module WHERE name='main'").fetchone()
    nso = Nso(str(a.exefs / "main"))
    img = bytes(nso.image)
    words = np.frombuffer(img[text_lo - base : (text_hi - base) // 4 * 4], dtype="<u4")
    funcs = db.execute("SELECT addr, end FROM func WHERE module='main' ORDER BY addr").fetchall()
    starts = np.array([f[0] for f in funcs], dtype=np.int64)
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    cs.detail = True

    def func_of(addr: int) -> tuple[int, int] | None:
        k = int(np.searchsorted(starts, addr, side="right")) - 1
        return funcs[k] if k >= 0 and funcs[k][1] > addr else None

    sites: dict[int, list[tuple[int, str]]] = defaultdict(list)
    lost: list[int] = []
    if a.glob is not None:
        for off, steps in [(a.glob, 1), *((g, 2) for g in got_entries(img, nso.data, a.glob))]:
            for (site,) in db.execute("SELECT DISTINCT site FROM ref WHERE target=?", (base + off,)).fetchall():
                if not (f := func_of(site)):
                    continue
                found, reached = object_fields(cs.disasm(img[site - base : f[1] - base], site), steps, a.field)
                sites[f[0]] += [s for s in found if s not in sites[f[0]]]
                if not reached:
                    lost.append(site)
        sites = defaultdict(list, {f: sorted(s) for f, s in sites.items() if s})
        fs = set()
    elif a.arg is not None:
        if not a.funcs:
            sys.exit("--arg needs --funcs")
        fs = {func_of(base + int(t.split("+")[-1], 16)) for t in a.funcs.read_text().split()} - {None}
    elif a.ret is not None:
        callers = db.execute("SELECT DISTINCT site FROM call WHERE target=?", (base + a.ret,)).fetchall()
        fs = {func_of(c) for (c,) in callers} - {None}
    elif a.off:
        fs = set()
        for off in a.off:
            for i in accesses(words, off):
                addr = text_lo + 4 * int(i)
                acc = next((mem_access(ins) for ins in cs.disasm(words[i].tobytes(), addr)), None)
                if acc and (f := func_of(addr)):
                    half = "" if acc[1] == off else f" (pair at {acc[1]:#x})"
                    sites[f[0]].append((addr, f"{acc[2]}{half}, [{acc[0]}, #{off:#x}]"))
        sites = defaultdict(list, {f: sorted(s) for f, s in sites.items()})
    else:
        fs = {func_of(text_lo + 4 * int(i)) for i in pointer_loads(words, a.via if a.via is not None else a.vcall)} - {None}
    if a.funcs:
        only = {base + int(t.split("+")[-1], 16) for t in a.funcs.read_text().split()}
        fs = {f for f in fs if f[0] in only}
        sites = defaultdict(list, {f: s for f, s in sites.items() if f in only})
    for f0, f1 in sorted(fs):
        code = img[f0 - base : f1 - base]
        tracked: set[str] = {f"x{a.arg}"} if a.arg is not None else set()  # registers holding the followed pointer
        vslot: set[str] = set()  # registers holding a function pointer loaded from [vt, #vcall]
        for ins in cs.disasm(code, f0):
            acc = mem_access(ins)
            if acc and acc[0] in tracked and acc[1] in a.field:
                sites[f0].append((ins.address, f"{acc[2]}, [P, #{acc[1]:#x}]"))
            new_t: set[str] = set()
            if a.via is not None and acc and acc[2].startswith("ldr x") and acc[1] == a.via:
                new_t = {reg64(ins.reg_name(ins.operands[0].reg))}
            if a.vcall is not None and acc and acc[2].startswith("ldr x") and acc[1] == a.vcall:
                vslot.add(reg64(ins.reg_name(ins.operands[0].reg)))
            if ins.mnemonic == "mov" and len(ins.operands) == 2 and ins.operands[1].type == ARM64_OP_REG:
                if reg64(ins.reg_name(ins.operands[1].reg)) in tracked:
                    new_t = {reg64(ins.reg_name(ins.operands[0].reg))}
            called_v = (
                ins.mnemonic in ("blr", "blraa", "blraaz", "blrab", "blrabz")
                and reg64(ins.reg_name(ins.operands[0].reg)) in vslot
            )
            called_r = a.ret is not None and ins.mnemonic == "bl" and ins.operands[0].imm == base + a.ret
            if ins.mnemonic.startswith("bl"):
                tracked -= CLOBBER
                vslot -= CLOBBER
            for r in defs(ins):
                tracked.discard(r)
                if not (a.vcall is not None and acc and acc[1] == a.vcall):
                    vslot.discard(r)
            tracked |= new_t
            if called_v or called_r:
                tracked.add("x0")
    per_field: dict[str, int] = defaultdict(int)
    for f0, lst in sites.items():
        for k in {s.split(", ")[-1] + " " + s.split()[0] for _, s in lst}:
            per_field[k] += 1
    print(f"{len(sites)} functions;", ", ".join(f"{k}: {n}" for k, n in sorted(per_field.items())))
    for f0, lst in sorted(sites.items()):
        print(f"  main+{f0 - base:#x}  {len(lst)}")
        if a.list:
            for addr, s in lst:
                print(f"      main+{addr - base:#x}  {s}")
    if lost:
        print(f"not followed to the object ({len(lost)}):", " ".join(f"main+{s - base:#x}" for s in sorted(lost)))


if __name__ == "__main__":
    main()
