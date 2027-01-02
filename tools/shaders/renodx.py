#!/usr/bin/env python3
"""HDR tone mapping after RenoDX (MKW_HDR_TONEMAP, gfx_shader.c): replacement SPIR-V for the programs that hold the
game's final tone curve, written to <spirv>-renodx/<key>.spv (beside spirv/, never in it: a write in spirv/ makes its
shaders.pack stale); the runtime loads them in place of <spirv>/<key>.spv and gives them the display's headroom
(specialization constant RDX_HEADROOM_ID, gfx_rdx_patch in gfx_rdx.c).

How MKW draws HDR (frame dumps of 18/11/2026, title screen and free roam, HDR10, peak 1200, paper white 480):
  - the scene is linear Display-P3 (the PQ program's matrix is P3 to BT.2020 times the nits of 1.0);
  - a LUT pass grades it (a 32^3 rgba16f LUT read through the bits of a half float); its output is still
    scene-linear (up to 68 in the dump), so it stays the game's and the course's grade with it;
  - the final curve program (one of 24 variants, the post-process uber programs among them) multiplies by an
    exposure, puts each channel through a shoulder (linear to c[1].x, then 1 - 2^(x c[1].y + c[1].z), towards 1),
    and in its HDR mode (c[7].x = 6) expands that by up to c[6].x = 1.5 (P / (1 + (P - 1) (1 - s)^c[6].z), the
    channels' factors pulled together by c[6].w), times c[5].w = 1/1.5. That run measured 723 nits.
    These constants vary. A 1.9.0 race at peak 1500 and white 300 gives P = 3, k = .75, scale = .625.
Here, in the HDR mode only, the default RenoDX curve is PsychoV35 of the exposed scene: its mid grey where the game's
expansion puts it, highlights rolled off to the display's peak over paper white (the headroom the runtime gives),
times c[5].w as the game's own. The other modes (SDR) stay as they are. PsychoV35 works in BT.709 (the input
converted from P3) and gives P3, fitted under the peak in BT.2020.

PsychoV35: RenoDX, github.com/clshortfuse/renodx (Copyright (c) 2025 Carlos Lopez Jr., MIT), its
src/shaders/tonemap/psychov/test35.hlsl as src/games/zelda-oot-oz/scene_tonemap.slangi calls it, at that mod's
defaults; written here in GLSL and checked against RenoDX's path to 1.5e-6 (relative) on 2000 random inputs,
18/11/2026. MKW_HDR_CURVE=matched matches the local slope as well and uses the game's chromaticity in
the lower range. MKW_HDR_CURVE=neutwo extends the game's highlights using the scalar Neutwo function (RenoDX, Carlos Lopez,
MIT, src/shaders/tonemap/neutwo.hlsl at b3ed369424f77005afe8e43825506f4f8ace7cf9). The support buffer
(vk_exec_bind.c) supplies the curve, saturation, highlights and comparison split without new pipelines.

Tone curves are found by their constants and HUD programs by key. Both are optimized with spirv-opt (the setup's SPIR-V is O0), decompiled with spirv-cross, edited as GLSL, compiled with glslangValidator
and checked with spirv-val. The setup runs it after the shaders step, under its own key (tools/prepare/shaderstep.py
tonemap: a change here redoes only this, seconds, not the translation), with the tools the package carries beside
glslc (conda-forge's SPIRV-Cross, glslang, SPIRV-Tools; tools/build/dist.py); a Vulkan SDK's Bin works too. A
program that does not take the edit stays the game's. Usage:
    python tools/shaders/renodx.py --spirv "<game>/spirv" [--out <folder>] [--base <folder>] [--tools <folder>]
                                   [--keep-glsl] [--clean]
What it found in each program goes to <out>/inputs.tsv with the file's size and write time: the next run (the same
folder, or --base, the played version's when an update is set up beside it) opens only the programs written since.
Before, every update read all ~23 000 files one after another and edited every curve again: 17 s on Linux, 50 to 260 s
in the setups of players on Windows (02/01/2027, 30 setup.log).
"""

import argparse
import hashlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

RDX_HEADROOM_ID = 30000  # gfx_shader.c RDX_HEADROOM_ID: peak over paper white (set by gfx_rdx.c)

