"""Cut a piece of runtime/ out of its real source and build it alone with a harness: the C test that answers a runtime
question in seconds instead of a game run (tools/runner/need.py runs the tests that cite a changed file before any).

A test names its source by repo path (`SOURCE = ROOT / "runtime/..."`, which is how need.py finds it), cuts the
function or section it checks, writes stubs and a main that `#include` the cut, and asserts on what it prints:

    exe = srccut.build(tmp, HARNESS, {"lazy_fault.inc": srccut.function(SOURCE, "static int lazy_fault(")})
    assert srccut.run(exe).returncode == 0

The cut is the source of the moment, so a fix in runtime/ is tested as written; a test written before the fix fails
on main for the bug's reason.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
import shutil
import subprocess

import buildcache
import pytest

ROOT = Path(__file__).resolve().parents[2]

# C++ standard library types and headers. A C++ cut that uses them links libstdc++ (the C driver does not), and is
# skipped on Windows: the CI's clang is older than the MSVC STL accepts (STL1000 in yvals_core.h; 7929bdf6 turned
# setup-windows red). Without them a C++ cut builds everywhere, so harnesses keep to C headers when they can.
STL = re.compile(r"#\s*include\s*<(string|vector|atomic|functional|map|unordered_map|memory|algorithm|mutex)>|\bstd::")
# <cstdio> and the like are the STL's too, but a cut with them and nothing else of it only needs the C header
STL_C = re.compile(r"#\s*include\s*<c(stdio|stdlib|string|stdint|stddef|math|assert)>")


def uses_stl(*texts: str) -> bool:
    return any(STL.search(t) for t in texts)


def compiler() -> str:
    """The C compiler at hand ($SRCCUT_CC first); the test is skipped without one."""
    cc = os.environ.get("SRCCUT_CC") or shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("no C compiler")
    return cc


def clang() -> str:
    """clang, for what gcc does not build (the runtime's headers, the game's own code); the test is skipped without it."""
    cc = shutil.which("clang")
    if not cc:
        pytest.skip("needs clang")
    return cc


def clean_env(**more: str) -> dict[str, str]:
    """This environment without the settings of whoever runs the tests (MKW_*, TEST_*), and with more."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "TEST_"))} | more


_PROBE = (
    "typedef float v4 __attribute__((ext_vector_type(4)));\n"
    "v4 f(v4 a) { return __builtin_elementwise_fma(__builtin_elementwise_sqrt(a), a, a); }\n"
)


def project_clang(tmp: Path) -> str:
    """A clang that builds the game's own code (runtime/cpu/simd_fp.h's elementwise builtins): llvm-mingw's from
    tools/build/windeps.py, $CC, then clang; the test is skipped when none does (Strawberry's clang 16 does not)."""
    probe = tmp / "probe.c"
    probe.write_text(_PROBE, encoding="utf-8")
    for cc in (str(ROOT / "build/win/llvm-mingw/bin/clang.exe"), os.environ.get("CC"), shutil.which("clang")):
        if cc and Path(cc).exists() or (cc and shutil.which(cc)):
            r = subprocess.run([cc, "-c", str(probe), "-o", str(tmp / "probe.o")], capture_output=True, timeout=60)
            if r.returncode == 0:
                return cc
    pytest.skip("no clang with the elementwise builtins of runtime/cpu/simd_fp.h")


def _close(text: str, open_at: int) -> int:
    """Index just past the brace matching text[open_at], skipping strings, characters and comments."""
    depth, i, n = 0, open_at, len(text)
    while i < n:
        c = text[i]
        if text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        elif text.startswith("/*", i):
            i = text.index("*/", i + 2) + 1
        elif c in "\"'":
            i += 1
            while text[i] != c:
                i += 2 if text[i] == "\\" else 1
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced braces")


def function(source: Path, head: str) -> str:
    """The definition that starts with `head` (e.g. "static int lazy_fault("), through its closing brace. A declaration
    with the same head above it is passed over: the cut was that line and the body of the next function (01/01/2027)."""
    text = source.read_text(encoding="utf-8")
    start = text.index(head)
    while 0 <= (end := text.find(";", start)) < text.index("{", start) and (later := text.find(head, end)) > 0:
        start = later
    return text[start : _close(text, text.index("{", start))] + "\n"


