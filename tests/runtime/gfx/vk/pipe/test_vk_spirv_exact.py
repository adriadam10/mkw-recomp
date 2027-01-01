"""The rewrite that gives a position the same bits in every program (runtime/gfx/vk/pipe/vk_spirv_exact.c), built whole
and run on shaders shaped as the translator writes them: no Fma is left in a vertex or mesh shader, each is a product and
a sum of the same operands with NoContraction, in its place, and the position is Invariant. A fragment shader stays as it
is, and a compute shader too unless its output is positions (a mesh program run as one). Every result passes spirv-val.
Needs glslangValidator and SPIRV-Tools (skipped without them); no game, no GPU.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_spirv_exact.py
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
// IN.spv OUT.spv COMPUTE: 0 rewritten, 1 left alone (NULL), 2 a file, 3 the input was written to
int main(int argc, char **argv) {
    static uint32_t w[1 << 16], before[1 << 16];
    FILE *f = argc == 4 ? fopen(argv[1], "rb") : NULL;
    if (!f) return 2;
    uint64_t words = fread(w, 4, 1 << 16, f), n = 0;
    fclose(f);
    memcpy(before, w, sizeof w);
    uint32_t *out = spirv_exact_position(w, words, atoi(argv[3]), &n);
    if (memcmp(before, w, sizeof w)) return 3;
    if (!out) return 1;
    if (!(f = fopen(argv[2], "wb")) || fwrite(out, 4, n, f) != n) return 2;
    fclose(f);
    free(out);
    return 0;
}
"""

MATH = """    precise uint r0 = 0u, r1 = 0u;
    r0 = floatBitsToUint(p.x * p.y);
    r1 = floatBitsToUint(fma(uintBitsToFloat(r0), p.z, p.w));
    r0 = floatBitsToUint(fma(-uintBitsToFloat(r1), p.x, uintBitsToFloat(r0)));
"""
SHADERS = {
    "vert": f"""#version 460
layout(location = 0) in vec4 a;
void main() {{ gl_Position = vec4(0.0, 0.0, 0.0, 1.0); vec4 p = a;
{MATH}    gl_Position[0] = uintBitsToFloat(r0); gl_Position[2] = uintBitsToFloat(r1); }}
""",
    "mesh": f"""#version 460
#extension GL_EXT_mesh_shader : require
layout(local_size_x = 3) in;
layout(triangles, max_vertices = 3, max_primitives = 1) out;
void main() {{
    vec4 p = vec4(gl_LocalInvocationIndex);
{MATH}
    SetMeshOutputsEXT(3u, 1u);
    gl_MeshVerticesEXT[gl_LocalInvocationIndex].gl_Position = vec4(uintBitsToFloat(r0), uintBitsToFloat(r1), 0.0, 1.0);
    if (gl_LocalInvocationIndex == 0u) gl_PrimitiveTriangleIndicesEXT[0] = uvec3(0u, 1u, 2u);
}}
""",
    "frag": f"""#version 460
layout(location = 0) in vec4 a;
layout(location = 0) out vec4 c;
void main() {{ vec4 p = a;
{MATH}    c = vec4(uintBitsToFloat(r0)); }}
""",
    "comp": f"""#version 460
layout(local_size_x = 32) in;
layout(std430, binding = 0) buffer V {{ uint d[]; }} v;
void main() {{ vec4 p = vec4(gl_LocalInvocationIndex);
{MATH}    v.d[gl_LocalInvocationIndex] = r0; }}
""",
}


@pytest.fixture(scope="module")
def rewriter(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("spirv-exact")
    (tmp / "main.c").write_text(MAIN)
    includes = {ROOT / "runtime"} | {p.parent for p in (ROOT / "runtime").rglob("*.h")}
    subprocess.run([CC, "-O1", "-Wall", "-Werror", *[f"-I{p}" for p in sorted(includes)], str(tmp / "main.c"),
                    str(ROOT / "runtime/gfx/vk/pipe/vk_spirv_exact.c"), "-o", str(tmp / "exact")], check=True)  # fmt: skip
    return tmp / "exact"


def rewrite(rewriter: Path, tmp: Path, stage: str, compute: int = 0) -> tuple[int, str, str]:
    """(exit code, the disassembly before, after)"""
    src, out = tmp / f"s.{stage}", tmp / "out.spv"
    src.write_text(SHADERS[stage])
    subprocess.run([TOOLS["glslangValidator"], "-V", "--target-env", "vulkan1.3", src, "-o", tmp / "in.spv"],
                   check=True, capture_output=True)  # fmt: skip
    code = subprocess.run([rewriter, tmp / "in.spv", out, str(compute)]).returncode
    if code:
        return code, "", ""
    val = subprocess.run([TOOLS["spirv-val"], "--target-env", "vulkan1.3", out], capture_output=True, text=True)
    assert val.returncode == 0, val.stderr
    dis = [subprocess.run([TOOLS["spirv-dis"], "--raw-id", "--no-indent", f], capture_output=True, text=True, check=True).stdout
           for f in (tmp / "in.spv", out)]  # fmt: skip
    return code, dis[0], dis[1]


@pytest.mark.parametrize(("stage", "compute"), [("vert", 0), ("mesh", 0), ("comp", 1)])
def test_each_fma_becomes_an_exact_product_and_sum(rewriter: Path, tmp_path: Path, stage: str, compute: int) -> None:
    code, before, after = rewrite(rewriter, tmp_path, stage, compute)
    assert code == 0
    fmas = re.findall(r"(%\d+) = OpExtInst (%\d+) %\d+ Fma (%\d+) (%\d+) (%\d+)", before)
    assert len(fmas) == 2 and " Fma " not in after
    exact = set(re.findall(r"OpDecorate (%\d+) NoContraction", after))
    for result, kind, a, b, c in fmas:
        made = re.search(rf"(%\d+) = OpFMul {kind} {a} {b}\n{result} = OpFAdd {kind} (%\d+) {c}\n", after)
        assert made and made[1] == made[2]
        assert {made[1], result} <= exact
    assert exact >= set(re.findall(r"OpDecorate (%\d+) NoContraction", before))


@pytest.mark.parametrize("stage", ["vert", "mesh"])
def test_the_position_is_invariant(rewriter: Path, tmp_path: Path, stage: str) -> None:
    _, before, after = rewrite(rewriter, tmp_path, stage)
    block, member = re.search(r"OpMemberDecorate (%\d+) (\d+) BuiltIn Position", before).groups()
    assert "Invariant" not in before
    assert re.findall(r"Op\w*Decorate .* Invariant", after) == [f"OpMemberDecorate {block} {member} Invariant"]


@pytest.mark.parametrize("stage", ["frag", "comp"])
def test_other_programs_are_left_alone(rewriter: Path, tmp_path: Path, stage: str) -> None:
    assert rewrite(rewriter, tmp_path, stage)[0] == 1