RDX = r"""
// ---- RenoDX PsychoV35 for the game's HDR tone curve (tools/shaders/renodx.py; RenoDX MIT)
layout(constant_id = 30000) const float RDX_HEADROOM = 0.0;   // peak / paper white, from the runtime; 0: the game's
layout(constant_id = 30001) const float RDX_SPLIT = 0.0;      // MKW_RDX_SPLIT: pixels left of it stay the game's
// Binding 0 is already shared by every stage. viewport.z selects the curve, w is the comparison x. The three floats after
// point_size hold saturation and highlight offsets from unity, and the fraction kept on the game's curve.
layout(std140, binding = 0) uniform RdxSupport {
    layout(offset = 160) vec4 viewport;
    layout(offset = 1392) vec4 controls;
} rdx;
const vec3 RDX_Y_P3 = vec3(0.228974564, 0.691738522, 0.079286914);
const float RDX_REF_EXPOSURE = 1.4827717799416489;   // ACES(0.18) / 0.18
const float RDX_CONE_EXPONENT = 1.3355037565264822;
const float RDX_HUE_CLIP = 0.5;
// (rows written as columns: v * M is M times v)
const mat3 RDX_P3_TO_709 = mat3(1.22493971, -0.22493853, -0.00000152,
                                -0.04205663, 1.04205709, 0.00000141,
                                -0.01963776, -0.07863596, 1.09827377);
const mat3 RDX_TO_RATIO = mat3(1.51324785, 3.64325256, 0.39905514,
                               0.55073221, 4.31962362, 0.68519973,
                               0.14901612, 0.51444296, 4.89209648);
const mat3 RDX_TO_2020 = mat3(3.09283412, -2.19752558, 0.10469146,
                              -0.24194003, 1.40626676, -0.16432673,
                              -0.05344957, 0.03725273, 1.01619683);
const mat3 RDX_TO_P3 = mat3(4.22701706, -3.35165471, 0.12463762,
                            -0.46166943, 1.65594667, -0.19427713,
                            -0.04087748, 0.00411622, 1.03676126);
const vec3 RDX_Y709 = vec3(0.2126390059, 0.7151686788, 0.0721923154);

float rdx_min3(vec3 v) { return min(min(v.x, v.y), v.z); }
float rdx_max3(vec3 v) { return max(max(v.x, v.y), v.z); }
float rdx_mean3(vec3 v) { return (v.x + v.y + v.z) * (1.0 / 3.0); }

// PsychoV35 of u (linear BT.709); the result in linear Display-P3, fitted under peak in BT.2020
vec3 rdx_psychov35(vec3 u, float gain, float peak, float cone) {
    vec3 m = abs(u);
    vec3 fit = clamp(m * (m * 2.51 + 0.03) / (m * (m * 2.43 + 0.59) + 0.14), 0.0, 1.0);
    float fmin = rdx_min3(fit), frange = rdx_max3(fit) - fmin;
    bool neutral = frange == 0.0;
    float span = neutral ? 1.0 : frange, low = rdx_min3(m), wide = rdx_max3(m) - low;
    vec3 moved = (fit - fmin) / span * wide + low;
    moved = mix(moved, -moved, lessThan(u, vec3(0.0)));
    if (neutral) moved = u;
    vec3 bent = (moved - u) * RDX_HUE_CLIP + u;
    float y = dot(RDX_Y709, u), by = dot(RDX_Y709, bent);
    if (y > 0.0 && by > 0.0) u = bent * (y / by);

    float anchor = clamp(gain * (0.18 * RDX_REF_EXPOSURE) / peak, 1e-6, 0.95);
    float rest = 1.0 - anchor;
    float expo = cone / rest, offs = log2(anchor / rest);
    vec3 ratio = max(u * RDX_TO_RATIO, vec3(0.0));
    vec3 latent = expo * log2(max(ratio, vec3(1e-30))) + offs;
    vec3 response = 1.0 / (1.0 + exp2(-latent));
    vec3 deficit = 1.0 / (1.0 + exp2(latent));
    float rmean = rdx_mean3(response), dmean = rdx_mean3(deficit);
    vec3 residual = rmean > 0.5 ? dmean - deficit : response - rmean;
    float radius = length(residual);
    vec3 dir = radius > 0.0 ? residual / radius : vec3(0.0);
    vec3 source = ratio - rdx_mean3(ratio);
    float sradius = length(source);
    vec3 middle = sradius > 0.0 ? source / sradius + dir : dir;
    float mlen = length(middle);
    if (sradius > 0.0 && radius > 0.0 && mlen > 0.0) dir = middle / mlen;

    float level = peak * rmean, headroom = peak * dmean;
    vec3 off = peak * radius * dir;
    vec3 t = off * RDX_TO_2020;
    float s = 1.0;
    for (int i = 0; i < 3; i++)
        s = min(s, t[i] > 0.0 ? headroom / t[i] : t[i] < 0.0 ? level / -t[i] : 1.0);
    return max(level + (off * s) * RDX_TO_P3, vec3(0.0));
}

// V(x) = x P / (1 + (P-1)(1-x)^k) on the game's linear shoulder segment. At x = .18 the
// PsychoV cone is x V'(x)/V(x). Match that local contrast and fade back to the original highlight roll-off.
float rdx_cone(float k, float expansion, float y) {
    float slope = 1.0 + (0.18 / 0.82) * k * expansion / (1.0 + expansion);
    return mix(slope, RDX_CONE_EXPONENT, smoothstep(0.18, 1.0, y));
}

// RenoDX Neutwo (MIT, Carlos Lopez, src/shaders/tonemap/neutwo.hlsl at b3ed369424f77005afe8e43825506f4f8ace7cf9).
// Extend the native result along its RGB ray, using the exposed scene for details lost at the shoulder.
// If the display has less room than the game uses, compress just the top of the native result instead.
vec3 rdx_neutwo(vec3 x, vec3 original, float P, float peak) {
    float n = rdx_max3(original);
    if (peak > P) {
        float d = max(rdx_max3(x) - 1.0, 0.0);
        float t = d * d / (1.0 + d);
        float h = peak - P;
        float extra = h * t * inversesqrt(t * t + h * h);
        return original * (1.0 + extra / P);
    }
    if (peak == P) return original;
    float knee = max(0.75 * peak, 2.0 * peak - P);
    float t = max(n - knee, 0.0), h = peak - knee;
    return original * (1.0 + (h * t * inversesqrt(t * t + h * h) - t) / max(n, 1e-6));
}

// Peak and reference white are fixed points of the highlight control. Saturation changes about P3
// luminance. Limit added chroma along the same hue to keep all three channels in range.
vec3 rdx_grade(vec3 c, float peak, float sat, float highlights) {
    float m = rdx_max3(c);
    if (highlights != 0.0 && m > 1.0 && peak > 1.0)
        c *= 1.0 + highlights * (m - 1.0) * clamp((peak - m) / (peak - 1.0), 0.0, 1.0) / m;
    if (sat == 0.0) return c;
    float y = dot(c, RDX_Y_P3);
    vec3 dc = c - y;
    // PsychoV fits the peak in BT.2020. A P3 component can already exceed it. Limit only *added*
    // chroma, otherwise moving one step either way from 100% abruptly desaturates those colors.
    float limit = min(y / max(-rdx_min3(dc), 1e-7), max(peak - y, 0.0) / max(rdx_max3(dc), 1e-7));
    float amount = min(1.0 + sat, max(1.0, limit));
    return max(y + dc * amount, vec3(0.0));
}

// x: exposed linear P3, 1 = paper white. original is the same tap after HDR expansion, before scale and filtering.
vec3 rdx_tone(vec3 x, vec3 original, float P, float k) {
    if (P < 1.0 || k < 0.0) return original;
    float peak = RDX_HEADROOM > 0.0 ? max(RDX_HEADROOM, 1.0) : P;
    vec3 mapped;
    if (rdx.viewport.z == 2.0) {
        mapped = rdx_neutwo(x, original, P, peak);
    } else {
        float expansion = (P - 1.0) * pow(0.82, k);
        float game_mid = 0.18 * P / (1.0 + expansion);
        bool matched = rdx.viewport.z == 1.0;
        float cone = matched ? rdx_cone(k, expansion, dot(x, RDX_Y_P3)) : RDX_CONE_EXPONENT;
        mapped = rdx_psychov35(x * RDX_P3_TO_709, game_mid / (0.18 * RDX_REF_EXPOSURE), peak, cone);
        if (matched) {
            // Original chromaticity at the new luminance, easing into PsychoV before the game loses detail.
            float y = dot(original, RDX_Y_P3);
            if (y > 1e-7) {
                vec3 native_color = original * (dot(mapped, RDX_Y_P3) / y);
                mapped = mix(native_color, mapped, smoothstep(0.18, 1.0, rdx_max3(x)));
            }
        }
    }
    return rdx_grade(mapped, peak, rdx.controls.y, rdx.controls.z);
}

"""


