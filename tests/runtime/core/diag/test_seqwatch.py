"""Where the menu phase watch reads its table (runtime/core/diag/seqwatch.c seqwatch_init), the lines cut from the
source and run in a folder of the test:

- the table the setup writes into the game folder (seq_nodes-<version>.tsv) comes first, then a source checkout's
  build/ (seq_nodes.tsv for 1.0.0), and MKW_SEQ_NODES over both (2bdaa846: only build/ was read, so a player's
  "Straight to" never pressed through the menus); without any the watch is off and says where it looked.
- fn_new_object (MKW_FN_WATCH): past the function's line limit, each object's first call still gets its line, and one
  after a second without calls; 4 to 19 of a race's 24 karts were listed, others in each run.

Usage: uv run pytest tests/runtime/core/diag/test_seqwatch.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/seqwatch.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLAT_PATH_MAX 512
typedef struct { int number; } RtVersion;
static RtVersion ver;
static const RtVersion *rt_version(void) { return &ver; }
static const char *cfg_game_dir(void) { return "game"; }
static const char *cfg_get(const char *k) { return getenv(k); }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
}

static void table(void) {
#include "table.inc"
    fclose(f);
}

int main(int argc, char **argv) {   // VERSION
    ver.number = atoi(argv[1]);
    table();
    (void)argc;
    return 0;
}
"""


OBJECTS = r"""
#include <stdint.h>
#include <stdio.h>
#define FN_MAX 8
#include "objects.inc"
int main(void) {
    int n = 0;
    for (uint64_t frame = 1; frame <= 50; frame++)
        for (uint64_t obj = 1; obj <= 24; obj++) n += fn_new_object(0, obj << 4, frame);
    printf("%d ", n);
    printf("%d ", fn_new_object(0, 16, 100) + fn_new_object(0, 16, 170) + fn_new_object(1, 16, 170));
    for (uint64_t obj = 100; obj < 300; obj++) n += fn_new_object(0, obj << 4, 171);
    printf("%d\n", n);
    return 0;
}
"""


def test_every_object_of_a_watched_function_is_named(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define FN_OBJS", "static int nfnw;")
    r = srccut.run(srccut.build(tmp_path, OBJECTS, {"objects.inc": cut}))
    assert r.stdout == "24 2 64\n", r.stdout + r.stderr  # the table's 64, and no line for the rest


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "    char own[48], setup[", "    char line[256];")
    return srccut.build(tmp_path_factory.mktemp("seq"), HARNESS, {"table.inc": cut})


@pytest.mark.parametrize(
    ("files", "version", "env", "says"),
    [
        (["game/seq_nodes-180.tsv", "build/seq_nodes-180.tsv"], 180, None, "seq: phases from game/seq_nodes-180.tsv"),
        (["build/seq_nodes-180.tsv"], 180, None, "seq: phases from build/seq_nodes-180.tsv"),
        (["build/seq_nodes.tsv"], 100, None, "seq: phases from build/seq_nodes.tsv"),
        (["game/seq_nodes-180.tsv", "mine.tsv"], 180, "mine.tsv", "seq: phases from mine.tsv"),
        ([], 180, None, "seq: no game/seq_nodes-180.tsv nor build/seq_nodes-180.tsv"),
    ],
)
def test_where_the_table_is_read(
    exe: Path, tmp_path: Path, files: list[str], version: int, env: str | None, says: str
) -> None:
    for f in files:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text("# getter slot name\n")
    e = {k: v for k, v in os.environ.items() if k != "MKW_SEQ_NODES"} | ({"MKW_SEQ_NODES": env} if env else {})
    r = subprocess.run([str(exe), str(version)], cwd=tmp_path, env=e, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.startswith(says), r.stdout + r.stderr  # 2bdaa846
