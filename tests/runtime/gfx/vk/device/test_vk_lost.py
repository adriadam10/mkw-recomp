"""Which results count as a lost GPU (vk_lost, runtime/gfx/vk/device/vk.h): AMD's Windows driver answers
VK_ERROR_UNKNOWN once it reset a hung GPU, and with VK_ERROR_DEVICE_LOST alone that log ended without the report. Every
place that writes the report asks vk_lost.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_lost.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk.h"

HARNESS = r"""
#include <stdio.h>
typedef enum { VK_SUCCESS = 0, VK_TIMEOUT = 2, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, VK_ERROR_DEVICE_LOST = -4,
               VK_ERROR_UNKNOWN = -13 } VkResult;
#include "lost.inc"
int main(void) {
    printf("%d%d%d%d%d\n", vk_lost(VK_ERROR_DEVICE_LOST), vk_lost(VK_ERROR_UNKNOWN), vk_lost(VK_SUCCESS),
           vk_lost(VK_TIMEOUT), vk_lost(VK_ERROR_OUT_OF_DEVICE_MEMORY));
    return 0;
}
"""


def test_unknown_is_a_lost_gpu(tmp_path: Path) -> None:
    exe = srccut.build(tmp_path, HARNESS, {"lost.inc": srccut.function(SOURCE, "static inline int vk_lost(")})
    assert srccut.run(exe).stdout == "11000\n"


def test_every_report_asks_vk_lost() -> None:
    calls = [line for f in (ROOT / "runtime/gfx/vk").rglob("*.c") for line in f.read_text(encoding="utf-8").splitlines()
             if "vk_exec_recent_log();" in line]  # fmt: skip
    assert len(calls) >= 5 and all("vk_lost(r)" in line for line in calls), calls
