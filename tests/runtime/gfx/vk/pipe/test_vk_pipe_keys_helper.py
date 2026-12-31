"""The thread that builds a pipeline library for a waiting draw (lib_helper in runtime/gfx/vk/pipe/vk_pipe_keys.c), cut
from the real source: the replay thread starts it, and a thread starts on its creator's processors, so it goes to the
frame's processors before it takes the lock and builds. Otherwise a draw's two helpers share the replay's one processor.
It does not take the priority of the frame's threads: a build is the driver's, and may take minutes (#36).

Usage: uv run pytest tests/runtime/gfx/vk/pipe/test_vk_pipe_keys_helper.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/pipe/vk_pipe_keys.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>

typedef struct { int b, kind, s, k, l; } LibJob;
static struct { int lock; } P;
static struct { int helpers; } U = {1};
static void vk_place_helper(void) { puts("place"); }
void vk_frame_thread(void) { puts("priority"); }
static void plat_mutex_lock(int *m) { (void)m, puts("lock"); }
static void plat_mutex_unlock(int *m) { (void)m, puts("unlock"); }
static void lib_build(int b, int kind, int *s, int *k, int l) { (void)b, (void)kind, (void)s, (void)k, (void)l, puts("build"); }

#include "helper.inc"

int main(void) {
    lib_helper(calloc(1, sizeof(LibJob)));
    printf("helpers %d\n", U.helpers);
}
"""


def test_helper_leaves_the_replays_processor_before_it_builds(tmp_path: Path) -> None:
    body = srccut.function(SOURCE, "static void lib_helper(")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"helper.inc": body}))
    assert r.stdout.split("\n")[:5] == ["place", "lock", "build", "unlock", "helpers 0"], r.stderr
