"""The submit an early read of a page waits for (MKW_EARLY_READ=3, wait_for of runtime/core/memory/memory_early.c, cut from
the source):

- the writer before the newest while the GPU is at it, as on the console right after a submit;
- the newest writer once the game was told that submit is done with the GPU still at it (MKW_FENCE_LATE, MKW_FENCE_EARLY):
  with the one before, a race a frame ahead read the shadow cascades of a frame earlier and drew 30 to 55 % more;
- none for what the GPU is done with.

Usage: uv run pytest tests/runtime/core/memory/test_memory_early.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory_early.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define PAGE 0x1000ull
static int mem_fence_early, mem_fence_late;
static uint64_t mem_early_rel, lastf[4], prevf[4], *mem_lastf = lastf, *mem_prevf = prevf;
#include "wait.inc"
int main(int argc, char **argv) {   // the two newest writers, the GPU's, what the game was told is done, which switch
    (void)argc;
    prevf[1] = strtoull(argv[1], NULL, 10), lastf[1] = strtoull(argv[2], NULL, 10);
    mem_early_rel = strtoull(argv[4], NULL, 10);
    mem_fence_late = argv[5][0] == 'l', mem_fence_early = argv[5][0] == 'e';
    printf("%d", (int)wait_for(PAGE, strtoull(argv[3], NULL, 10)));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int told_early(") + srccut.function(SOURCE, "static uint64_t wait_for(")
    return srccut.build(tmp_path_factory.mktemp("early"), HARNESS, {"wait.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("prev", "last", "gpu", "told", "how", "waits"),
    [
        (20, 30, 15, 0, "no", 20),  # behind the GPU's fences: the one before the newest
        (20, 30, 20, 0, "no", 0),
        (20, 30, 20, 30, "late", 30),  # a frame ahead, told 30 is done: its own bytes
        (20, 30, 15, 30, "late", 30),
        (20, 30, 20, 30, "early", 30),
        (20, 30, 15, 20, "late", 20),  # 30 is only submitted: the console's GPU has barely begun it
        (20, 30, 20, 20, "late", 0),
        (20, 30, 30, 30, "late", 0),  # the GPU is done with both
    ],
)
def test_which_submit_an_early_read_waits_for(
    exe: Path, prev: int, last: int, gpu: int, told: int, how: str, waits: int
) -> None:
    assert srccut.output(exe, str(prev), str(last), str(gpu), str(told), how) == str(waits)
