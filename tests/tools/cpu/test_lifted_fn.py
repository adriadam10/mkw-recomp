"""tools/cpu/lifted_fn.py: a lifted function with all it calls, out of generated C (made up here; the game's is not in
the repository).

- the closure follows direct calls and a PLT entry's GOT slot to the definition; a function is taken once, recursion
  included, and one nobody calls stays out.
- the unit builds with the runtime's own cpu.h, runs through the dispatcher, and a call outside the set stops with its
  address instead of running on.

Usage: uv run pytest tests/tools/cpu/test_lifted_fn.py
"""

from __future__ import annotations

import importlib.util
import platform
import subprocess
from pathlib import Path

import buildcache
import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("lifted_fn", ROOT / "tools/cpu/lifted_fn.py")
assert SPEC and SPEC.loader
lifted_fn = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lifted_fn)

A, PLT, POWF, OUT, ALONE = 0x7000001000, 0x7000002000, 0x7004600100, 0x7000003000, 0x7000004000
CODE = {
    A: f"void f_{A:x}(Cpu *c) {{\n    if (c->x[0]) {{ c->x[0]--; f_{PLT:x}(c); f_{A:x}(c); }}\n}}\n",
    # as recomp/lifter.py writes a PLT entry
    PLT: f"void f_{PLT:x}(Cpu *c) {{\n    uint64_t x16 = c->x[16], x17 = c->x[17];\n"
    "    x16 = (uint64_t)(0x7003728000ull);\n"
    "    { uint64_t ea = x16 + 0xb8ull; uint64_t v = LD64(ea); x17 = (uint64_t)(v); }\n"
    "    x16 = (uint64_t)(x16 + 0xb8ull);\n"
    "    c->x[16] = x16; c->x[17] = x17; c->pc = x17; __attribute__((musttail)) return rt_dispatch(c);\n}\n",
    POWF: f"void f_{POWF:x}(Cpu *c) {{\n    c->x[1] += 3;\n}}\n",
    OUT: f"void f_{OUT:x}(Cpu *c) {{\n    c->pc = {ALONE:#x}ull; rt_dispatch(c);\n}}\n",
    ALONE: f"void f_{ALONE:x}(Cpu *c) {{\n    c->x[1] = 9;\n}}\n",
}
SLOTS = {0x70037280B8: POWF}


def test_it_loads_without_the_unix_only_modules() -> None:
    top = (ROOT / "tools/cpu/lifted_fn.py").read_text(encoding="utf-8").split("\ndef ")[0]
    assert "import resource" not in top  # Windows' CI: ModuleNotFoundError at the import (22/12/2026)


def test_the_closure_follows_calls_and_plt_entries() -> None:
    assert set(lifted_fn.closure([A], CODE.__getitem__, SLOTS)) == {A, PLT, POWF}
    assert set(lifted_fn.closure([A], CODE.__getitem__, {})) == {A, PLT}  # an import nobody defines


@pytest.mark.skipif(platform.system() != "Linux" or platform.machine() != "x86_64", reason="the lifted C's x86 build")
def test_the_unit_runs_and_stops_at_a_call_outside(tmp_path: Path) -> None:
    (tmp_path / "lifted.c").write_text(lifted_fn.unit(lifted_fn.closure([OUT, POWF], CODE.__getitem__, SLOTS)))
    (tmp_path / "main.c").write_text(
        '#include <stdio.h>\n#include "cpu.h"\nvoid lifted_dispatch(Cpu *c);\n'
        f"int main(void) {{\n    static Cpu c;\n    c.pc = {POWF:#x}ull;\n    lifted_dispatch(&c);\n"
        '    printf("%d\\n", (int)c.x[1]);\n    fflush(stdout);\n'
        f"    c.pc = {OUT:#x}ull;\n    lifted_dispatch(&c);\n    return 0;\n}}\n"
    )
    exe = tmp_path / "t"
    flags = ["-O1", "-w", "-fdeclspec", "-march=x86-64-v3", f"-I{ROOT / 'runtime/cpu'}", f"-I{ROOT / 'runtime'}"]
    cc = srccut.project_clang(tmp_path)  # the lifted C is built with clang only
    files = [str(tmp_path / "lifted.c"), str(tmp_path / "main.c")]
    buildcache.build([cc, *flags, *files, "-lm"], exe)
    r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout) == (3, "3\n")
    assert f"{ALONE:#x}" in r.stderr
