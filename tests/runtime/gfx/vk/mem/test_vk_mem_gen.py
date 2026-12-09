"""Double-buffered gen_drain and consecutive stamp coalescing in runtime/gfx/vk/mem/vk_mem_gen.c."""

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_gen.c"


DRAIN_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static PlatMutex gen_lock;
static uint32_t gen_now = 1;
static int gstamp_held, stamp_calls, saw_held_during_stamp;
static int trylock_ok = 0;

static int nvn_gpu_only(uint64_t a) { (void)a; return 0; }
static void mem_marks_covered(uint64_t a, uint64_t sz) { (void)a, (void)sz; }
static int plat_mutex_trylock(PlatMutex *m) { (void)m; return trylock_ok; }
static void plat_mutex_lock(PlatMutex *m) { if (m != &gen_lock) gstamp_held = 1; }
static void plat_mutex_unlock(PlatMutex *m) { if (m != &gen_lock) gstamp_held = 0; }
static void vk_mem_grow(void **p, int *cap, size_t sz) {
    *cap = *cap ? *cap * 2 : 4;
    *p = realloc(*p, (size_t)*cap * sz);
}
static void stamp_range(uint64_t lo, uint64_t hi, uint32_t g, int cpu) {
    (void)lo, (void)hi, (void)g, (void)cpu;
    stamp_calls++;
    if (gstamp_held) saw_held_during_stamp++;
}

#include "drain.inc"

int main(void) {
    // Contended gen_lock: duplicate consecutive stamps coalesce; gen_drain stamps without holding gstamp_lock
    written_stamp(0x1000, 0x1000, 1);
    written_stamp(0x1000, 0x1000, 1);   // coalesced
    written_stamp(0x2000, 0x1000, 0);
    gen_drain();
    printf("%d %d %u %d\n", stamp_calls, saw_held_during_stamp, gen_now, ngstamp);
    return 0;
}
"""


def test_gen_drain_double_buffers_and_coalesces(tmp_path: Path) -> None:
    cuts = {
        "drain.inc": srccut.between(SOURCE, "typedef struct { uint64_t lo, hi; int cpu; } GStamp;", "void gen_lock_x(")
        + srccut.function(SOURCE, "static void written_stamp(")
    }
    exe = srccut.build(tmp_path, DRAIN_HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "2 0 3 0"
