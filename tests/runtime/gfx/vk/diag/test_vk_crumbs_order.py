"""The breadcrumb report's order of the unfinished marks (runtime/gfx/vk/diag/vk_crumbs.c next_in_cb), cut from the source: only marks of the last finished one's command buffer, after its end, whatever ids other threads took meanwhile.

Why: issue #1171's logs listed every id between the last finished mark and the last started one; with MKW_REPLAY_PAR
several threads take ids at once, so work of other command buffers was named among the hang's.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/diag/vk_crumbs.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>

typedef void *VkCommandBuffer;
enum { VK_CRUMB_UPLOAD, VK_CRUMB_PASS, VK_CRUMB_DRAW };
typedef struct { uint32_t id, past; VkCommandBuffer cb; uint8_t kind; uint64_t frame; } Mark;
#include "next.inc"

#define A ((void *)1)
#define B ((void *)2)
#define N 16
static Mark ring[N];
static void put(uint32_t id, void *cb, int kind, uint64_t frame) {
    ring[id % N] = (Mark){.id = id, .cb = cb, .kind = (uint8_t)kind, .frame = frame};
}

int main(void) {
    put(20, A, VK_CRUMB_DRAW, 5);
    put(21, B, VK_CRUMB_DRAW, 5);     // another thread's
    put(22, A, VK_CRUMB_UPLOAD, 5);   // the other ring's
    put(23, A, VK_CRUMB_DRAW, 5);
    put(24, B, VK_CRUMB_DRAW, 5);
    put(25, A, VK_CRUMB_DRAW, 6);     // the command buffer again in a later frame
    assert(next_in_cb(ring, N, 20, 20, 25) == 23);
    assert(next_in_cb(ring, N, 20, 23, 25) == 0);
    assert(next_in_cb(ring, N, 20, 20, 22) == 0);
    assert(next_in_cb(ring, N, 21, 21, 25) == 24);

    put(30, A, VK_CRUMB_PASS, 7);     // its draws 31 and 32 ended before it did
    put(31, A, VK_CRUMB_DRAW, 7);
    put(32, A, VK_CRUMB_DRAW, 7);
    put(33, A, VK_CRUMB_PASS, 7);
    assert(next_in_cb(ring, N, 30, 32, 33) == 33);

    put(46, B, VK_CRUMB_DRAW, 8);     // took 30's slot
    assert(next_in_cb(ring, N, 30, 30, 46) == 0);
    return 0;
}
"""


def test_only_the_same_command_buffer_after_the_end(tmp_path: Path) -> None:
    cc = shutil.which("clang") or shutil.which("cc") or shutil.which("gcc")
    if not cc:
        pytest.skip("no C compiler")
    source = SOURCE.read_text(encoding="utf-8")
    start = source.index("static uint32_t next_in_cb(")
    end = source.index("\n}\n", start) + 3
    (tmp_path / "next.inc").write_text(source[start:end], encoding="utf-8")
    harness = tmp_path / "main.c"
    harness.write_text(HARNESS, encoding="utf-8")
    executable = tmp_path / "next_in_cb.exe"
    subprocess.run([cc, "-std=c11", str(harness), "-o", str(executable)], check=True, timeout=30)
    result = subprocess.run([str(executable)], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
