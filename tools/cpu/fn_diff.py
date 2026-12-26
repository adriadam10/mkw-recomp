#!/usr/bin/env python3
"""Whole functions of the game, as the build compiled them, against Unicorn: same registers and memory in, same out.

Why: lift_game_diff.py checks every instruction shape alone, and nothing checked what the lifter does between them: the
branches, the flags it leaves out as dead, the registers it keeps in locals and writes back at each return, the calls
between lifted functions, and clang's own work on the result. This runs the objects of the build (build/obj/libmain.a),
so it takes no compilation and answers in a minute, without the game.

A case is a function on random registers and an arena full of pointers to itself, floats and small numbers. Unicorn runs
it first; one that leaves the arena, writes the game's globals, calls the runtime or runs over 20 000 instructions is
dropped and counted. Functions the patch table changes (recomp/patches-*.txt) differ on purpose: with their switch at 0
they run the game's own code, and one without a switch is listed as such.

Usage: uv run --with unicorn --with lz4 tools/cpu/fn_diff.py [--exefs game/exefs] [--generated build/generated]
           [--objects build/obj] [--module main] [--cases 12] [--seed 1] [--only ADDRESS]...
  --exefs, --generated and --objects have to be of the same game version. Exit code 1 when a function differs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/build"), str(ROOT / "tools/cpu")]


def build_driver(
    out: Path, functions: dict[int, bool], images: list[tuple[int, int, int, Path]], objects: list[Path]
) -> Path:
    """The driver linked with the lifted functions in objects ({address: whether to compare it}, the rest only called);
    images: base, size, bytes of its zeroed variables (at the end) and file of each module, relocated."""
    import unicorn

    uni = Path(unicorn.__file__).parent
    lib = next(p for p in sorted((uni / "lib").iterdir()) if p.name.startswith("libunicorn.so"))
    table = "".join(f"void f_{a:x}(Cpu *);\n" for a in functions)
    table += "static const struct { uint64_t address; GuestFn fn; int check; } g_fns[] = {\n"
    table += "".join(f"{{{a:#x}ull, f_{a:x}, {check:d}}},\n" for a, check in sorted(functions.items()))
    table += f"}};\nstatic const int g_fn_count = {len(functions)};\n"
    table += (
        "typedef struct { uint64_t base, size, bss; const char *file; } Image;\nstatic const Image g_images[] = {\n"
    )
    table += "".join(
        f'{{{base:#x}ull, {size:#x}, {bss:#x}, "{file.resolve()}"}},\n' for base, size, bss, file in images
    )
    table += f"}};\nenum {{ IMAGES = {len(images)} }};\n"
    (out / "fn_table.h").write_text(table, encoding="utf-8")
    exe = out / "fn_diff"
    cmd = ["clang", "-O1", "-march=x86-64-v2", "-fno-strict-aliasing", "-Wall", f"-I{out}", f"-I{ROOT / 'runtime/cpu'}"]
    # v2 for the driver, whatever the objects are: fma.c then holds the fma that the lifted code of a build for CPUs
    # without FMA calls (build.py --cpu noavx2), where the C library's would hide it
    sources = [str(ROOT / "tools/cpu/fn_diff.c"), str(ROOT / "runtime/cpu/fma.c")]
    cmd += [f"-I{uni / 'include'}", *sources, *map(str, objects), str(lib)]
    cmd += [f"-Wl,-rpath,{lib.parent}", "-fuse-ld=lld", "-no-pie", "-lm", "-o", str(exe)]
    subprocess.run(cmd, check=True)
    return exe


def run_driver(exe: Path, cases: int, seed: int, workers: int = 0) -> tuple[dict[int, str], list[int]]:
    """{function: what differs}, and the sums: functions compared, different, cases equal, dropped, indirect."""
    import resource  # no such module on Windows, where the tests import this file

    # A crash would dump the 64 GiB of the page mark table
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    cmd = [str(exe), str(workers or os.cpu_count() or 4), str(cases), str(seed)]
    r = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if r.returncode:
        sys.exit(f"fn_diff: a worker of the driver died\n{r.stderr[-2000:]}")
    bad = {int(m[1], 16): m[2] for m in re.finditer(r"^BAD (0x[0-9a-f]+) (.*)$", r.stdout, re.M)}
    sums = [[int(x) for x in m.split()] for m in re.findall(r"^SUM (.*)$", r.stdout, re.M)]
    return bad, [sum(c) for c in zip(*sums, strict=True)]


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--exefs", type=Path, default=ROOT / "game/exefs")
    p.add_argument("--generated", type=Path, default=ROOT / "build/generated")
    p.add_argument("--objects", type=Path, default=ROOT / "build/obj", help="where libmain.a and libsdk.a are")
    p.add_argument("--module", default="main", choices=("main", "sdk"))
    p.add_argument("--cases", type=int, default=12)
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--only", action="append", type=lambda s: int(s, 16), help="a function's address")
    p.add_argument("--out", type=Path, default=ROOT / "build/fn_diff")
    a = p.parse_args()
    from lifted_fn import images
    from nso import Nso

    layout = json.loads((a.generated / "layout.json").read_text(encoding="utf-8"))
    bases = {m["name"]: (int(m["base"], 16), int(m["size"], 16)) for m in layout if m["name"] in ("main", "sdk")}
    a.out.mkdir(parents=True, exist_ok=True)
    images(a.exefs, bases, a.out)
    libs = [a.objects / f"lib{m}.a" for m in bases]
    names = subprocess.run(["nm", "--defined-only", *map(str, libs)], capture_output=True, text=True, check=True).stdout
    first, size = bases[a.module]
    every = {int(x, 16) for x in re.findall(r" [Tt] f_([0-9a-f]+)$", names, re.M)}
    functions = {f: first <= f < first + size and (not a.only or f in a.only) for f in every}
    bss = {m: size - sum(Nso(str(a.exefs / m)).data) for m, (_, size) in bases.items()}
    exe = build_driver(a.out, functions, [(*b, bss[m] & ~7, a.out / f"{m}.bin") for m, b in bases.items()], libs)
    bad, (compared, _, equal, dropped, indirect) = run_driver(exe, a.cases, a.seed)
    for f, why in sorted(bad.items()):
        print(f"DIFFERENT {a.module}+{f - first:#x}: {why}")
    print(f"{sum(functions.values())} functions, {compared} compared, {len(bad)} different; cases: {equal} equal, "
          f"{dropped} dropped by Unicorn, {indirect} calling the runtime")  # fmt: skip
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
