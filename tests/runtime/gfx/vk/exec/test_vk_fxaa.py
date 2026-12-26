"""MKW_FXAA's pass (runtime/gfx/vk/exec/vk_fxaa.c vk_fxaa_apply) is called by a draw whose render pass is already open:
it ends that pass to run a compute shader and must begin it again. Without it the game's SMAA blend was drawn outside of
any pass (vkCmdDraw-renderpass) and the race was black under the HUD (26/12/2026). Read in the source, as only a GPU
runs it.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_fxaa.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec/vk_fxaa.c"


def test_the_callers_pass_is_open_again() -> None:
    body = srccut.function(SOURCE, "int vk_fxaa_apply(")
    assert body.index("vk_exec_pass_end(ex);") < body.index("vk_picpass_run(") < body.index("vk_exec_pass_begin(ex);")
    run = srccut.function(SOURCE.with_name("vk_picpass.c"), "void vk_picpass_run(")
    assert "vkCmdDispatch(" in run and "ex->dirty = VK_EXEC_DIRTY_ALL;" in run
