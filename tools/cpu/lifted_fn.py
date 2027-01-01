#!/usr/bin/env python3
"""One function of the game out of the generated C, runnable without the game: to compare a native version with it, bit
for bit, and to time both.

Why: a game function rewritten in C (runtime/core/boot/path_score.c, #1326's long frame) has to give the console's bits.
The lifted code is checked against Unicorn (lift_game_diff.py), and running it takes no emulator: two million calls
in a minute, with the time per call the game pays. It takes the function and all it calls from build/generated*, with
the main and sdk images relocated at their addresses, and builds them with a C harness of yours.

The harness includes "lifted_fn.h" and calls:
  game_init()                 maps the images, the page-mark table and a guest stack; once, first
  game_call(Cpu *c, address)  runs the lifted function: arguments in c->x[] and c->v[], the result left there
Guest memory is host memory: an object the function reads is a C struct with its layout, its address a pointer to it, and
the game's globals are at main's address (*(uint64_t *)0x70037fb190). An indirect call to a function outside the set
stops with its address: add it with another FUNCTION. Run what allocates with `ulimit -c 0`: a crash would dump the
64 GiB of the mark table (22/12/2026: minutes of every core).

Usage: uv run tools/cpu/lifted_fn.py FUNCTION... --harness H.c --exefs GAME/exefs --generated build/generated-190
           [--out build/lifted] [--include DIR]... [--run ARGS...]
  FUNCTION: main+0xOFF or sdk+0xOFF, its first address. --run comes last: what follows goes to the program.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "recomp"), str(ROOT / "tools/build")]

# The page marks table covers this program's own memory too (47-bit addresses), 64 GiB from a base with that much room:
# the game's (cpu.h) is 128 MiB just below its modules.
MARKS = "-DRT_MARKS_BASE=0x500000000000ull"
HEADER = """// Written by tools/cpu/lifted_fn.py.
#pragma once
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include "cpu.h"
void lifted_dispatch(Cpu *c);
static uint8_t game_stack[1 << 20] __attribute__((aligned(16)));
static void game_map(uint64_t at, size_t size, const char *file) {
    void *p = mmap((void *)at, size, PROT_READ | PROT_WRITE,
                   MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
    FILE *f = file ? fopen(file, "rb") : NULL;
    if (p != (void *)at || (file && (!f || fread(p, 1, size, f) == 0))) {
        fprintf(stderr, "lifted_fn: cannot map %s at %#llx\\n", file ? file : "the mark table", (unsigned long long)at);
        exit(2);
    }
    if (f) fclose(f);
}
static void game_init(void) {
    game_map(RT_MARKS_BASE, 1ull << 36, NULL);
@MAPS@}
static inline void game_call(Cpu *c, uint64_t address) {
    c->sp = (uint64_t)(uintptr_t)(game_stack + sizeof game_stack - 4096);
    c->pc = address;
    lifted_dispatch(c);
}
"""
GLUE = """
volatile int g_fnprof;
void fnprof_hit(uint64_t a, uint64_t b, uint64_t d) { (void)a, (void)b, (void)d; }
void rt_dispatch(Cpu *c) { lifted_dispatch(c); }
"""


# A PLT entry as the lifter writes it: x16 the page, x17 the pointer in the GOT slot at page + offset, then the jump
PLT = re.compile(
    r"x16 = \(uint64_t\)\((0x[0-9a-f]+)ull\);\s*\{ uint64_t ea = x16 \+ (0x[0-9a-f]+)ull;.*rt_dispatch\(c\)", re.S
)


def closure(first: list[int], body: Callable[[int], str], slots: dict[int, int]) -> dict[int, str]:
    """The functions reached from first by direct calls and through PLT entries (slots: GOT slot to definition)."""
    done: dict[int, str] = {}
    todo = list(first)
    while todo:
        a = todo.pop()
        if a in done:
            continue
        done[a] = body(a)
        todo += [int(x, 16) for x in set(re.findall(r"\bf_([0-9a-f]{10})\(c\)", done[a]))]
        if (m := PLT.search(done[a])) and (target := slots.get(int(m[1], 16) + int(m[2], 16))):
            todo.append(target)
    return done


def unit(functions: dict[int, str]) -> str:
    """One C file with the functions and the dispatcher over them."""
    heads = "".join(f"void f_{a:x}(Cpu *c);\n" for a in functions)
    cases = "".join(f"    case {a:#x}ull: f_{a:x}(c); return;\n" for a in functions)
    return (
        '#include <stdio.h>\n#include <stdlib.h>\n#include "cpu.h"\n#include "simd.h"\n'
        f"void lifted_dispatch(Cpu *c);\n{GLUE}{heads}{''.join(functions.values())}"
        f"void lifted_dispatch(Cpu *c) {{\n    switch (c->pc) {{\n{cases}    }}\n"
        '    fprintf(stderr, "lifted_fn: a call to %#llx, which is not in the set\\n", (unsigned long long)c->pc);\n'
        "    exit(3);\n}\n"
    )


class Source:
    """The generated C of the modules, read once: the text of a function by its address."""

    def __init__(self, folder: Path, bases: dict[str, tuple[int, int]]) -> None:
        self.folder, self.bases, self.text = folder, bases, {}

    def __call__(self, address: int) -> str:
        module = next((m for m, (base, size) in self.bases.items() if base <= address < base + size), None)
        if not module:
            sys.exit(f"lifted_fn: {address:#x} is in none of {', '.join(self.bases)}")
        if module not in self.text:
            files = [p for p in sorted((self.folder / module).glob("*.c")) if not p.name.endswith("_table.c")]
            self.text[module] = [p.read_text(encoding="utf-8") for p in files]
        head = f"\nvoid f_{address:x}(Cpu *c) {{"
        for t in self.text[module]:
            if (i := t.find(head)) >= 0:
                return t[i + 1 : t.index("\n}\n", i) + 3]
        sys.exit(f"lifted_fn: no f_{address:x} in {self.folder / module}: not the first address of a function?")


def images(exefs: Path, bases: dict[str, tuple[int, int]], out: Path) -> dict[int, int]:
    """Each module's image relocated into out/<module>.bin; the filled GOT slots of all as {slot: definition}."""
    from nso import R_AARCH64_ABS64, R_AARCH64_GLOB_DAT, R_AARCH64_JUMP_SLOT, R_AARCH64_RELATIVE, Nso

    nsos = {m: Nso(str(exefs / m)) for m in bases}
    defined = {s[0]: bases[m][0] + s[3] for m, n in nsos.items() for s in n.syms if s[2] and s[3]}
    slots: dict[int, int] = {}
    for m, n in nsos.items():
        image = bytearray(n.image)
        for off, kind, sym, addend in n.relocs:
            if kind == R_AARCH64_RELATIVE:
                value = bases[m][0] + addend
            elif kind in (R_AARCH64_ABS64, R_AARCH64_GLOB_DAT, R_AARCH64_JUMP_SLOT):
                value = defined.get(n.syms[sym][0], 0) + addend
                if kind == R_AARCH64_JUMP_SLOT and value:
                    slots[bases[m][0] + off] = value
            else:
                continue
            struct.pack_into("<Q", image, off, value)
        (out / f"{m}.bin").write_bytes(image)
    return slots


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("functions", nargs="+", metavar="FUNCTION")
    p.add_argument("--harness", type=Path, required=True)
    p.add_argument("--exefs", type=Path, required=True)
    p.add_argument("--generated", type=Path, required=True)
    p.add_argument("--out", type=Path, default=ROOT / "build/lifted")
    p.add_argument("--include", type=Path, action="append", default=[])
    p.add_argument("--run", nargs=argparse.REMAINDER)
    a = p.parse_args()
    import build

    layout = json.loads((a.generated / "layout.json").read_text(encoding="utf-8"))
    bases = {m["name"]: (int(m["base"], 16), int(m["size"], 16)) for m in layout if m["name"] in ("main", "sdk")}
    a.out.mkdir(parents=True, exist_ok=True)
    slots = images(a.exefs, bases, a.out)
    first = [bases[m][0] + int(o, 16) for m, o in (f.split("+") for f in a.functions)]
    functions = closure(first, Source(a.generated, bases), slots)
    (a.out / "lifted.c").write_text(unit(functions), encoding="utf-8")
    maps = "".join(f'    game_map({b:#x}ull, {s:#x}, "{a.out.resolve() / m}.bin");\n' for m, (b, s) in bases.items())
    (a.out / "lifted_fn.h").write_text(HEADER.replace("@MAPS@", maps), encoding="utf-8")
    include = [
        f"-I{d}" for d in (a.out, ROOT / "runtime/cpu", ROOT / "runtime", ROOT / "runtime/core/base", *a.include)
    ]
    include.append(MARKS)
    lifted, harness, exe = a.out / "lifted.o", a.out / "harness.o", a.out / "bench"
    subprocess.run(["clang", *build.GEN_FLAGS, *include, "-c", str(a.out / "lifted.c"), "-o", str(lifted)], check=True)
    subprocess.run(["clang", *build.RT_FLAGS, *include, "-c", str(a.harness), "-o", str(harness)], check=True)
    subprocess.run(["clang", str(harness), str(lifted), "-lm", "-o", str(exe)], check=True)
    print(f"{exe}: {len(functions)} lifted functions")
    if a.run is None:
        return 0
    import resource  # no such module on Windows, where the tests import this file

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    return subprocess.run([str(exe), *a.run], check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
