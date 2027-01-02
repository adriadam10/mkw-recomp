"""The rewrite that gives a position the same bits in every program (runtime/gfx/vk/pipe/vk_spirv_exact.c), built whole
and run on shaders shaped as the translator writes them: no Fma is left in a vertex or mesh shader, each is a product and
a sum of the same operands with NoContraction, in its place, and the position is Invariant. A fragment shader stays as it
is, and a compute shader too unless its output is positions (a mesh program run as one). Every result passes spirv-val.
Needs glslangValidator and SPIRV-Tools (skipped without them); no game, no GPU.

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_spirv_exact.py
"""

import re
from pathlib import Path

import pytest
import spirvkit

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/pipe/vk_spirv_exact.c"
pytestmark = spirvkit.NEEDS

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
    return spirvkit.build(tmp_path_factory.mktemp("spirv-exact"), SOURCE, "spirv_exact_position(w, words, arg, &n)")


def rewrite(rewriter: Path, tmp: Path, stage: str, compute: int = 0) -> tuple[int, str, str]:
    return spirvkit.rewrite(rewriter, tmp, stage, SHADERS[stage], str(compute))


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
