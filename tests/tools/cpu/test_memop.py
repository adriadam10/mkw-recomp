"""tools/cpu/memop.py, the AArch64 word helpers of the lifter's differential tests:

- mem_regs / mem_operand: the base and index registers and displacement of a load or store, SP and the frame pointer
  by number (31, 29), so the test points the base into its own memory; a word without a memory operand gives none
  (50c4c00e: stores through a base the test did not set faulted on the unmapped page-marks table).
- shape: registers (SP and the zero registers too) and numbers abstracted to one key per form.

memop.py is loaded from its file (SOURCE), so a copy of it with a fix undone (tools/tests/undo_fix.py) is what runs.

Usage: uv run pytest tests/tools/cpu/test_memop.py
"""

from __future__ import annotations

from pathlib import Path
from types import ModuleType

import pytest
import toolmod

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "tools/cpu/memop.py"


@pytest.fixture(scope="module")
def memop() -> ModuleType:
    return toolmod.load(SOURCE)


@pytest.mark.parametrize(
    ("word", "operand"),
    [
        (0xF8626820, (1, 2, 0)),  # ldr x0, [x1, x2]
        (0xF94007E0, (31, None, 8)),  # ldr x0, [sp, #8]
        (0xB81F83A3, (29, None, -8)),  # stur w3, [x29, #-8]
        (0xA9BF7BFD, (31, None, -16)),  # stp x29, x30, [sp, #-16]!
        (0x8B020020, (None, None, 0)),  # add x0, x1, x2
    ],
)
def test_memory_operand(memop: ModuleType, word: int, operand: tuple) -> None:
    assert memop.mem_operand(word) == operand  # 50c4c00e
    assert memop.mem_regs(word) == operand[:2]


def test_shape(memop: ModuleType) -> None:
    assert memop.shape("ldr x0, [x1, #0x18]") == "ldr x, [x, #]"
    assert memop.shape("str wzr, [sp, #-8]") == "str w, [s, #]"
    assert memop.shape("fmov d3, #1.5") == "fmov d, #"
    assert memop.shape("ldp q0, q1, [x2], #32") == "ldp q, q, [x], #"
