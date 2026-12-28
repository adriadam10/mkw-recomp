"""Memory a thread of the runtime reads while the game goes on (mem_pin_read, runtime/core/memory/memory.c), cut from the
real source. A texture made ahead of its first draw is read from the game's pages by a thread the game knows nothing of:
the game may unmap them at that moment, and the read would then fault.

- the game's unmap of a range being read waits until the read is over, and does not wait for reads elsewhere; so do a
  smaller heap and a stack moved out of the range.
- a range already unmapped gives no pin; neither does the 17th read at once, and a pin given back can be taken again.

Usage: uv run pytest tests/runtime/core/memory/test_memory_pin.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/memory/memory.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
typedef int PlatMutex, PlatCond;
#define PLAT_COND_INIT 0
static PlatMutex lock;
static uint64_t mapped_to = 0x10000;
static void plat_mutex_lock(PlatMutex *m) { if ((*m)++) printf("locked twice "); }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static void plat_cond_broadcast(PlatCond *c) { ++*c; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m);
void mem_unpin_read(int pin);
#include "pins.inc"
static int guest_readable(uint64_t a, uint64_t n, int alias) { (void)alias; return a + n <= mapped_to; }

static int held[32], n_held;
static void plat_cond_wait(PlatCond *c, PlatMutex *m) {   // the readers finish, the oldest first
    (void)c;
    printf("wait ");
    if (!n_held) printf("for no one "), exit(1);
    --*m;
    mem_unpin_read(held[0]);
    for (int i = 1; i < n_held; i++) held[i - 1] = held[i];
    n_held--;
    ++*m;
}

int main(int argc, char **argv) {
    for (int i = 1; i < argc; i++) {
        uint64_t a, n;
        sscanf(argv[i] + 1, "%llx:%llx", (unsigned long long *)&a, (unsigned long long *)&n);
        if (argv[i][0] == 'r') {   // a read starts
            int p = mem_pin_read(a, n);
            if (p) held[n_held++] = p;
            printf(p ? "reads " : "no ");
        } else {                   // the game unmaps
            plat_mutex_lock(&lock);
            pins_wait(a, n);
            plat_mutex_unlock(&lock);
            printf("unmapped ");
        }
    }
    printf(lock ? "left locked\n" : "\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "static int overlaps(") + srccut.between(
        SOURCE, "// mem_pin_read: what threads", "// ---- 0x01 SetHeapSize"
    )
    return srccut.build(tmp_path_factory.mktemp("pins"), HARNESS, {"pins.inc": cut})


def run(exe: Path, *args: str) -> str:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.strip()


def test_an_unmap_waits_for_the_reads_over_it(exe: Path) -> None:
    assert run(exe, "r1000:1000", "r3000:800", "u1800:2000") == "reads reads wait wait unmapped"


def test_an_unmap_elsewhere_does_not_wait(exe: Path) -> None:
    assert run(exe, "r1000:1000", "u2000:1000", "u0:1000") == "reads unmapped unmapped"


def test_unmapped_memory_gives_no_pin(exe: Path) -> None:
    assert run(exe, "rf800:1000", "uf000:1000") == "no unmapped"


def test_seventeen_reads_at_once(exe: Path) -> None:
    assert run(exe, *["r1000:100"] * 17, "u1000:1", "r2000:100") == " ".join(
        ["reads"] * 16 + ["no"] + ["wait"] * 16 + ["unmapped", "reads"]
    )


def test_the_games_unmap_looks_at_the_pins() -> None:
    unmap = srccut.function(SOURCE, "static uint32_t alias_map(")
    assert "    if (unmap) {\n        pins_wait(a, n);\n" in unmap


def test_so_do_a_smaller_heap_and_a_moved_stack() -> None:
    # right after the lock, before anything the wait could make out of date
    heap = srccut.function(SOURCE, "uint32_t mem_set_heap_size(")
    assert "lock(&lock);\n    if (size < heap_size) pins_wait(L.heap.base + size, heap_size - size);" in heap
    move = srccut.function(SOURCE, "static uint32_t stack_move(")
    assert "lock(&lock);\n    if (!unmap) pins_wait(src, n);" in move
