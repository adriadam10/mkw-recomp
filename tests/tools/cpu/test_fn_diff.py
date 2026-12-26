"""tools/cpu/fn_diff.py and its driver (fn_diff.c) on made-up code (the game's is not in the repository): Arm words in an
image and a C function for each, some of them wrong on purpose.

- the right ones compare equal, a branch on the wrong condition, a store in the wrong place, a register not written
  back and a loop without end are each found, with the place that differs;
- a function that does not return in Unicorn is dropped, neither equal nor different;
- a function that sets the FP mode does not change the result of the next one (26/12/2026: 279 false differences).

Skipped without unicorn (the CI runs it with `uv run --with unicorn`), clang or an x86-64 Linux.

Usage: uv run --with unicorn pytest tests/tools/cpu/test_fn_diff.py
"""

from __future__ import annotations

import importlib.util
import platform
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("fn_diff", ROOT / "tools/cpu/fn_diff.py")
assert SPEC and SPEC.loader
fn_diff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fn_diff)

BASE = 0x7000000000
RET = 0xD65F03C0
BRANCH = [0x7100003F, 0x54000040, 0x91000400, RET]  # cmp w1, #0; b.eq +8; add x0, x0, #1; ret
STORE = [0xB9000401, RET]  # str w1, [x0, #4]; ret
FLUSH = [0xD2A02008, 0xD51B4408, RET]  # mov x8, #1 << 24 (FZ); msr fpcr, x8; ret
DENORMAL = [0x52800028, 0x1E270100, 0x1E202800, RET]  # mov w8, #1; fmov s0, w8; fadd s0, s0, s0; ret
# name: (words, C body)
CODE = {
    "branch": (BRANCH, "if ((uint32_t)c->x[1]) c->x[0]++;"),
    "wrong branch": (BRANCH, "if (!(uint32_t)c->x[1]) c->x[0]++;"),
    "store": (STORE, "ST32(c->x[0] + 4, (uint32_t)c->x[1]);"),
    "wrong store": (STORE, "ST32(c->x[0] + 8, ~(uint32_t)c->x[1]);"),
    "register lost": ([0xAA0003E9, RET], ""),  # mov x9, x0
    "endless in C": ([RET], "for (;;) __asm__ volatile(\"\");"),
    "endless": ([0x14000000], ""),
    "flush": (FLUSH, "c->x[8] = 1 << 24; __builtin_ia32_ldmxcsr(0x9fc0);"),
    "denormal": (DENORMAL, "c->x[8] = 1; volatile float f = 1.40129846e-45f; f = f + f; float g = f; uint32_t u;"
                           "memcpy(&u, &g, 4); c->v[0] = u;"),
}  # fmt: skip


def test_finds_what_differs_and_nothing_else(tmp_path: Path) -> None:
    pytest.importorskip("unicorn")
    if platform.system() != "Linux" or platform.machine() != "x86_64" or not shutil.which("clang"):
        pytest.skip("needs clang on an x86-64 Linux")
    image, source, at = bytearray(0x4000), '#include "cpu.h"\n', {}
    for i, (name, (words, body)) in enumerate(CODE.items()):
        at[name] = BASE + i * 0x40
        struct.pack_into(f"<{len(words)}I", image, i * 0x40, *words)
        source += f"void f_{at[name]:x}(Cpu *c) {{ (void)c; {body} }}\n"
    (tmp_path / "image.bin").write_bytes(image)
    (tmp_path / "code.c").write_text(source, encoding="utf-8")
    obj = tmp_path / "code.o"
    cc = ["clang", "-O1", "-march=x86-64-v3", "-fno-strict-aliasing", f"-I{ROOT / 'runtime/cpu'}", "-c"]
    subprocess.run([*cc, str(tmp_path / "code.c"), "-o", str(obj)], check=True)
    images = [(BASE, len(image), 0, tmp_path / "image.bin")]
    exe = fn_diff.build_driver(tmp_path, dict.fromkeys(at.values(), True), images, [obj])

    bad, (compared, different, _, dropped, _) = fn_diff.run_driver(exe, 8, 1, workers=1)

    found = {name: bad[a].split(": ", 1)[1] for name, a in at.items() if a in bad}
    assert set(found) == {"wrong branch", "wrong store", "register lost", "endless in C"}, found
    assert found["wrong branch"].startswith("x0 ")
    assert found["wrong store"].startswith("arena+")
    assert found["register lost"].startswith("x9 ")
    assert found["endless in C"] == "the C does not return"
    assert (compared, different, dropped) == (len(CODE) - 1, 4, 8)
