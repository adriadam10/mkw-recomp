"""The RenoDX tone mapper without the game or a GPU: tools/shaders/renodx.py's edit of a final tone curve program
(spirv-cross shaped GLSL made here, with the HDR mode test, the three-channel shoulder and the target written per
channel) and the runtime's constant patch (runtime/gfx/nvn/host/gfx_rdx.c, built with test_gfx_rdx.c) on synthetic SPIR-V.
When glslangValidator is on PATH the edited GLSL is compiled too.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_rdx.py
"""

import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / "tools/shaders"))
import renodx  # noqa: E402

# ---- renodx.py


def program(*, mode: bool = True, shared: bool = False, nested: bool = False) -> str:
    """A final tone curve program as spirv-cross writes one: c[7].x flushed and tested against 6 (the HDR mode), each
    exposed channel through exp2(fma(x, A, B)), the HDR mode's block rewriting each channel's bits, then target 0
    written once per channel. shared: two channels from one input; nested: one input declared inside a block."""
    z = "_21" if shared else "_22"
    if nested:  # its shoulder in the same block, into a variable of main's top level
        zpart = ("    float _42 = 0.0;\n    if (_4.x > 0.0)\n    {\n        float _22 = _4.z;\n"
                 "        _42 = 1.0 - exp2(fma(_22, _30, _31));\n    }\n")  # fmt: skip
    else:
        zpart = f"    float _22 = _4.z;\n    float _42 = 1.0 - exp2(fma({z}, _30, _31));\n"
    test = "if (_10 == 6.0)" if mode else "if (_10 == 5.0)"
    return f"""#version 450

layout(set = 0, binding = 3, std140) uniform U_t
{{
    uvec4 _m0[8];
}} _8;

layout(location = 0) in vec3 _4;
layout(location = 0) out vec4 _5;

void main()
{{
    float _9 = uintBitsToFloat(_8._m0[7].x);
    float _10 = (abs(_9) < 1.1754943508222875079687365372222e-38) ? 0.0 : _9;
    float _20 = _4.x;
    float _21 = _4.y;
    float _30 = uintBitsToFloat(_8._m0[1].y);
    float _31 = uintBitsToFloat(_8._m0[1].z);
    float _40 = 1.0 - exp2(fma(_20, _30, _31));
    float _41 = 1.0 - exp2(fma(_21, _30, _31));
{zpart}    uint _50 = floatBitsToUint(_40);
    uint _51 = floatBitsToUint(_41);
    uint _52 = floatBitsToUint(_42);
    {test}
    {{
        float _60 = _40 * 1.5;
        float _61 = _41 * 1.5;
        float _62 = _42 * 1.5;
        _50 = floatBitsToUint(_60);
        _51 = floatBitsToUint(_61);
        _52 = floatBitsToUint(_62);
    }}
    _5.x = uintBitsToFloat(_50);
    _5.y = uintBitsToFloat(_51);
    _5.z = uintBitsToFloat(_52);
    _5.w = 1.0;
}}
"""


def test_rewrite_puts_psychov_in_the_hdr_mode_only() -> None:
    out = renodx.rewrite(program())
    assert "vec3 _rdx = rdx_tone(vec3(_20, _21, _22), vec3(_60, _61, _62)," in out
    assert "uintBitsToFloat(_8._m0[6].x), uintBitsToFloat(_8._m0[6].z));" in out
    tail = out[out.index("    if (_10 == 6.0)") : out.index("    _5.x =")]
    assert tail.index("if (gl_FragCoord.x >= max(RDX_SPLIT, rdx.viewport.w))") < tail.index("_50 = floatBitsToUint(_rdx.x);")
    assert "_51 = floatBitsToUint(_rdx.y);" in tail and "_52 = floatBitsToUint(_rdx.z);" in tail
    # the RenoDX code before main, its headroom under the id the runtime patches
    assert out.index("vec3 rdx_psychov35(") < out.index("void main()")
    assert f"layout(constant_id = {renodx.RDX_HEADROOM_ID}) const float RDX_HEADROOM" in out
    assert "RenoDX MIT" in out