def between(source: Path, begin: str, end: str) -> str:
    """The text from the line `begin` starts on up to `end` (a section marked by comments)."""
    text = source.read_text(encoding="utf-8")
    start = text.rfind("\n", 0, text.index(begin)) + 1
    return text[start : text.index(end, start)]


# POSIX names a cut may call and the UCRT spells its own way (build passes them as -D on Windows)
WINDOWS_POSIX = {"strtok_r": "strtok_s", "strcasecmp": "_stricmp", "strncasecmp": "_strnicmp"}


def posix_defines(windows: bool) -> list[str]:
    return [f"-D{a}={b}" for a, b in WINDOWS_POSIX.items()] if windows else []


def build(
    tmp: Path,
    harness: str,
    cuts: dict[str, str],
    name: str = "t",
    flags: tuple[str, ...] = ("-std=gnu11",),
    cc: str | None = None,
) -> Path:
    """Writes each cut under its file name and the harness as main.c in tmp, builds them, returns the program, linked
    with the C maths library (separate on Linux, in the C runtime on Windows: LNK1181 on m.lib)."""
    cxx = "c++" in flags
    stl = cxx and uses_stl(harness, *cuts.values())
    if stl and os.name == "nt":
        pytest.skip("a C++ cut with the STL: the MSVC STL refuses the Windows CI's clang (STL1000)")
    if cxx and not stl and (wrap := STL_C.search("\n".join((harness, *cuts.values())))):
        raise AssertionError(f"<c{wrap[1]}> in a C++ cut without the STL: use <{wrap[1]}.h>, or it fails on Windows (STL1000)")
    for file, text in cuts.items():
        (tmp / file).write_text(text, encoding="utf-8")
    (tmp / "main.c").write_text(harness, encoding="utf-8")
    exe = tmp / f"{name}.exe"
    # Windows CI: the UCRT deprecates getenv, fopen, sscanf... and the POSIX names (strdup), an error under -Werror
    cmd = [cc or compiler(), *flags, "-D_CRT_SECURE_NO_WARNINGS", "-D_CRT_NONSTDC_NO_DEPRECATE", str(tmp / "main.c")]
    # ...and has no POSIX strtok_r / strcasecmp / strncasecmp, which a whole runtime file cut here may call (07/12/2026:
    # test_input_map.py's input_map.c turned setup-windows red); the game's build gets them from its toolchain
    cmd += posix_defines(os.name == "nt")
    cmd += ["-I", str(tmp)]
    cmd += [] if os.name == "nt" else ["-lm"]
    cmd += ["-lstdc++"] if stl else []
    return buildcache.build(cmd, exe, tmp, cuts)


def run(exe: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=30)


def output(exe: Path, *args: str) -> str:
    """What the program prints. One that does not exit with 0 is the test's error, with all it said."""
    r = run(exe, *args)
    assert r.returncode == 0, f"{exe.name} {' '.join(args)}: exit {r.returncode}\n{r.stdout}{r.stderr}"
    return r.stdout


def bl_target(at: int, word: int) -> int:
    """The address the bl `word` at `at` calls."""
    assert word >> 26 == 0x25, f"{word:#x} is not a bl"
    imm = word & 0x3FFFFFF
    return at + 4 * (imm - (1 << 26) if imm >> 25 else imm)


def patch_sites(table: str, name: str) -> list[tuple[int, int, int]]:
    """The one-word sites of a set in a recomp/patches-mkw*.txt's text: (address, original word, new word)."""
    rows = re.findall(rf"^site {name} main ([0-9a-f]+) ([0-9a-f]+) ([0-9a-f]+)", table, re.M)
    return [(int(at, 16), int(orig, 16), int(repl, 16)) for at, orig, repl in rows]


def patch_page(table: str) -> int:
    """The patch page's address in a table's text, from where set fpcam's first bl goes."""
    at, _, repl = patch_sites(table, "fpcam")[0]
    return bl_target(at, repl) & ~0xFFF
