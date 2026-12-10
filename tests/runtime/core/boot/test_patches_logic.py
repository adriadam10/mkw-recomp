"""runtime/core/boot/patches.c's logichz hosts (the game logic at N Hz), cut from the source and run without the game:

- the present interval reaches the ModuleSystem unchanged, never 0: main+0x1ca400 (1.9.0 main+0x7e7b0) finishes its
  substeps when interval - 1 == the substep, so a 0 hung every race at 120 Hz (fps-libres, lhz120tt2-gc8);
- LogicData.frames60 hands out the 60 Hz frames of each image (120 Hz: 0, 1, 0, 1; 144 Hz: 60 in 144 images),
  the remainder restarting when N changes (time trial back to 60);
- the step's values at N (1/N, N, 2/N, N/2, 1/(2N)) for the constant sites, the console's at 60;
- the step record gets {1/N s, 60/N frames}.

Usage: uv run pytest tests/runtime/core/boot/test_patches_logic.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/boot/patches.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct { uint64_t x[32]; } Cpu;
#define LOGIC_DATA 0x000
static int hz = 60;
static int frame_logic_hz(void) { return hz; }
#include "logic.inc"

static uint8_t page[0x1000], sys_[0x600];
static LogicData *data(void) { return (LogicData *)(page + LOGIC_DATA); }

static void image(uint32_t interval) {   // what main+0x45e790 does once per image: str w8, [x19, #0x50c]
    Cpu c = {0};
    c.x[8] = interval;
    c.x[19] = (uint64_t)(uintptr_t)sys_;
    host_logic_copy(&c);
}

int main(int argc, char **argv) {
    logic_page = (uint64_t)(uintptr_t)page;
    hz = atoi(argv[1]);
    int images = atoi(argv[2]);
    uint32_t interval = (uint32_t)atoi(argv[3]);
    unsigned sum = 0;
    for (int i = 0; i < images; i++) {
        image(interval);
        printf("%u %u %.9g\n", *(uint32_t *)(sys_ + 0x50c), data()->frames60, data()->frames60f);
        sum += data()->frames60;
    }
    LogicData *d = data();
    printf("sum %u values %.9g %.9g %.9g %.9g %.9g\n", sum, d->step, d->rate, d->step2, d->rate2, d->half_step);
    float rec[3] = {0};
    Cpu c = {0};
    c.x[8] = (uint64_t)(uintptr_t)rec;
    host_logic_step(&c);
    printf("record %.9g %.9g\n", rec[0], rec[1]);
    if (argc > 4) {   // then N changes (time trial at 60): the remainder starts over
        hz = atoi(argv[4]);
        image(1);
        printf("after %u\n", data()->frames60);
    }
    return 0;
}
"""


def f(x: float) -> str:
    """x as C prints a float with %.9g."""
    return f"{struct.unpack('<f', struct.pack('<f', x))[0]:.9g}"


def run(tmp_path: Path, *args: str) -> list[str]:
    cut = srccut.between(SOURCE, "// The game at N Hz", "static void logic_hz_set(")
    exe = srccut.build(tmp_path, HARNESS, {"logic.inc": cut})
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_120_hz_keeps_the_interval_and_hands_out_60_hz_frames(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "8", "1")
    assert (
        out[:8] == ["1 0 0.5", "1 1 0.5"] * 4
    )  # the interval as NVN gave it, never 0; a 60 Hz frame every other image
    assert out[8] == f"sum 4 values {f(1 / 120)} 120 {f(2 / 120)} 60 {f(1 / 240)}"
    assert out[9] == f"record {f(1 / 120)} 0.5"


def test_144_hz_gives_60_frames_a_second(tmp_path: Path) -> None:
    out = run(tmp_path, "144", "144", "1")
    pairs = [line.split() for line in out[:144]]
    assert {p[0] for p in pairs} == {"1"} and {p[1] for p in pairs} == {"0", "1"}
    assert out[144].startswith("sum 60 ")


def test_a_slow_image_counts_its_vsyncs(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "4", "2")  # 60 fps at 120 Hz: interval 2, one 60 Hz frame each
    assert out[:4] == ["2 1 1"] * 4


def test_60_hz_is_the_console(tmp_path: Path) -> None:
    out = run(tmp_path, "60", "3", "1", "60")
    assert out[:3] == ["1 1 1"] * 3
    assert out[3] == f"sum 3 values {f(1 / 60)} 60 {f(1 / 30)} 30 {f(1 / 120)}"
    assert out[4] == f"record {f(1 / 60)} 1"


def test_a_change_of_rate_restarts_the_remainder(tmp_path: Path) -> None:
    out = run(tmp_path, "120", "1", "1", "60")  # one image at 120 owes half a frame; at 60 a whole one, no carry
    assert out[0] == "1 0 0.5"
    assert out[-1] == "after 1"
