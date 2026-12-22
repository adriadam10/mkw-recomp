"""The barrier before a dispatch (runtime/gfx/vk/exec/vk_exec_ops.c dispatch_barrier) with MKW_DISPATCH_NOBARRIER=1:
none right after another dispatch, one after anything else recorded, and one when a whole-target clear still waits for a
pass (MKW_CLEAR_LOAD_OP, #1316): it has recorded nothing, and only the barrier emits it before a dispatch that may read
what it clears. With 0, always one.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_ops_barrier.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_ops.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct { int in_pass, last_dispatch, recorded; uint16_t pend_clr_mask; } VkExec;
static int nobarrier, barriers;
static int rt_knob(const char *name, const char *def) { (void)name, (void)def; return nobarrier; }
#define RT_KNOB_ON(m) ((m) == 1)
static void rt_log(const char *f, ...) { (void)f; }
static void vk_exec_barrier(VkExec *ex) { ex->pend_clr_mask = 0, barriers++; }
#include "cut.c"
int main(int argc, char **argv) {   // NOBARRIER IN_PASS LAST_DISPATCH RECORDED PENDING_CLEARS
    (void)argc;
    nobarrier = atoi(argv[1]);
    VkExec ex = {atoi(argv[2]), atoi(argv[3]), atoi(argv[4]), (uint16_t)atoi(argv[5])};
    dispatch_barrier(&ex);
    printf("%d\n", barriers);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static void dispatch_barrier(")
    return srccut.build(tmp_path_factory.mktemp("dispatch_barrier"), HARNESS, {"cut.c": cut})


@pytest.mark.parametrize(
    ("state", "barriers"),
    [
        (("1", "0", "4", "4", "0"), "0"),  # right after a dispatch
        (("1", "0", "4", "5", "0"), "1"),  # something was recorded since
        (("1", "1", "4", "4", "0"), "1"),  # inside a pass
        (("1", "0", "4", "4", "256"), "1"),  # a depth clear waits for a pass
        (("0", "0", "4", "4", "0"), "1"),  # MKW_DISPATCH_NOBARRIER=0
    ],
)
def test_the_barrier_before_a_dispatch(exe: Path, state: tuple[str, ...], barriers: str) -> None:
    assert srccut.run(exe, *state).stdout.strip() == barriers