class Skip(Exception):
    pass


# 1.9.0 Grand Prix: these four fragment programs cover the 33 HUD draws between the scene and PQ encoding.
# Exact program keys as in spirv/, independent of the translator. Unknown programs stay untouched.
HUD = {
    "9f1944be5292adfa2d2ce90f9cf0646344d2149d27effcd933ef744b30f9dd9d",  # digits
    "1bcfbf9b0a1b81c2891f0767815915c2702bdf593d77e4bcb780dd09b3bf750a",  # icons
    "aeb3a7acd1ffd45d69b0241660c548998b55f9174f4dc299e7473a5c6c5e8be7",  # map
    "21829337bd4d5e620571134d5169c24765b3d7c33dc133317a5154aa5ba706c7",  # panels
}


def rewrite_hud(glsl):
    """Apply a linear gain to the source color before blending, including paths that return early."""
    outputs = re.findall(r"^layout\(location = (\d+)\) out (\w+) (\w+);", glsl, re.M)
    if len(outputs) != 1 or outputs[0][:2] != ("0", "vec4") or glsl.count("void main()") != 1:
        raise Skip("unexpected HUD outputs")
    for layout in re.findall(r"layout\s*\(([^)]*)\)", glsl):
        if re.search(r"\bbinding\s*=\s*0\b", layout) and not re.search(r"\bset\s*=\s*[1-9]\d*\b", layout):
            raise Skip("HUD already uses set 0 binding 0")
    body = glsl.replace("void main()", "void draw_hud()")
    return body + """
layout(constant_id = 30001) const float RDX_SPLIT = 0.0;
layout(std140, binding = 0) uniform HudSupport {
    layout(offset = 144) vec4 inverse_viewport;
    layout(offset = 160) vec4 viewport;
} hud;
void main()
{
    draw_hud();
    float gain = hud.inverse_viewport.z;
    if (gain != 0.0 && gl_FragCoord.x >= max(RDX_SPLIT, hud.viewport.w))
        %s.rgb *= 1.0 + gain;
}
""" % outputs[0][2]