def test_rewrite_captures_a_channel_made_inside_a_block() -> None:
    out = renodx.rewrite(program(nested=True))
    assert "    float _rdx_c0 = 0.0;" in out
    assert "_rdx_c0 = _22;" in out
    assert "rdx_tone(vec3(_20, _21, _rdx_c0)," in out


@pytest.mark.parametrize(
    ("kw", "why"), [({"mode": False}, "no HDR mode test"), ({"shared": True}, "no shoulder of three channels")]
)
def test_rewrite_leaves_other_programs(kw: dict, why: str) -> None:
    with pytest.raises(renodx.Skip, match=why):
        renodx.rewrite(program(**kw))


def filtered_program() -> str:
    """A four-tap program. The HDR block can be bypassed independently on each iteration."""
    main, body = program().split("    float _9 = ")
    body = "    float _9 = " + body.split("    _5.x = ")[0]
    return main + """    float _70 = 0, _71 = 0, _72 = 0;
    for (int tap = 0; tap < 4; tap++) {
        if (_4.x < 0.0) continue;
""" + "".join("    " + line for line in body.splitlines(keepends=True)) + """        float weight = tap == 0 ? 0.9999 : (tap == 3 ? 0.0001 : 0.0);
        _70 = fma(uintBitsToFloat(_50), weight, _70);
        _71 = fma(uintBitsToFloat(_51), weight, _71);
        _72 = fma(uintBitsToFloat(_52), weight, _72);
    }
    _5.x = _70;
    _5.y = _71;
    _5.z = _72;
    _5.w = 1.0;
}
"""


def test_filtered_program_maps_each_hdr_tap_before_accumulation() -> None:
    out = renodx.rewrite(filtered_program())
    loop = out[out.index("for (int tap") : out.index("    _5.x =")]
    assert loop.index("if (_10 == 6.0)") < loop.index("vec3 _rdx = rdx_tone(")
    for c, target in zip("xyz", ("_50", "_51", "_52")):
        assert loop.index(f"{target} = floatBitsToUint(_rdx.{c});") < loop.index(f"fma(uintBitsToFloat({target})")
    assert "rdx_tone(" not in out[out.index("    _5.x =") :]


HUD = """#version 450
layout(location = 0) out vec4 color;
void main()
{
    color = vec4(1.0, 0.0, 0.0, 0.75);
    if (gl_FragCoord.x < 12.0) return;
    color.y = 1.0;
}
"""


@pytest.mark.parametrize("has_hud", [False, True])
def test_hud_setup_tracks_scene_and_overlay_success_separately(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, has_hud: bool
) -> None:
    # Pretend all tools succeeded but the translator no longer emits a recognizable scene curve.
    src = tmp_path / "[game]" / "spirv"  # literal brackets in the installation path
    src.mkdir(parents=True)
    out = src.with_name("spirv-renodx")
    (src / "scene.spv").touch()
    if has_hud:
        (src / (next(iter(renodx.HUD)) + ".spv")).touch()
    monkeypatch.setattr(sys, "argv", ["renodx.py", "--spirv", str(src)])
    monkeypatch.setattr(renodx, "tool", lambda dirs, name: __file__)

    def run(args, **kw):
        if "-o" in args:
            Path(args[args.index("-o") + 1]).touch()
        return subprocess.CompletedProcess(args, 0, HUD, "")

    monkeypatch.setattr(subprocess, "run", run)
    for has_candidate in (True, False):
        monkeypatch.setattr(renodx, "candidate", lambda _, found=has_candidate: found)
        with pytest.raises(SystemExit, match="no tone curve"):
            renodx.main()
        assert not out.exists()

    monkeypatch.setattr(renodx, "candidate", lambda _: True)
    monkeypatch.setattr(renodx, "rewrite", lambda _: program())
    renodx.main()
    assert (out / "scene.spv").exists()
    assert (out / "hud.ready").exists() == has_hud


