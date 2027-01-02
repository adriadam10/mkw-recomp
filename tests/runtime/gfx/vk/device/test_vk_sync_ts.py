"""The GPU timing of the part being recorded (runtime/gfx/vk/device/vk_sync_ts.c), cut from the source:

- vk_ts_pending says whether the part being recorded has an open timestamp pair, so a chunk of MKW_REPLAY_PAR is
  ended (and its pair closed) on the thread that recorded it (13c1382f); none before vk_ts_begin, none after
  vk_ts_end, and none when timing is off (vk_ts_open gives -1).
- ts_uncounted gives a part's prologue its time, though its pair is read after the part's that it runs before, and
  counts no tick twice.
- busy_after gives how long the GPU worked after one of the game's timestamp reports (MKW_REPORT_GPU_BUSY), without the
  time it had nothing to do.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_sync_ts.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_sync_ts.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef void *VkCommandBuffer;
static int open_gives = 3, closed = -9;
static int ts_cur = -1;
static int vk_ts_open(VkCommandBuffer cb) { (void)cb; return open_gives; }
static void vk_ts_close(VkCommandBuffer cb, int pair, uint64_t fence) { (void)cb, (void)fence; closed = pair; }

#include "ts.inc"

int main(int argc, char **argv) {   // the pair vk_ts_open gives (-1: timing off)
    open_gives = atoi(argv[1]);
    int a = vk_ts_pending();
    vk_ts_begin(NULL);
    int b = vk_ts_pending();
    vk_ts_end(NULL, 7);
    int d = vk_ts_pending();
    printf("%d %d %d %d\n", a, b, d, closed);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "void vk_ts_begin(", "// An empty submission")
    return srccut.build(tmp_path_factory.mktemp("ts"), HARNESS, {"ts.inc": cut})


@pytest.mark.parametrize(("pair", "says"), [("3", "0 1 0 3"), ("0", "0 1 0 0"), ("-1", "0 0 0 -1")])
def test_a_part_with_an_open_pair(exe: Path, pair: str, says: str) -> None:
    r = srccut.run(exe, pair)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr  # 13c1382f


UNCOUNTED = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static uint64_t ts_last_end;

#include "un.inc"

int main(int argc, char **argv) {   // START END pairs, in the order the completion thread reads them
    for (int i = 1; i + 1 < argc; i += 2)
        printf("%llu ", (unsigned long long)ts_uncounted(strtoull(argv[i], 0, 10), strtoull(argv[i + 1], 0, 10)));
    return 0;
}
"""


@pytest.fixture(scope="module")
def uncounted(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "static uint64_t ts_uncounted(", "static void ts_read_cb(")
    return srccut.build(tmp_path_factory.mktemp("un"), UNCOUNTED, {"un.inc": cut})


@pytest.mark.parametrize(
    ("pairs", "says"),
    [
        ("100 200 60 90", "100 30"),  # a prologue read after its part
        ("100 200 60 90 300 400 210 290", "100 30 100 80"),  # one before each part
        ("100 200 150 300", "100 100"),  # overlapping parts: the shared ticks once
        ("100 200 60 120", "100 40"),  # a prologue still ending when its part begins
        ("100 200 210 300 150 205", "100 90 5"),  # only what lies after the part before is new
        ("100 200 120 180", "100 0"),  # inside the part: nothing new
    ],
)
def test_the_ticks_no_earlier_pair_counted(uncounted: Path, pairs: str, says: str) -> None:
    r = srccut.run(uncounted, *pairs.split())
    assert r.returncode == 0 and r.stdout.split() == says.split(), r.stderr


BUSY = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "busy.inc"

int main(int argc, char **argv) {   // FROM, then START END pairs in any order
    Busy b[8];
    int n = 0;
    for (int i = 2; i + 1 < argc; i += 2) b[n++] = (Busy){strtoull(argv[i], 0, 10), strtoull(argv[i + 1], 0, 10)};
    printf("%llu", (unsigned long long)busy_after(b, n, strtoull(argv[1], 0, 10)));
    return 0;
}
"""


@pytest.fixture(scope="module")
def busy(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "typedef struct { uint64_t s, e; } Busy;", "// Completion thread, at fence: ns of GPU")
    return srccut.build(tmp_path_factory.mktemp("busy"), BUSY, {"busy.inc": cut})


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ("100 100 200 300 400", "200"),  # idle from 200 to 300, the next part not recorded yet: not the GPU's work
        ("150 300 400 100 200", "150"),  # only what comes after the report, in any order
        ("100 100 200 150 180 190 250", "150"),  # overlapping parts once
        ("400 100 200 300 400", "0"),  # the frame's last report
    ],
)
def test_the_gpu_s_work_after_a_report(busy: Path, args: str, says: str) -> None:
    r = srccut.run(busy, *args.split())
    assert r.returncode == 0 and r.stdout == says, r.stderr
