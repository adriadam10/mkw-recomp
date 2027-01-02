#!/usr/bin/env python3
"""Map dump hashes (FNV-1a 64 of the SPIR-V bytes, vk_dump.c shader_hash) to program keys in build/spirv.

Why the index: every question hashed the whole folder in Python, past the 30 s of a command (02/01/2027), and a parallel
copy was written by hand. The hashes are kept beside the folder (build/spirv.fnv.tsv: name, size, mtime, hash), and only
files that are new or changed are hashed, between the cores.

Usage: uv run tools/shaders/spv_fnv.py HASH... [--dir build/spirv]     prints "HASH KEY" per program found; exit 1 when one
                                                                     is missing (HASH also as sh_<hash>.spv)
"""

from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]


def fnv(path: str) -> str:
    h = 0xCBF29CE484222325
    for b in Path(path).read_bytes():
        h = ((h ^ b) * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return f"{h:016x}"


def hashes(folder: Path) -> dict[str, str]:
    """{file name: hash} of the folder's .spv, from its index; the index is written again when something changed."""
    index = folder.with_name(folder.name + ".fnv.tsv")
    known = {}
    if index.is_file():
        for line in index.read_text(encoding="utf-8").splitlines():
            name, size, mtime, h = line.split("\t")
            known[name, size, mtime] = h
    with os.scandir(folder) as it:
        now = sorted((e.name, str(e.stat().st_size), str(e.stat().st_mtime_ns)) for e in it if e.name.endswith(".spv"))
    new = [k for k in now if k not in known]
    if new:
        with ProcessPoolExecutor() as pool:
            known |= zip(new, pool.map(fnv, [str(folder / k[0]) for k in new], chunksize=16))
    if new or len(known) != len(now):
        part = index.with_name(f"{index.name}.{os.getpid()}")
        part.write_text("".join("\t".join((*k, known[k])) + "\n" for k in now), encoding="utf-8")
        part.replace(index)
    return {k[0]: known[k] for k in now}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("hash", nargs="+")
    ap.add_argument("--dir", type=Path, default=ROOT / "build/spirv")
    a = ap.parse_args()
    want = [re.sub(r"^sh_|\.spv$", "", h).lower() for h in a.hash]
    found: dict[str, list[str]] = {}
    for name, h in hashes(a.dir).items():
        found.setdefault(h, []).append(name.removesuffix(".spv"))
    for h in want:
        print(f"{h} {' '.join(found.get(h, ['not in ' + str(a.dir)]))}")
    return 0 if all(h in found for h in want) else 1


if __name__ == "__main__":
    sys.exit(main())
