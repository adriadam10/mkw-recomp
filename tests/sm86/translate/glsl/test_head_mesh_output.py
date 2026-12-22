"""Check both mesh wrappers, compute and mesh shader, against synthetic multi-tile vertex and primitive attributes.
Run with uv run pytest tests/sm86/translate/glsl/test_head_mesh_output.py.
"""

from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / "sm86/translate"), str(ROOT / "sm86/translate/frontend"), str(ROOT / "tools/shaders")]
from extract import mesh_primitive_header  # noqa: E402
from glsl.head import mesh_output, mesh_output_cs  # noqa: E402


def test_mesh_vertex_and_primitive_tiles(tmp_path):
    ctl = bytearray(216)
    ctl[0x56], ctl[0x58], ctl[0x5F] = 7, 32, 3
    struct.pack_into("<HHI", ctl, 0x60, 96, 73, 256)
    blob = bytearray(384)
    struct.pack_into("<I", blob, 256 + 52, 1 << 20)  # primitive generic 1.x
    primitive = mesh_primitive_header(ctl, blob)
    assert len(primitive) == 128
    assert not mesh_primitive_header(ctl, blob[:300])
    sph = [0] * 20
    sph[13], sph[14] = 0xF000, 2  # position and vertex generic 4.y
    _, tail, layout = mesh_output_cs(["#version 460"], tuple(sph), ctl, primitive)
    assert layout == "219,73,24"
    # Execute the generated gather. Each tile contains 32 lanes of each active component.
    # Vertex 65 lives in the third tile. Primitive 34 lives in the second tile after all three vertex tiles.
    cc = shutil.which("clang++") or shutil.which("c++")
    if not cc:
        pytest.skip("no C++ compiler")
    source, exe = tmp_path / "mesh.cpp", tmp_path / "mesh.exe"
    source.write_text(
        "using uint = unsigned; uint mv[576]; struct {uint d[48];} mvo;\n"
        + tail.split("void main()", 1)[0]
        + """
int main() {
    for (uint i = 0; i < 576; ++i) mv[i] = i + 1;
    store_vertex(24, 65, 34);
    uint *out = mvo.d + 24;
    return !(out[0] == 322 && out[3] == 418 && out[21] == 450 &&
             out[8] == 515 && out[4] == 0 && out[23] == 0 && mvo.d[0] == 0);
}
"""
    )
    subprocess.run([cc, str(source), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)


def control(verts, prims, threads=32):
    ctl = bytearray(216)
    ctl[0x56], ctl[0x58], ctl[0x5F] = 7, threads, 3
    struct.pack_into("<HHI", ctl, 0x60, verts, prims, 256)
    return ctl


# The mesh shader's main() as C++: what it emits through the built-ins and the out_attr arrays, for 32 lanes run one
# after another (its barriers separate the writes of shared memory from its reads: here all are made before).
# No standard header: the runner's clang is older than its Microsoft C++ library accepts.
RUN = """
using uint = unsigned;
struct vec4 { float v[4]; };
struct uvec4 { uint v[4]; uvec4(uint a, uint b, uint c, uint d) : v{a, b, c, d} {} };
struct uvec3 { uint v[3]; uvec3(uint a = 0, uint b = 0, uint c = 0) : v{a, b, c} {} };
static vec4 uintBitsToFloat(uvec4 u) { vec4 f; __builtin_memcpy(&f, &u, 16); return f; }
static uint bits(vec4 f, int k) { uint u; __builtin_memcpy(&u, &f.v[k], 4); return u; }
static uint min(uint a, uint b) { return a < b ? a : b; }
struct Vertex { vec4 gl_Position; };
static Vertex gl_MeshVerticesEXT[256];
static vec4 out_attr0[256], out_attr1[256];
static uvec3 gl_PrimitiveTriangleIndicesEXT[256];
static uint gl_LocalInvocationIndex, outv, outp, mprims;
static void SetMeshOutputsEXT(uint v, uint p) { outv = v, outp = p; }
"""


def test_mesh_shader_emits_every_vertex_and_the_primitives_values(tmp_path):
    """The shape of WaterSurfaceMesh's whirlpools (#808): 128 vertices with generic 1.xy, 64 primitives whose generic
    0.x, the whirlpool's depth, is their own. The wrapper emitted 32 vertices, 1.xy as 0.xy and no depth: a flat sea."""
    gsph = bytearray(128)
    struct.pack_into("<I", gsph, 52, 1 << 16)  # primitive generic 0.x
    sph = [0] * 20
    sph[13] = 0x30F000  # position and vertex generic 1.xy
    head, tail = mesh_output(["#version 460"], tuple(sph), control(128, 64), bytes(gsph))
    assert "layout(triangles, max_vertices = 192, max_primitives = 64) out;" in head
    assert "layout(location = 1) out vec4 out_attr1[];" in head and not any("location = 2" in x for x in head)
    cc = shutil.which("clang++") or shutil.which("c++")
    if not cc:
        pytest.skip("no C++ compiler")
    store, main = tail.split("void main()", 1)
    gather = main[main.index("uint np = ") : main.rindex("}")]
    source, exe = tmp_path / "mesh.cpp", tmp_path / "mesh.exe"
    source.write_text(
        RUN
        + "static const uint MESH_PRIMS = 64u; static uint mv[832], mib[192];\n"
        + store
        + "static void emit(uint lane) {\n"
        + gather
        + """}
int main() {
    for (uint i = 0; i < 832; ++i) mv[i] = i + 1;
    for (uint p = 0; p < 64; ++p) mib[3 * p] = p, mib[3 * p + 1] = p + 1, mib[3 * p + 2] = 127 - p;
    mprims = 40;
    for (uint lane = 0; lane < 32; ++lane) emit(lane);
    if (outv != 120 || outp != 40) return 1;
    // Primitive 34: its third corner is vertex 93, lane 29 of the third tile of 6 components
    uvec3 t = gl_PrimitiveTriangleIndicesEXT[34];
    if (t.v[0] != 102 || t.v[1] != 103 || t.v[2] != 104) return 2;
    uint at = 2 * 6 * 32 + 29 + 1;
    vec4 at104 = gl_MeshVerticesEXT[104].gl_Position;
    if (bits(at104, 0) != at || bits(at104, 3) != at + 96) return 3;
    if (bits(out_attr1[104], 0) != at + 128 || bits(out_attr1[104], 1) != at + 160) return 4;
    // Its own value, the same in its three corners, after the four tiles of vertices
    for (uint k = 102; k < 105; ++k) if (bits(out_attr0[k], 0) != 4 * 6 * 32 + 34 + 1) return 5;
    return 0;
}
"""
    )
    subprocess.run([cc, "-std=c++17", str(source), "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True)


def test_mesh_shader_shares_vertices_without_primitive_values():
    sph = [0] * 20
    sph[13] = 0x3F000  # position and generic 0.xy
    head, tail = mesh_output(["#version 460"], tuple(sph), control(128, 64), bytes(128))
    assert "layout(triangles, max_vertices = 128, max_primitives = 64) out;" in head
    assert "nv = np == 0u ? 0u : 128u;" in tail


def test_mesh_shader_form_is_refused_past_the_vulkan_limits():
    """DecalTrail: 192 primitives with values of their own would need 576 vertices, over a mesh shader's 256."""
    gsph = bytearray(128)
    struct.pack_into("<I", gsph, 52, 1 << 16)
    sph = [0] * 20
    sph[13] = 0xF00F000
    assert mesh_output(["#version 460"], tuple(sph), control(256, 192), bytes(gsph)) is None


@pytest.mark.parametrize(("components", "fits"), [(20, True), (24, False), (28, False)])
def test_mesh_shader_form_keeps_to_the_shared_memory_limit(components, fits):
    """256 vertices keep 1 KiB of shared memory per component, and 64 primitives 772 bytes more: 28 components are over
    the 28672 bytes Vulkan guarantees alone, 24 with the 4096 of the task's payload, which count too."""
    vm = ((1 << components) - 1) << 12
    sph = [0] * 20
    sph[13], sph[14] = vm & 0xFFFFFFFF, vm >> 32
    out = mesh_output(["#version 460"], tuple(sph), control(256, 64), bytes(128))
    assert (out is not None) == fits
