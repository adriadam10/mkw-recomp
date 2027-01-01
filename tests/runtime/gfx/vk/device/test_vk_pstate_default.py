"""Which clocks MKW_GPU_CLOCKS asks amdgpu for (runtime/gfx/vk/device/vk_pstate.c mode_from_cfg), cut from the source:
by default the peak on a discrete AMD GPU, the standard state on a Steam Deck, and nothing on an RX 9000, which the pin
kept at 139 W and "100 %" busy for the same 60 fps it gives at 57 W (#700), nor on another integrated GPU. A value set
by the player wins on all of them.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_pstate_default.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_pstate.c"

HARNESS = r"""
#include <stdio.h>
#include <string.h>
#include "mode.inc"

// argv: the GPU's name, 1 if discrete, the setting ("-": unset)
int main(int argc, char **argv) {
    struct { const char *deviceName; } p = {argv[1]};
    const char *e = argc > 3 && strcmp(argv[3], "-") ? argv[3] : NULL;
    int discrete = argv[2][0] == '1';
    #include "gpu.inc"
    printf("%d\n", argc > 4 ? win_mode_from_cfg(e, discrete) : mode_from_cfg(e, discrete, deck, rdna4));
    return 0;
}
"""

NONE, STANDARD, PEAK, ADAPT = 0, 1, 4, -1
RX9070 = "AMD Radeon RX 9070 XT (RADV GFX1201)"
RX9060 = "AMD Radeon RX 9060 XT (RADV GFX1200)"
RX6700 = "AMD Radeon RX 6700 XT (RADV NAVI22)"
DECK = "AMD Custom GPU 0932 (RADV VANGOGH)"
APU = "AMD Radeon 660M (RADV REMBRANDT)"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    enums = "\n".join(re.findall(r"^enum \{ (?:PSTATE_NONE|MODE_AB).*?\};", text, re.M))
    gpu = "\n".join(re.findall(r"^    int (?:deck|rdna4) = .*$", text, re.M))
    mode = enums + "\n" + srccut.function(ROOT / "runtime/core/diag/perf.c", "int rt_ab_mode(")
    mode += srccut.function(SOURCE, "static int mode_from_cfg(")
    mode += srccut.function(SOURCE, "static int win_mode_from_cfg(")
    cuts = {"mode.inc": mode, "gpu.inc": gpu}
    return srccut.build(tmp_path_factory.mktemp("pstate-mode"), HARNESS, cuts)


@pytest.mark.parametrize(
    "name,discrete,setting,want",
    [
        (RX9070, 1, "-", NONE), (RX9060, 1, "auto", NONE), (RX9070, 1, "peak", PEAK),
        (RX6700, 1, "-", PEAK), (RX6700, 1, "off", NONE), (RX6700, 1, "adaptive", ADAPT),
        (DECK, 0, "-", STANDARD), (APU, 0, "-", NONE), (APU, 0, "standard", STANDARD),
    ],
)  # fmt: skip
def test_the_clocks_asked_for(exe: Path, name: str, discrete: int, setting: str, want: int) -> None:
    r = srccut.run(exe, name, str(discrete), setting)
    assert (r.returncode, r.stdout.strip()) == (0, str(want)), r.stderr


@pytest.mark.parametrize(("setting", "want"), [("ab", -2), ("ab2", -4), ("ab3", -5), ("ab4", 0)])
def test_both_drivers_use_the_selected_schedule(exe: Path, setting: str, want: int) -> None:
    for args in ((), ("win",)):
        r = srccut.run(exe, RX6700, "1", setting, *args)
        assert (r.returncode, r.stdout.strip()) == (0, str(want)), r.stderr
