"""The rewrite that rounds a gather's coordinate as NVIDIA's hardware does (runtime/gfx/vk/pipe/vk_spirv_gather.c), built
whole and run on shaders with each kind of gather: every 2D one, plain, of an array, with a comparison or an offset,
takes its coordinate plus 1/512 of a texel of its own image, the array's layer as it was; a cube's gather and a program
without gathers stay as they are. Every result passes spirv-val. Needs glslangValidator and SPIRV-Tools (skipped without
them); no game, no GPU.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_spirv_gather.py
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
TOOLS = {t: shutil.which(t) for t in ("glslangValidator", "spirv-val", "spirv-dis")}
CC = shutil.which("clang") or shutil.which("cc")
pytestmark = pytest.mark.skipif(not all(TOOLS.values()) or not CC, reason="needs glslang, SPIRV-Tools and a C compiler")

MAIN = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "vk_spirv_patch.h"
// IN.spv OUT.spv: 0 rewritten, 1 left alone (NULL), 2 a file, 3 the input was written to
int main(int argc, char **argv) {
    static uint32_t w[1 << 16], before[1 << 16];
    FILE *f = argc == 3 ? fopen(argv[1], "rb") : NULL;
    if (!f) return 2;
    uint64_t words = fread(w, 4, 1 << 16, f), n = 0;
    fclose(f);
    memcpy(before, w, sizeof w);
    uint32_t *out = spirv_round_gathers(w, words, &n);
    if (memcmp(before, w, sizeof w)) return 3;
    if (!out) return 1;
    if (!(f = fopen(argv[2], "wb")) || fwrite(out, 4, n, f) != n) return 2;
    fclose(f);
    free(out);
    return 0;
}
"""

HEAD = """#version 460
layout(location = 0) in vec4 p;
layout(location = 0) out vec4 c;
layout(binding = 0) uniform sampler2D flat_;
layout(binding = 1) uniform sampler2DArray layers;
layout(binding = 2) uniform sampler2DShadow shadow;
layout(binding = 3) uniform samplerCube cube;
"""
# the gather's expression, the components of its coordinate
GATHERS = {
    "plain": ("textureGather(flat_, p.xy, 1)", 2),
    "array": ("textureGather(layers, p.xyz)", 3),
    "shadow": ("textureGather(shadow, p.xy, p.z)", 2),
    "offset": ("textureGatherOffset(flat_, p.xy, ivec2(1, -2))", 2),
}


@pytest.fixture(scope="module")
def rewriter(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("spirv-gather")
    (tmp / "main.c").write_text(MAIN)
    includes = {ROOT / "runtime"} | {p.parent for p in (ROOT / "runtime").rglob("*.h")}
    subprocess.run([CC, "-O1", "-Wall", "-Werror", *[f"-I{p}" for p in sorted(includes)], str(tmp / "main.c"),
                    str(ROOT / "runtime/gfx/vk/pipe/vk_spirv_gather.c"), "-o", str(tmp / "gather")], check=True)  # fmt: skip
    return tmp / "gather"


def rewrite(rewriter: Path, tmp: Path, body: str) -> tuple[int, str, str]:
    """(exit code, the disassembly before, after)"""
    src, out = tmp / "s.frag", tmp / "out.spv"
    src.write_text(f"{HEAD}void main() {{ {body} }}\n")
    subprocess.run([TOOLS["glslangValidator"], "-V", "--target-env", "vulkan1.3", src, "-o", tmp / "in.spv"],
                   check=True, capture_output=True)  # fmt: skip
    code = subprocess.run([rewriter, tmp / "in.spv", out]).returncode
    if code:
        return code, "", ""
    val = subprocess.run([TOOLS["spirv-val"], "--target-env", "vulkan1.3", out], capture_output=True, text=True)
    assert val.returncode == 0, val.stderr
    dis = [subprocess.run([TOOLS["spirv-dis"], "--raw-id", "--no-indent", f], capture_output=True, text=True, check=True).stdout
           for f in (tmp / "in.spv", out)]  # fmt: skip
    return code, dis[0], dis[1]


def gathers(dis: str) -> list[tuple[str, str, str]]:
    """(result, sampled image, coordinate) of each gather"""
    return re.findall(r"(%\d+) = OpImage(?:Dref)?Gather %\d+ (%\d+) (%\d+)", dis)


def value(dis: str, result: str) -> list[str]:
    """The opcode and operands that make an id, without its type"""
    op, _, *args = re.search(rf"^{result} = (.*)$", dis, re.MULTILINE)[1].split()
    return [op, *args]


def check_step(after: str, sampled: str, old: str, new: str, size: int) -> None:
    """new = old + (1/512, 1/512[, 0]) / textureSize(the gather's own image, 0)"""
    op, coord, step = value(after, new)
    assert (op, coord) == ("OpFAdd", old)
    op, bias, fsize = value(after, step)
    assert op == "OpFDiv"
    parts = [float(value(after, k)[1]) for k in value(after, bias)[1:]]
    assert parts == [1 / 512, 1 / 512, 0.0][:size]
    op, isize = value(after, fsize)
    assert op == "OpConvertSToF"
    op, image, lod = value(after, isize)
    assert op == "OpImageQuerySizeLod" and value(after, lod) == ["OpConstant", "0"]
    assert value(after, image) == ["OpImage", sampled]


@pytest.mark.parametrize("kind", GATHERS)
def test_a_gather_takes_its_coordinate_plus_half_a_step(rewriter: Path, tmp_path: Path, kind: str) -> None:
    call, size = GATHERS[kind]
    code, before, after = rewrite(rewriter, tmp_path, f"c = {call};")
    assert code == 0
    [(result, sampled, old)], [(result2, sampled2, new)] = gathers(before), gathers(after)
    assert (result, sampled) == (result2, sampled2)
    check_step(after, sampled, old, new, size)
    assert after.count("OpCapability ImageQuery") == 1


def test_several_gathers_share_the_constants(rewriter: Path, tmp_path: Path) -> None:
    calls = " + ".join(call for call, _ in GATHERS.values())
    code, before, after = rewrite(rewriter, tmp_path, f"c = ({calls}) * float(textureSize(flat_, 0).x);")
    assert code == 0
    for (_, sampled, old), (_, _, new), (_, size) in zip(
        gathers(before), gathers(after), GATHERS.values(), strict=True
    ):
        check_step(after, sampled, old, new, size)
    assert after.count("OpCapability ImageQuery") == 1  # the program had it already


def test_a_cube_keeps_its_direction(rewriter: Path, tmp_path: Path) -> None:
    assert rewrite(rewriter, tmp_path, "c = textureGather(cube, p.xyz);")[0] == 1
    code, before, after = rewrite(rewriter, tmp_path, "c = textureGather(cube, p.xyz) + textureGather(flat_, p.xy);")
    assert code == 0
    assert gathers(before)[0] == gathers(after)[0] and gathers(before)[1] != gathers(after)[1]


def test_a_program_without_gathers_is_left_alone(rewriter: Path, tmp_path: Path) -> None:
    assert rewrite(rewriter, tmp_path, "c = texture(flat_, p.xy);")[0] == 1
