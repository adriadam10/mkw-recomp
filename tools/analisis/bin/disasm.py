"""Disassembly of one function of main, sdk or subsdk0, with call targets and PLT imports named from the binary DB.

Why: the last resort when q.py is not enough (argument meaning, a field offset). One function at a time, with names,
so it costs few tokens.

Usage: uv run tools/analisis/bin/disasm.py MODULE+0xOFFSET|MODULE+0xFROM..0xTO... [--count N] [--game 190]
                                          [--exefs DIR] [--db DB]
The function is the one containing the address (build/bindb.sqlite); --count disassembles N instructions from the
address instead, and FROM..TO a stretch. Several places are printed one after another. --game 100, 180 or 190 takes
that version's database and copy (version_files.py): without it the two paths were typed 49 times on 28/12/2026, and
the tool was rewritten six times in a day for 1.9.0.
"""

import argparse
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/analisis/bin")]
from nso import Nso
from version_files import NAMES, version_files


def demangle(names: list[str]) -> list[str]:
    out = subprocess.run(
        ["c++filt"], input="\n".join(names), capture_output=True, text=True, check=True
    ).stdout.splitlines()
    return out if len(out) == len(names) else names


def span(db: sqlite3.Connection, base: int, where: str, count: int | None) -> tuple[int, int]:
    """Addresses of 0xOFFSET (its function, or count instructions from it) or of 0xFROM..0xTO."""
    first, _, last = where.partition("..")
    lo = base + int(first, 16)
    if last:
        return lo, base + int(last, 16)
    if count:
        return lo, lo + 4 * count
    row = db.execute(
        "SELECT addr, end FROM func WHERE addr<=? AND end>? ORDER BY addr DESC LIMIT 1", (lo, lo)
    ).fetchone()
    return row or sys.exit(f"{where}: in no function; --count N or FROM..TO disassembles from the address")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("addr", nargs="+")
    ap.add_argument("--count", type=int)
    ap.add_argument("--game", type=int, choices=NAMES, help="a version's database and copy")
    ap.add_argument("--exefs", type=Path)
    ap.add_argument("--db", type=Path, help="1.8.0: build/bindb-180.sqlite")
    a = ap.parse_args()
    db_path, exefs = ROOT / "build/bindb.sqlite", Path(os.environ.get("MKW_GAME", "game")) / "exefs"
    if a.game:
        db_path, exefs = version_files(a.game)
    exefs = a.exefs or exefs
    db = sqlite3.connect(a.db or db_path)
    base = {m: b for m, b in db.execute("SELECT name, base FROM module")}
    names = {}
    for t, n in db.execute("SELECT addr, name FROM plt WHERE name IS NOT NULL"):
        names[t] = n
    for t, n in db.execute("SELECT addr, name FROM func WHERE name IS NOT NULL AND name != ''"):
        names.setdefault(t, n)
    images: dict[str, bytes] = {}
    for where in a.addr:
        mod, _, offsets = where.partition("+")
        lo, hi = span(db, base[mod], offsets, a.count)
        if mod not in images:
            images[mod] = bytes(Nso(str(exefs / mod)).image)
        show(mod, lo, hi, images[mod], base, names)


def show(mod: str, lo: int, hi: int, img: bytes, base: dict[str, int], names: dict[int, str]) -> None:
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    rows = list(md.disasm(img[lo - base[mod] : hi - base[mod]], lo))
    targets = {}
    for i in rows:
        if i.mnemonic in ("bl", "b") and i.op_str.startswith("#"):
            t = int(i.op_str[1:], 16)
            if t in names:
                targets[t] = names[t]
    dem = dict(zip(targets, demangle(list(targets.values()))))
    print(f"{mod}+{lo - base[mod]:#x}..{hi - base[mod]:#x}")
    for i in rows:
        note = ""
        if i.mnemonic in ("bl", "b") and i.op_str.startswith("#"):
            t = int(i.op_str[1:], 16)
            m = next((k for k, v in base.items() if v <= t < v + 0x10000000), mod)
            note = f"  ; {m}+{t - base[m]:#x} {dem.get(t, '')}"
        print(f"  {i.address - base[mod]:#9x}  {i.mnemonic:8} {i.op_str}{note}")


if __name__ == "__main__":
    main()
