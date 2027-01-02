"""Build a rewrite of runtime/gfx/vk/pipe/vk_spirv_*.c whole and run it on GLSL: what the tests of each rewrite share.

Usage: pytestmark = spirvkit.NEEDS
       exe = spirvkit.build(tmp, SOURCE, "spirv_round_gathers(w, words, &n)")
       code, before, after = spirvkit.rewrite(exe, tmp, "frag", GLSL)      # the disassemblies; spirv-val has passed
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import buildcache
import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOLS = {t: shutil.which(t) for t in ("glslangValidator", "spirv-val", "spirv-dis")}
CC = shutil.which("clang") or shutil.which("cc")
NEEDS = pytest.mark.skipif(not all(TOOLS.values()) or not CC, reason="needs glslang, SPIRV-Tools and a C compiler")

MAIN = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "vk_spirv_patch.h"
// IN.spv OUT.spv [NUMBER]: 0 rewritten, 1 left alone (NULL), 2 a file, 3 the input was written to
int main(int argc, char **argv) {
    static uint32_t w[1 << 16], before[1 << 16];
    FILE *f = argc >= 3 ? fopen(argv[1], "rb") : NULL;
    int arg = argc > 3 ? atoi(argv[3]) : 0;
    (void)arg;
    if (!f) return 2;
    uint64_t words = fread(w, 4, 1 << 16, f), n = 0;
    fclose(f);
    memcpy(before, w, sizeof w);
    uint32_t *out = CALL;
    if (memcmp(before, w, sizeof w)) return 3;
    if (!out) return 1;
    if (!(f = fopen(argv[2], "wb")) || fwrite(out, 4, n, f) != n) return 2;
    fclose(f);
    free(out);
    return 0;
}
"""


def includes() -> list[str]:
    """Every folder of runtime/ with a header."""
    return [f"-I{p}" for p in sorted({ROOT / "runtime"} | {p.parent for p in (ROOT / "runtime").rglob("*.h")})]


def build(tmp: Path, source: Path, call: str) -> Path:
    """The rewrite's program. call: the C that runs it on the words `w`, `words` of them, its size left in `n` (`arg` is
    the program's third argument)."""
    (tmp / "main.c").write_text(MAIN.replace("CALL", call))
    cmd = [CC, "-O1", "-Wall", "-Werror", *includes(), tmp / "main.c", source]
    return buildcache.build(cmd, tmp / "rewrite")


def rewrite(exe: Path, tmp: Path, stage: str, glsl: str, *args: str) -> tuple[int, str, str]:
    """(exit code, the disassembly before, after); no disassembly when the program left the shader alone."""
    src, given, out = tmp / f"s.{stage}", tmp / "in.spv", tmp / "out.spv"
    src.write_text(glsl)
    subprocess.run([TOOLS["glslangValidator"], "-V", "--target-env", "vulkan1.3", src, "-o", given], check=True, capture_output=True)
    if code := subprocess.run([exe, given, out, *args]).returncode:
        return code, "", ""
    val = subprocess.run([TOOLS["spirv-val"], "--target-env", "vulkan1.3", out], capture_output=True, text=True)
    assert val.returncode == 0, val.stderr
    return code, *(subprocess.run([TOOLS["spirv-dis"], "--raw-id", "--no-indent", f], capture_output=True, text=True, check=True).stdout
                   for f in (given, out))  # fmt: skip