def test_an_update_edits_only_the_programs_written_since(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # every update read all ~23 000 programs and edited every curve again (50 to 260 s on players' Windows PCs)
    src = tmp_path / "spirv"
    src.mkdir()
    for key in ("curve", "left", "other"):
        (src / f"{key}.spv").write_bytes(key.encode())
    seen: list[str] = []

    def edit(key, spv, out, tmp, tools, keep_glsl):
        seen.append(key)
        if key == "curve":
            Path(out, "curve.spv").write_bytes(b"edited " + Path(spv).read_bytes())
            return "curve", ""
        if key == "left":
            Path(out, "left.none").touch()
            return "none", "no curve"
        return "game", ""

    monkeypatch.setattr(renodx, "tool", lambda dirs, name: __file__)
    monkeypatch.setattr(renodx, "edit", edit)

    def run(out: str, *more: str) -> list[str]:
        seen.clear()
        monkeypatch.setattr(sys, "argv", ["renodx.py", "--spirv", str(src), "--out", str(tmp_path / out), *more])
        renodx.main()
        return sorted(seen)

    assert run("played") == ["curve", "left", "other"]
    assert run("played") == []  # the setup again, in the same folder
    (src / "other.spv").write_bytes(b"translated again")
    assert run("next", "--base", str(tmp_path / "played")) == ["other"]  # an update set up beside
    assert (tmp_path / "next/curve.spv").read_bytes() == b"edited curve" and (tmp_path / "next/left.none").exists()
    monkeypatch.setattr(renodx, "tool_id", lambda tools: "another version")
    assert run("next", "--base", str(tmp_path / "played")) == ["curve", "left", "other"]


def test_hud_dims_rgb_after_early_returns() -> None:
    out = renodx.rewrite_hud(HUD)
    assert out.index("return;") < out.index("draw_hud();") < out.index("color.rgb *=")
    assert "gl_FragCoord.x >= max(RDX_SPLIT, hud.viewport.w)" in out and "1.0 + gain" in out
    assert "layout(offset = 144)" in out and "layout(offset = 160)" in out
    assert "draw_hud();" in renodx.rewrite_hud("layout(set = 2, binding = 0) uniform sampler2D tex;\n" + HUD)
    for unknown in [HUD.replace("location = 0", "location = 1"), "layout(binding=0) uniform A {};\n" + HUD]:
        with pytest.raises(renodx.Skip):
            renodx.rewrite_hud(unknown)


@pytest.mark.parametrize("src_glsl", [program(), program(nested=True), filtered_program(), HUD], ids=["plain", "nested", "filtered", "hud"])
def test_rewritten_glsl_compiles(tmp_path: Path, src_glsl: str) -> None:
    glslang = shutil.which("glslangValidator")
    if not glslang:
        pytest.skip("glslangValidator not on PATH")
    src = tmp_path / "p.frag"
    rewrite = renodx.rewrite_hud if src_glsl == HUD else renodx.rewrite
    src.write_text(rewrite(src_glsl), newline="\n")
    r = subprocess.run([glslang, "-V", "--target-env", "vulkan1.3", "-S", "frag", "-o", str(tmp_path / "p.spv"),
                        str(src)], capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stdout + r.stderr


def test_candidate_needs_the_curve_constants(tmp_path: Path) -> None:
    consts = (6.0, -1.44269502162933349609375, 0.586600005626678466796875, 0.715200006961822509765625,
              0.2125999927520751953125)  # fmt: skip
    bits = [f32(v) for v in consts]
    p = tmp_path / "a.spv"
    p.write_bytes(struct.pack(f"<{len(bits) + 5}I", 0x07230203, 0x10300, 0, 99, 0, *bits))
    assert renodx.candidate(str(p))
    p.write_bytes(struct.pack(f"<{len(bits) + 4}I", 0x07230203, 0x10300, 0, 99, 0, *bits[1:]))
    assert not renodx.candidate(str(p))


def test_hdr_response(tmp_path: Path) -> None:
    """Run the GLSL scalar and vector helpers as C on a neutral ramp and a colored sample."""
    cc = shutil.which("clang")
    if not cc:
        pytest.skip("the shader helpers use Clang vector types")
    code = renodx.RDX
    cut = code[code.index("float rdx_cone(") : code.index("vec3 rdx_tone(")]
    # The only vector max() overload in these helpers is the final nonnegative gamut guard.
    cut = cut.replace("max(y + dc * amount, vec3(0.0))", "positive(y + dc * amount)")
    harness = r"""
#include <assert.h>
#include <math.h>
typedef float vec3 __attribute__((ext_vector_type(3)));
static const vec3 RDX_Y_P3 = {0.228974564f, 0.691738522f, 0.079286914f};
static const float RDX_CONE_EXPONENT = 1.33550376f;
#define min fminf
#define max fmaxf
float clamp(float x, float lo, float hi) { return max(lo, min(hi, x)); }
float inversesqrt(float x) { return 1.f / sqrtf(x); }
float dot(vec3 a, vec3 b) { vec3 c = a*b; return c.x+c.y+c.z; }
float rdx_max3(vec3 v) { return max(v.x, max(v.y, v.z)); }
float rdx_min3(vec3 v) { return min(v.x, min(v.y, v.z)); }
vec3 positive(vec3 v) { return (vec3){max(v.x, 0), max(v.y, 0), max(v.z, 0)}; }
float mix(float a, float b, float t) { return a + (b-a)*t; }
float smoothstep(float a, float b, float v) { float t = clamp((v-a)/(b-a), 0, 1); return t*t*(3-2*t); }
#include "response.inc"
int main(void) {
    float e = 2.f * powf(.82f, .75f);
    assert(fabsf(rdx_cone(.75f, e, .18f) - 1.10418283f) < 1e-5f);
    assert(fabsf(rdx_cone(.75f, e, 1.f) - RDX_CONE_EXPONENT) < 1e-6f);
    assert(rdx_cone(.75f, 0, .18f) == 1.f);
    vec3 c = {.2f, .6f, .05f};
    vec3 gray = rdx_grade(c, 5, -1, 0);
    assert(gray.x == gray.y && gray.x == gray.z && fabsf(gray.x-dot(c, RDX_Y_P3)) < 1e-6f);
    assert(rdx_grade(c, 5, 0, .5f).y == c.y);
    assert(rdx_min3(rdx_grade(c, 5, .5f, 0)) >= 0);
    // A legal BT.2020 red can exceed the peak in linear P3. A slider move must not clip it.
    vec3 red = {5.605f, 1.665f, 1.838f};
    float yr = dot(red, RDX_Y_P3), last_red = yr;
    for (int i = -100; i <= 50; i++) {
        vec3 r = rdx_grade(red, 5, i * .01f, 0);
        assert(fabsf(dot(r, RDX_Y_P3) - yr) < 2e-6f);
        assert(r.x >= last_red - 1e-6f);
        if (i == -1) assert(fabsf((r.x-yr)/(red.x-yr) - .99f) < 1e-6f);
        if (i == 0) assert(r.x == red.x);
        last_red = r.x;
    }
    assert(rdx_neutwo(c, c, 3, 5).x == c.x);
    vec3 dark = {.18f, .18f, .18f}, light = {8, 8, 8};
    vec3 low = rdx_neutwo(dark, dark * (3.f/(1.f+e)), 3, 5);
    vec3 high = rdx_neutwo(light, (vec3){3, 3, 3}, 3, 5);
    assert(fabsf(300 * (.9999f*low.x + .0001f*high.x) - 59.63f) < .05f);
    assert(fabsf(300 * (.9999f*high.x + .0001f*low.x) - 1470.22f) < .05f);
    float peaks[] = {1, 2.5f, 3, 3.001f, 5, 10, 250};
    for (int j = 0; j < 7; j++) {
        float peak = peaks[j], last = 0;
        for (int i = 0; i <= 4096; i++) {
            float x = i / 128.f;
            vec3 scene = (vec3){1.f, .5f, .25f} * x;
            vec3 native = (vec3){1.f, .5f, .25f} * min(x, 3.f);
            vec3 out = rdx_neutwo(scene, native, 3, peak);
            assert(isfinite(out.x) && out.x >= last - 1e-5f && out.x <= peak + 1e-5f);
            assert(out.x == 2 * out.y && out.x == 4 * out.z);
            assert(rdx_grade(out, peak, 0, .5f).x <= peak + 1e-5f);
            last = out.x;
        }
        if (peak == 5) assert(last > 4.9f);
    }
}
"""
    exe = srccut.build(tmp_path, harness, {"response.inc": cut}, cc=cc)
    assert srccut.run(exe).returncode == 0


# ---- gfx_rdx.c


def op(code: int, *args: int) -> list[int]:
    return [((len(args) + 1) << 16) | code, *args]


def f32(v: float) -> int:
    return struct.unpack("<I", struct.pack("<f", v))[0]


def module() -> list[int]:
    """Two float specialization constants as renodx.py's programs declare them: %5 SpecId 30000, %6 SpecId 30001."""
    w = [0x07230203, 0x00010300, 0, 8, 0]
    w += op(17, 1) + op(14, 0, 1)  # Shader; Logical GLSL450
    w += op(71, 5, 1, 30000) + op(71, 6, 1, 30001)  # OpDecorate SpecId
    w += op(22, 4, 32)  # %4 float
    w += op(50, 4, 5, f32(0.0)) + op(50, 4, 6, f32(0.0))  # OpSpecConstant
    return w


@pytest.fixture(scope="module")
def patcher(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cc = shutil.which("clang")
    if not cc:
        pytest.skip("Clang is required by the runtime headers")
    exe = tmp_path_factory.mktemp("rdx") / "t_rdx.exe"
    includes = [ROOT / "runtime", ROOT / "runtime/cpu", ROOT / "runtime/core/base",
                ROOT / "runtime/gfx/nvn/host", ROOT / "runtime/gfx/nvn/api", ROOT / "runtime/gfx/nvn/procs"]  # fmt: skip
    subprocess.run([cc, "-O1", *[f"-I{p}" for p in includes], str(ROOT / "tests/runtime/gfx/nvn/host/test_gfx_rdx.c"),
                    str(ROOT / "runtime/gfx/nvn/host/gfx_rdx.c"), "-o", str(exe)], check=True)  # fmt: skip
    return exe


def patch(patcher: Path, tmp_path: Path, words: list[int], sid: int, value: float) -> tuple[int, list[int]]:
    src, dst = tmp_path / "in.spv", tmp_path / "out.spv"
    src.write_bytes(struct.pack(f"<{len(words)}I", *words))
    r = subprocess.run([str(patcher), str(src), str(dst), str(sid), repr(value)])
    data = dst.read_bytes()
    return r.returncode, list(struct.unpack(f"<{len(data) // 4}I", data))


def test_patch_sets_only_that_constant(patcher: Path, tmp_path: Path) -> None:
    w = module()
    first = len(w) - 5  # the first OpSpecConstant's value word
    found, out = patch(patcher, tmp_path, w, 30000, 2.5)
    assert found == 1
    assert [i for i in range(len(w)) if w[i] != out[i]] == [first]
    assert out[first] == f32(2.5) and out[-1] == f32(0.0)
    found, out = patch(patcher, tmp_path, w, 30001, 640.0)
    assert found == 1
    assert [i for i in range(len(w)) if w[i] != out[i]] == [len(w) - 1]
    assert out[-1] == f32(640.0)


def test_patch_without_the_constant_leaves_the_module(patcher: Path, tmp_path: Path) -> None:
    w = module()
    assert patch(patcher, tmp_path, w, 30002, 2.5) == (0, w)


def test_patch_stops_at_a_truncated_instruction(patcher: Path, tmp_path: Path) -> None:
    w = module()[:-1]  # the last OpSpecConstant claims 4 words, 3 are left
    w[len(w) - 4] = op(50, 4, 6, 0)[0]
    first_decoration = 5 + 2 + 3
    w[first_decoration] = (40 << 16) | 71  # and before it, a decoration that claims to run past the end
    assert patch(patcher, tmp_path, w, 30000, 2.5) == (0, w)