def rewrite(glsl):
    # the HDR mode's test: if (M == 6.0), M the flushed c[7].x of a constant bank U
    mode = None
    for m in re.finditer(r"if \((_\d+) == 6\.0\)", glsl):
        v = m.group(1)
        d = re.search(r"float " + v + r" = \(abs\((_\d+)\) < [^;]*\? 0\.0 : \1;", glsl)
        src = d.group(1) if d else v
        u = re.search(r"float " + src + r" = uintBitsToFloat\((_\d+)\._m0\[7\]\.x\);", glsl)
        if u:
            mode = (v, u.group(1))
            break
    if not mode:
        raise Skip("no HDR mode test")
    ubo = mode[1]
    # the shoulder: exp2(fma(X, A, B)) for the three exposed channels X (a float, or a uint's bits), one A and B
    sh = re.findall(
        r"exp2\(fma\((_\d+|uintBitsToFloat\(_\d+\)), (_\d+|uintBitsToFloat\([^()]*\)), "
        r"(_\d+|uintBitsToFloat\([^()]*\))\)\)",
        glsl,
    )
    groups = {}
    for x, a, b in sh:
        groups.setdefault((a, b), set()).add(x)
    xs = next((v for v in groups.values() if len(v) == 3), None)
    if not xs:
        raise Skip("no shoulder of three channels")
    xvar = {x: re.search(r"_\d+", x).group(0) for x in xs}
    # one declared inside a block is copied, where it is made, to a variable of main's top level
    captured = {}
    for x, v in xvar.items():
        if re.search(r"^    (?:precise )?(?:float|uint) " + v + r"\b", glsl, re.M):
            continue
        d = list(re.finditer(r"^(\s+)(?:precise )?(?:float|uint) " + v + r" = .*;$", glsl, re.M))
        if len(d) != 1:
            raise Skip("an exposed channel not made once")
        captured[x] = (d[0].end(), d[0].group(1), "_rdx_c%d" % len(captured))
    outs = re.findall(r"^    (_\d+)\.([xyzw]) = (.*);$", glsl, re.M)
    out = {k: (o, rhs) for o, k, rhs in outs}
    if not set("xyz") <= set(out) or len({out[k][0] for k in "xyz"}) != 1:
        raise Skip("target 0 not written once per channel at the end")
    # each channel's exposed value: from its write back to the HDR mode's block, then to the nearest shoulder input
    m6 = re.search(r"if \(" + mode[0] + r" == 6\.0\)\s*\{", glsl)
    i, depth = m6.end(), 1
    while depth:
        depth += {"{": 1, "}": -1}.get(glsl[i], 0)
        i += 1
    block = glsl[m6.end() : i]
    assigns = {}
    for v, rhs in re.findall(r"^\s*(?:precise )?(?:float |uint |int |bool )?(_\d+) = (.*);$", glsl, re.M):
        assigns.setdefault(v, []).append(rhs)
    in_block = dict(re.findall(r"^\s*(_\d+) = floatBitsToUint\((_\d+)\);$", block, re.M))

    def nearest(start, goal, limit):
        seen, level = set(start), list(start)
        for _ in range(limit):
            hit = {g for g in goal for v in level if goal[g] == v}
            if hit:
                return hit
            nxt = []
            for v in level:
                for rhs in assigns.get(v, []):
                    for t in re.findall(r"_\d+", rhs):
                        if t not in seen:
                            seen.add(t)
                            nxt.append(t)
            level = nxt
        return set()

    chan, target = {}, {}
    for c in "xyz":
        start = re.findall(r"_\d+", out[c][1])
        q = nearest(start, {u: u for u in in_block}, 10)
        if len(q) != 1:
            raise Skip("channel %s not traced to the HDR mode's block" % c)
        target[c] = q.pop()
        x = nearest([in_block[target[c]]], xvar, 6)
        if len(x) != 1:
            raise Skip("channel %s not traced to one shoulder input" % c)
        chan[c] = x.pop()
    if len(set(chan.values())) != 3:
        raise Skip("the channels share a shoulder input")
    # The race shaders run the HDR block for each of four taps, then scale and filter. Mapping the
    # final output with the last tap's exposure lets a zero-weight neighbor change the whole pixel.
    # Substitute only the three expanded channels here. Leave the game's scale and weights intact.
    exposed = ", ".join(captured[x][2] if x in captured else x for x in chan.values())
    native = ", ".join(in_block[t] for t in target.values())
    start = glsl.rindex("\n", 0, i - 1) + 1
    indent = glsl[start : i - 1] + "    "
    if indent.strip() or any(pos > start for pos, _, _ in captured.values()):
        raise Skip("unexpected HDR block layout")
    lines = [
        "if (gl_FragCoord.x >= max(RDX_SPLIT, rdx.viewport.w))",
        "{",
        f"    vec3 _rdx = rdx_tone(vec3({exposed}), vec3({native}),",
        f"                         uintBitsToFloat({ubo}._m0[6].x), uintBitsToFloat({ubo}._m0[6].z));",
        *(f"    {t} = floatBitsToUint(_rdx.{c});" for c, t in target.items()),
        "}",
    ]
    glsl = glsl[:start] + "".join(indent + line + "\n" for line in lines) + glsl[start:]
    for x, (pos, ind, name) in sorted(captured.items(), key=lambda kv: -kv[1][0]):
        glsl = glsl[:pos] + "\n%s%s = %s;" % (ind, name, x) + glsl[pos:]
    if captured:
        i = glsl.index("void main()\n{\n") + len("void main()\n{\n")
        glsl = glsl[:i] + "".join("    float %s = 0.0;\n" % v[2] for v in captured.values()) + glsl[i:]
    i = glsl.index("void main()")
    return glsl[:i] + RDX.strip() + "\n\n" + glsl[i:]


