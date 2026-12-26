"""MKW_VRS's side of the race's passes (runtime/gfx/vk/exec/vk_vrs.c), its decisions cut from the source and built:

- the race's passes take the mask (a depth buffer, or several targets) and the HUD's never does, as large as it may be:
  its text would be blurred by the picture behind it;
- a mask serves its own size and a step of the game's dynamic resolution, not another picture's;
- the caller's render pass, open before the mask is made, is open again after it, also when no image could be made.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_vrs.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_vrs.c"

MAIN = r"""
int main(int argc, char **argv) {
    int v[6] = {0};
    for (int i = 2; i < argc && i < 8; i++) v[i - 2] = atoi(argv[i]);
    if (argv[1][0] == 'p') printf("%d", race_pass(v[0], (uint32_t)v[1], (uint32_t)v[2]));
    else printf("%d", mask_fits((uint32_t)v[0], (uint32_t)v[1], (uint32_t)v[2], (uint32_t)v[3], (uint32_t)v[4]));
    return 0;
}
"""


@pytest.fixture(scope="module")
def ask(tmp_path_factory):
    spare = re.search(r"^#define SPARE .*$", SOURCE.read_text(encoding="utf-8"), re.M).group(0)
    code = "\n".join(["#include <stdint.h>", "#include <stdio.h>", "#include <stdlib.h>", spare,
                      srccut.function(SOURCE, "static int mask_fits("), srccut.function(SOURCE, "static int race_pass("), MAIN])
    exe = srccut.build(tmp_path_factory.mktemp("vrs"), code, {})
    return lambda *a: srccut.run(exe, *[str(v) for v in a]).stdout.strip() == "1"


@pytest.mark.parametrize(("depth", "colours", "layers", "want"), [
    (1, 1, 1, True), (0, 2, 1, True),      # geometry; the light over several targets
    (0, 1, 1, False),                      # the HUD, and the passes over the whole screen
    (1, 0, 1, False), (1, 1, 2, False),    # a shadow map; a layered target
])
def test_only_the_races_passes(ask, depth, colours, layers, want):
    assert ask("pass", depth, colours, layers) is want


def test_the_mask_serves_its_size_and_a_step_away(ask):
    assert ask("fits", 1280, 720, 1280, 720, 8)
    assert ask("fits", 1280, 720, 1272, 712, 8)
    assert not ask("fits", 1280, 720, 1296, 720, 8)
    assert not ask("fits", 1280, 720, 1920, 1080, 8)


def test_the_callers_pass_is_open_again() -> None:
    body = srccut.function(SOURCE, "void vk_vrs_mask(")
    assert body.index("vk_exec_pass_end(ex);") < body.index("vk_picpass_run(") < body.index("vk_exec_pass_begin(ex);")
    assert re.search(r"\n    vk_exec_pass_begin\(ex\);", body)   # outside of the branch that found an image
