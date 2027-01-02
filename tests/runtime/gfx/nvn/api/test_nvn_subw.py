"""The write ranges a submit is known by (MKW_EARLY_SUBMASK, runtime/gfx/nvn/api/nvn_subw.c, cut from the source): a range
that comes back after others counts once, so a submit that binds the same buffers over and over stays known. With only the
last 16 kept apart, a quarter of a race's submits went over the limit and were unknown.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_subw.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = srccut.ROOT / "runtime/gfx/nvn/api/nvn_subw.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { int unknown; } NvnSubw;
enum { UNK_FULL, UNK_KINDS };
static void unknown(NvnSubw *w, int why) { w->unknown = why + 1; }
#include "sink.inc"
int main(int argc, char **argv) {   // distinct ranges, times each comes, in turns; then the next submit's first
    (void)argc, (void)n_sub, (void)n_known, (void)n_unk;
    static NvnSubw w;
    S.w = &w, S.sub = 1;
    for (int t = 0; t < atoi(argv[2]); t++)
        for (int i = 0; i < atoi(argv[1]); i++) sub_sink(NULL, 0x200000000ull + 0x1000ull * (unsigned)i, 0x100, 0);
    printf("%d %s", S.n, w.unknown ? "unknown" : "known");
    S.n = 0, S.sub++;
    sub_sink(NULL, 0x200000000ull, 0x100, 0);
    printf(" %d", S.n);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(SOURCE, "#define SUBW_MAX", "#define PW_N")
        + srccut.between(SOURCE, "static struct {\n    int on, n;", "static void sub_sink(")
        + srccut.function(SOURCE, "static void sub_sink(")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("subw"), HARNESS, {"sink.inc": cut}, flags=flags)


def test_ranges_that_come_back_count_once(exe: Path) -> None:
    n, known, after = srccut.output(exe, "200", "50").split()
    assert (int(n) < 1024, known, after) == (True, "known", "1")


def test_more_distinct_ranges_than_fit_are_unknown(exe: Path) -> None:
    assert srccut.output(exe, "9000", "1").split()[1] == "unknown"
