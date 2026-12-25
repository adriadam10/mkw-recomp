#!/usr/bin/env python3
"""Full call chains of a Windows slow-frame dump (MKW_PROFILE_SLOW=<ms>: PROFILE.f<frame>), thread by thread.

Why: prof_win.py sums what each thread ran; a frame lost to a wait needs the opposite, who waits for whom. With --in, the
threads that pass through one function: the ones stopped at a lock, then the one that holds it, then the ones it waits
for (the race load, 25/12/2026: six workers at the resource mutex, its holder waiting for a loader inside a file read).

Usage: uv run tools/analisis/windows/prof_chain.py PROFILE.f1598 [--in main+0x43cfc0] [--top 3] [--depth 24]
                                                   [--bin-dir build/dist/windows]
  --in: a guest function (main+0x43cfc0, f_700043cfc0) or one of ours (plat_file_pread). The binaries must be the ones that ran.
"""

import argparse
import re
from collections import Counter
from pathlib import Path

import prof_win


def function(name: str) -> str:
    """The name a chain shows for main+0xADDR; any other name as it is."""
    m = re.fullmatch(r"main\+0x([0-9a-f]+)", name)
    return f"f_{0x7000000000 + int(m[1], 16):x}" if m else name


def chains(path: Path, bin_dir: Path) -> dict[int, list[list[str]]]:
    """Every sample of each thread, as the names of its chain, innermost first."""
    modules: list[tuple[int, int, str]] = []
    stacks: list[tuple[int, list[int]]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        w = line.split()
        if w and w[0] == "module":
            modules.append((int(w[1], 16), int(w[2], 16), " ".join(w[3:])))
        elif w and w[0] == "tstack":
            stacks.append((int(w[1]), [int(x, 16) for x in w[3:]]))
    names = prof_win.Names(modules, bin_dir)
    names.resolve({rip for _, s in stacks for rip in s})
    out: dict[int, list[list[str]]] = {}
    for tid, s in stacks:
        out.setdefault(tid, []).append([names.cache[rip] for rip in s])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("profile", type=Path)
    ap.add_argument("--in", dest="inside", help="only the samples that pass through this function")
    ap.add_argument("--top", type=int, default=3, help="chains per thread")
    ap.add_argument("--depth", type=int, default=24, help="frames per chain")
    ap.add_argument("--bin-dir", type=Path, default=prof_win.ROOT / "build/dist/windows")
    a = ap.parse_args()
    want = function(a.inside) if a.inside else None
    rows = []
    for tid, samples in chains(a.profile, a.bin_dir).items():
        hit = [s for s in samples if not want or want in s]
        if hit:
            rows.append((sum(s[0] not in prof_win.WAITS for s in hit), len(hit), len(samples), tid, hit))
    for running, n, total, tid, hit in sorted(rows, key=lambda r: r[:4], reverse=True):
        print(f"thread {tid}: {n} of {total} samples, {running} running")
        for chain, k in Counter(" < ".join(s[: a.depth]) for s in hit).most_common(a.top):
            print(f"  {k:4} {chain}")
    if not rows:
        raise SystemExit(f"no sample passes through {want}")


if __name__ == "__main__":
    main()
