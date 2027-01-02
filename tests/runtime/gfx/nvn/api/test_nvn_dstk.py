"""Draw call stacks (runtime/gfx/nvn/api/nvn_dstk.c, ctl "drawstacks N"), the whole file built with a model guest stack:

- for the N frames after the request, each draw is counted by its guest call stack, walked up the frame-pointer chain
  (return address, then each record's), and by the depth target bound; the walk stops at a record that does not go
  up the stack, and the frames before the request count nothing (7cee2258, #430: the stacks that tell what a parked
  player's view draws).
- the first draw past the window logs one line per stack, main+ offsets for the game's code, then the count.

Usage: uv run pytest tests/runtime/gfx/nvn/api/test_nvn_dstk.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/api/nvn_dstk.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef struct { uint64_t x[31], sp; } Cpu;
static struct { uint64_t frames; } gfx_counters;
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    putchar('\n');
}

#include "dstk.inc"

int main(void) {
    // a guest stack: two frame records above sp, the second pointing back down (a corrupt chain stops there)
    static uint64_t stack[16];
    stack[4] = (uint64_t)(uintptr_t)&stack[8], stack[5] = 0x7000000200ull;   // {previous fp, return address}
    stack[8] = (uint64_t)(uintptr_t)&stack[4], stack[9] = 0x7000000300ull;
    Cpu c = {{0}, (uint64_t)(uintptr_t)stack};
    c.x[29] = (uint64_t)(uintptr_t)&stack[4], c.x[30] = 0x7000000100ull;
    gfx_counters.frames = 10;
    nvn_dstk_request(2);                 // frames 11 and 12
    nvn_dstk_draw(&c);                   // frame 10: before the window
    gfx_counters.frames = 11;
    nvn_dstk_rt((const void *)0x5000);
    nvn_dstk_draw(&c), nvn_dstk_draw(&c);
    nvn_dstk_rt((const void *)0x6000);   // the other view's depth target
    nvn_dstk_draw(&c);
    gfx_counters.frames = 13;
    nvn_dstk_draw(&c);                   // past the window: the report
    nvn_dstk_draw(&c);                   // and nothing after it
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "platform/platform.h"', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("dstk"), HARNESS, {"dstk.inc": body})


def test_the_stacks_of_a_window_of_frames(exe: Path) -> None:
    out = srccut.output(exe)
    stack = "main+0x100 <- main+0x200 <- main+0x300"
    assert sorted(out.splitlines()) == sorted([  # 7cee2258, #430
        "ctl: drawstacks for frames 11-12",
        f"dstk: f0 depth 0x5000 n2 {stack}",
        f"dstk: f0 depth 0x6000 n1 {stack}",
        "dstk: 2 stacks over frames 11-12",
    ])
