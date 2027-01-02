"""The GLSL helpers and tables of sm86/translate/glsl/common.py: LDSM and MOVM run as C++ on synthetic 32-, 64- and
128-lane subgroups, and the constants the runtime and the translator must agree on.

- LDSM (ldmatrix) and MOVM (movmatrix) read and transpose within the caller's 32-lane warp, also where the host
  subgroup is 64 or 128 lanes wide (2f0d51f7: Polaris cannot be pinned to 32, and lanes 32-63 read lanes 0-31).
  Each warp has its own values, so a read from a neighbouring warp shows.
- SMEM_WRAP_SENTINEL is the value runtime/gfx/vk/pipe/vk_spirv_patch.c rewrites (78fe6d10: keep the two equal), and
  SMEM_PORTABLE_WORDS is 32 KiB of shared memory.
- FMUL .D2/.D4/.D8 and .M2/.M4/.M8 scale the product by exactly 1/n or n (74b2fd4d).
- NClamp has a vec2 overload, for HADD2.SAT (3cd0d744).

The shuffle and ballot helpers themselves are run by test_thread_warp32.py.

Usage: uv run pytest tests/sm86/translate/glsl/test_common.py
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess

import pytest
import toolmod

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "sm86/translate/glsl/common.py"
SPIRV_PATCH = ROOT / "runtime/gfx/vk/pipe/vk_spirv_patch.c"
# loaded from SOURCE itself, so a copy of it (tools/tests/undo_fix.py) is what runs
common = toolmod.load(SOURCE)

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
using uint = uint32_t;
struct uvec2 { uint x, y; };
struct uvec4 { uint v[4]; uint operator[](uint i) const { return v[i]; } };
// one subgroup, its lanes run one after the other: a shuffle reads the argument's value at the other lane
static uint gl_SubgroupInvocationID, gl_SubgroupSize, arg[128];
static uint smem[4096];
#define SMEM(i) smem[(i)]
static uint subgroupShuffle(uint v, uint l) { (void)v; return l < gl_SubgroupSize ? arg[l] : 0xdeadu; }
static uvec2 subgroupShuffle(uvec2 v, uint l) { return {subgroupShuffle(v.x, l), 0}; }
static uvec4 subgroupBallot(bool p) { (void)p; return {{0, 0, 0, 0}}; }
#include "helpers.inc"

int main(int argc, char **argv) {
    // argv[1]: movm, ldsm or ldsm-trans; argv[2]: the subgroup's width; then one value per lane
    gl_SubgroupSize = (uint)atoi(argv[2]);
    for (uint l = 0; l < gl_SubgroupSize; l++) arg[l] = (uint)strtoul(argv[3 + l], NULL, 0);
    for (uint i = 0; i < 4096; i++) smem[i] = i * 0x00010001u + 0x00200000u * (i & 7u);
    (void)argc;
    for (uint l = 0; l < gl_SubgroupSize; l++) {
        gl_SubgroupInvocationID = l;
        uint r = !strcmp(argv[1], "movm") ? movm(arg[l]) : ldsm(arg[l], 1u, !strcmp(argv[1], "ldsm-trans"));
        printf("%u\n", r);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"helpers.inc": common.WARP_FN + "\n" + common.LDSM_FN + "\n" + common.MOVM_FN + "\n"}
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("glsl_common"), HARNESS, cuts, flags=flags)


def run(exe: Path, op: str, values: list[int]) -> list[int]:
    r = subprocess.run([str(exe), op, str(len(values)), *map(str, values)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return [int(x) for x in r.stdout.split()]


def smem(i: int) -> int:
    return (i * 0x00010001 + 0x00200000 * (i & 7)) & 0xFFFFFFFF


def smem16(b: int) -> int:
    return (smem(b >> 2) >> ((b & 2) * 8)) & 0xFFFF


@pytest.mark.parametrize("width", [32, 64, 128])
def test_movm_transposes_within_each_warp(exe: Path, width: int) -> None:
    # warp w's matrix element (row, col) = w*1000 + row*8 + col, two 16-bit elements a lane
    def elem(w: int, row: int, col: int) -> int:
        return w * 1000 + row * 8 + col

    values = []
    for lane in range(width):
        w, t = divmod(lane, 32)
        row, q = divmod(t, 4)
        values.append(elem(w, row, 2 * q) | elem(w, row, 2 * q + 1) << 16)
    want = []
    for lane in range(width):
        w, t = divmod(lane, 32)
        row, q = divmod(t, 4)
        want.append(elem(w, 2 * q, row) | elem(w, 2 * q + 1, row) << 16)
    assert run(exe, "movm", values) == want


@pytest.mark.parametrize("trans", [False, True])
@pytest.mark.parametrize("width", [32, 64, 128])
def test_ldsm_reads_its_own_warps_row_addresses(exe: Path, width: int, trans: bool) -> None:
    # matrix 1's row addresses are in lanes 8..15 of each warp; warp w's rows start at byte 2048*w + 64*row
    values = [2048 * (lane // 32) + 64 * (lane % 8) for lane in range(width)]
    want = []
    for lane in range(width):
        w, t = divmod(lane, 32)
        r, q = divmod(t, 4)
        base = 32 * w
        if trans:
            c0, c1 = values[base + 8 + 2 * q], values[base + 8 + 2 * q + 1]
            want.append(smem16(c0 + 2 * r) | smem16(c1 + 2 * r) << 16)
        else:
            want.append(smem((values[base + 8 + r] >> 2) + q))
    assert run(exe, "ldsm-trans" if trans else "ldsm", values) == want


def test_shared_memory_wrap_sentinel_matches_the_runtime() -> None:
    m = re.search(r"#define SMEM_WRAP_SENTINEL (0x[0-9a-fA-F]+)u", SPIRV_PATCH.read_text(encoding="utf-8"))
    assert m and int(m.group(1), 16) == common.SMEM_WRAP_SENTINEL
    assert common.SMEM_PORTABLE_WORDS * 4 == 32 * 1024


def test_fmul_scales_are_exact_powers_of_two() -> None:
    want = {"D2": 0.5, "D4": 0.25, "D8": 0.125, "M2": 2.0, "M4": 4.0, "M8": 8.0}
    assert {k: float(v.removeprefix(" * ")) for k, v in common.FMUL_SCALE.items()} == want


def test_nclamp_has_a_vec2_overload() -> None:
    assert "vec2 nclamp(vec2 x, vec2 lo, vec2 hi);" in common.NMINMAX_FN