def tool(dirs, name):
    exe = name + (".exe" if os.name == "nt" else "")
    for d in dirs:
        p = os.path.join(d, exe)
        if os.path.isfile(p):
            return p
    p = shutil.which(name)
    if not p:
        sys.exit("renodx.py: %s not found (the package's setup/glslc, or a Vulkan SDK's Bin: --tools)" % name)
    return p


CURVE = [struct.pack("<f", v) for v in (
    -1.44269502162933349609375, 0.586600005626678466796875, 0.715200006961822509765625, 0.2125999927520751953125, 6.0,
)]  # fmt: skip


def candidate(path):
    with open(path, "rb") as f:
        d = f.read()
    if not all(v in d for v in CURVE):  # the bytes anywhere first: almost no program passes, and it is a C search
        return False
    ws = set(struct.unpack("<%dI" % (len(d) // 4), d[: len(d) // 4 * 4]))
    return all(struct.unpack("<I", v)[0] in ws for v in CURVE)


INPUTS = "inputs.tsv"  # in --out: the tool's id, then per program its key, size, write time and verdict
# verdicts: "game" no tone curve, "plain" a curve without the HDR mode, "none" one left as the game's, "curve" and "hud"
# edited; a tool that failed has none, so the next run tries again
EDITED = ("curve", "hud")


def tool_id(tools):
    """What a verdict depends on besides the program: this file and the package's tools (by size: a version's binary)."""
    h = hashlib.sha256()
    with open(os.path.abspath(__file__), "rb") as f:
        h.update(f.read())
    h.update(repr([os.path.getsize(t) for t in tools]).encode())
    return h.hexdigest()


def read_known(folder, tid):
    """{key: (size, write time, verdict, edited SPIR-V or None)} of an earlier run of the same tool in folder."""
    known = {}
    try:
        with open(os.path.join(folder, INPUTS), encoding="ascii") as f:
            if f.readline().strip() != tid:
                return {}
            for line in f:
                key, size, mtime, verdict = line.rstrip("\n").split("\t")
                data = None
                if verdict in EDITED:
                    with open(os.path.join(folder, key + ".spv"), "rb") as spv:
                        data = spv.read()
                known[key] = (int(size), int(mtime), verdict, data)
    except (OSError, ValueError):  # none there, or a damaged one: everything again
        return {}
    return known


def run_tool(args):
    return subprocess.run(args, capture_output=True, text=True, errors="replace")


def edit(key, spv, out, tmp, tools, keep_glsl):
    """(verdict or None, why it was left): the program's replacement written to out."""
    opt, cross, glslang, val = tools
    hud = key in HUD
    if not hud and not candidate(spv):
        return "game", ""
    # optimized first: the setup's SPIR-V is O0 with the translator's registers as variables (r0.., p0..,
    # reused), where the dataflow below cannot be followed; -O gives SSA values again, and keeps the bindings
    # and locations the runtime's reflection of the game's program names (11801bf9 on main 7e49ba8: 0 of 24
    # edited without it, 19/11/2026)
    ospv = os.path.join(tmp, key + ".opt.spv")
    r = run_tool([opt, "-O", "--strip-debug", spv, "-o", ospv])
    if r.returncode:
        return None, "spirv-opt: " + r.stderr.strip()[:80]
    # The overlay shaders demote fragments to helpers, which requires Vulkan semantics.
    r = run_tool([cross, ospv] + (["--vulkan-semantics"] if hud else []))
    if r.returncode:
        return None, "spirv-cross: " + r.stderr.strip()[:80]
    none = os.path.join(out, key + ".none")  # (the runtime logs these as left the game's)
    try:
        text = rewrite_hud(r.stdout) if hud else rewrite(r.stdout)
    except Skip as e:
        if "no HDR mode test" in str(e):
            return "plain", str(e)
        open(none, "w").close()
        return "none", str(e)
    src, dst = os.path.join(tmp, key + ".frag"), os.path.join(out, key + ".spv")
    with open(src, "w", newline="\n") as f:
        f.write(text)
    c = run_tool([glslang, "-V", "--target-env", "vulkan1.3", "-S", "frag", "-o", dst, src])
    if c.returncode == 0:
        c = run_tool([val, "--target-env", "vulkan1.3", dst])
    if c.returncode:
        msg = [l for l in (c.stdout + c.stderr).splitlines() if "ERROR" in l or "error" in l]
        if os.path.exists(dst):
            os.remove(dst)
        open(none, "w").close()
        return None, "build: " + (msg[0] if msg else "failed")[:140]
    if keep_glsl:
        shutil.copy(src, os.path.join(out, key + ".frag"))
    return ("hud" if hud else "curve"), ""


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--spirv", required=True, help="the game's spirv folder")
    ap.add_argument("--tools", action="append", default=[], help="folder of spirv-cross, glslangValidator, spirv-val")
    ap.add_argument("--out", help="where the programs go (default <spirv>-renodx, where the runtime reads them)")
    ap.add_argument("--base", help="an earlier run's folder: what it found in the programs not written since is reused")
    ap.add_argument("--clean", action="store_true", help="remove the generated folder and stop")
    ap.add_argument("--keep-glsl", action="store_true", help="also write the edited GLSL beside the SPIR-V")
    a = ap.parse_args()
    dirs = a.tools + ([os.path.join(os.environ["VULKAN_SDK"], "Bin")] if os.environ.get("VULKAN_SDK") else [])
    out = a.out or os.path.normpath(a.spirv) + "-renodx"
    if a.clean:
        shutil.rmtree(out, ignore_errors=True)
        return
    tools = [tool(dirs, n) for n in ("spirv-opt", "spirv-cross", "glslangValidator", "spirv-val")]
    tid = tool_id(tools)
    known = {} if a.keep_glsl else read_known(out, tid) or (read_known(a.base, tid) if a.base else {})
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    with os.scandir(a.spirv) as it:  # (its stat opens no file on Windows)
        programs = sorted((e.name[:-4], e.path, e.stat()) for e in it
                          if e.name.endswith(".spv") and not e.name.endswith(".cs.spv"))  # fmt: skip

    def one(program):
        key, spv, st = program
        size, mtime, verdict, data = known.get(key, (None, None, None, None))
        if (size, mtime) != (st.st_size, st.st_mtime_ns):
            return (*edit(key, spv, out, tmp, tools, a.keep_glsl), True)
        if data is not None:
            with open(os.path.join(out, key + ".spv"), "wb") as f:
                f.write(data)
        elif verdict == "none":
            open(os.path.join(out, key + ".none"), "w").close()
        return verdict, "as in the last run" if verdict in ("plain", "none") else "", False

    with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max(4, os.cpu_count() or 1)) as pool:
        results = list(pool.map(one, programs))
    skipped = [(key, why) for (key, _, _), (_, why, _) in zip(programs, results) if why]
    made = sum(v in EDITED for v, _, _ in results)
    edited_curves = sum(v == "curve" for v, _, _ in results)
    with open(os.path.join(out, INPUTS), "w", encoding="ascii", newline="\n") as f:
        f.write(tid + "\n")
        for (key, _, st), (verdict, _, _) in zip(programs, results):
            if verdict:
                f.write("%s\t%d\t%d\t%s\n" % (key, st.st_size, st.st_mtime_ns, verdict))
    print("renodx.py: %d of %d programs read" % (sum(new for _, _, new in results), len(programs)))
    for k, why in skipped:
        print("skip %s: %s" % (k[:16], why))
    print("renodx.py: %d programs, %d left as the game's" % (made, len(skipped)))
    if not edited_curves:  # even if overlay shaders succeeded
        # every tone curve found and none edited: the translator's output changed shape (main 7e49ba8's O0 SPIR-V did,
        # 19/11/2026). An error, so the setup does not record the tone mapper as made and tries again next time
        shutil.rmtree(out)  # the menu detects the directory and the runtime loads any files left in it
        sys.exit("renodx.py: no tone curve program could be edited")
    if made > edited_curves:
        # The menu can offer the slider only if setup actually produced at least one HUD program.
        open(os.path.join(out, "hud.ready"), "w").close()


if __name__ == "__main__":
    main()
