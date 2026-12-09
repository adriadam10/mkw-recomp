"""The host depth around a host function call (runtime/cpu/hostfn.c hostfn_tracked), cut from the source with model
guest threads:

- the call raises the calling thread's depth and lowers the depth of the thread that comes back, which a fiber switch
  may have changed (6de057f0: a fiber resumed on another thread left one thread's depth raised for ever and lowered
  the other's below zero); at depth 0 a pending preemption is let go on that thread.

Usage: uv run pytest tests/runtime/cpu/test_hostfn.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/cpu/hostfn.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct Cpu { void *thread; } Cpu;
typedef void (*GuestFn)(Cpu *);
typedef struct { int depth, pending, left; } Thread;
static Thread threads[2];
static int *kern_host_depth(void *t) { return &((Thread *)t)->depth; }
static int kern_preempt_pending(void *t) { return ((Thread *)t)->pending; }
static void kern_host_left(void *t) { ((Thread *)t)->left++; }

#include "tracked.inc"

static void plain(Cpu *c) { (void)c; }
static void switch_to_fiber(Cpu *c) { c->thread = &threads[1]; }   // the fiber comes back on thread 1

int main(int argc, char **argv) {   // plain|fiber: one call from thread 0, whose depth was 0 and thread 1's 1
    threads[0].pending = threads[1].pending = 1;
    threads[1].depth = 1;
    Cpu c = {&threads[0]};
    hostfn_tracked(&c, argv[1][0] == 'f' ? switch_to_fiber : plain);
    printf("%d %d %d %d\n", threads[0].depth, threads[1].depth, threads[0].left, threads[1].left);
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static inline void hostfn_tracked(")
    return srccut.build(tmp_path_factory.mktemp("hostfn"), HARNESS, {"tracked.inc": cut})


@pytest.mark.parametrize(
    ("call", "says"),
    [
        ("plain", "0 1 1 0"),  # back to 0 on its thread, which lets its preemption go
        ("fiber", "1 0 0 1"),  # 6de057f0: thread 1 comes back and is the one lowered
    ],
)
def test_the_depth_of_the_thread_that_comes_back(exe: Path, call: str, says: str) -> None:
    r = srccut.run(exe, call)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stderr
