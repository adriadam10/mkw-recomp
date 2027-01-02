"""Room in video memory for the VRAM mirrors (runtime/gfx/vk/mem/vk_mem_mroom.c, MKW_MIRROR_ROOM), the whole file built over
a model pool index and budget:

- with the game a frame ahead a mirror fits up to a twentieth of the budget, without it up to an eighth.
- a pool refused while a race loads gets its mirror once the use is down again (flatcr2: 53 pools refused at a passing
  peak kept the game waiting for the whole GPU in every frame), after the GPU, which wrote into the imported pool, is
  waited for once; what does not fit yet is tried again later, and with nothing refused nothing is waited for.
- without the game a frame ahead a refusal is for good, as before.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_mroom.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_mroom.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
typedef struct PoolRec { uint64_t import_lo, import_hi; uint8_t mlater; int again; } PoolRec;
typedef struct { void *buf; } ent;
static struct { ent e[8]; int n; } pool_index;
#define VK_MEM_BLOCK (64ull << 20)
#define MIB (1ull << 20)
static PlatMutex pool_lock;
static void plat_mutex_lock_shared(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock_shared(PlatMutex *m) { (void)m; }
static const char *ahead, *cap;
static const char *rt_ahead(void) { return ahead; }
static const char *cfg_get(const char *n) { return !strcmp(n, "MKW_MIRROR_MIB") ? cap : NULL; }
static void rt_log(const char *f, ...) { (void)f; }
static int64_t m_live_bytes;
static uint64_t used, waits;
static int vk_mem_vram(uint64_t *u, uint64_t *b, int *exact) { *u = used, *b = 3524 * MIB, *exact = 1; return 1; }
static uint64_t vk_sync_issued(void) { return 7; }
static int vk_sync_fence_wait(uint64_t v, uint64_t ns) { (void)ns; waits += v == 7; return 1; }
static void mirror_again(PoolRec *r) { r->again++; }
#include "mroom.inc"

int main(int argc, char **argv) {
    (void)argc;
    ahead = argv[1], cap = argc > 2 ? argv[2] : NULL;
    printf("fits %d %d %d\n", mroom_fits(3000 * MIB, 3524 * MIB, MIB), mroom_fits(3166 * MIB, 3524 * MIB, MIB),
           mroom_fits(3400 * MIB, 3524 * MIB, MIB));
    PoolRec small = {0, 2 * MIB, 0, 0}, big = {0, 500 * MIB, 0, 0}, never = {0, MIB, 0, 0};
    PoolRec *all[] = {&small, &big, &never};
    for (int i = 0; i < 3; i++) pool_index.e[pool_index.n++].buf = all[i];
    pool_index.n++;   // an entry without a record
    used = 2858 * MIB;
    mroom_retry(60);
    printf("none refused: %d %d, %d waits\n", small.again, big.again, (int)waits);
    mroom_refused(&small), mroom_refused(&big);
    used = 3340 * MIB;
    mroom_retry(120);
    printf("at the peak: %d %d, %d waits\n", small.again, big.again, (int)waits);
    used = 2858 * MIB;
    mroom_retry(121);
    printf("not its turn: %d %d, %d waits\n", small.again, big.again, (int)waits);
    mroom_retry(180);
    printf("down again: %d %d, %d waits\n", small.again, big.again, (int)waits);
    used = 2000 * MIB;
    mroom_retry(240), mroom_retry(300);
    printf("more room: %d %d %d, %d waits\n", small.again, big.again, never.again, (int)waits);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = "\n".join(line for line in text.splitlines() if not line.startswith('#include "'))
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("vk_mem_mroom"), HARNESS, {"mroom.inc": cut}, flags=flags)


def test_a_refused_pool_gets_its_mirror_once_there_is_room(exe: Path) -> None:
    assert srccut.output(exe, "1").splitlines() == [
        "fits 1 1 0",
        "none refused: 0 0, 0 waits",
        "at the peak: 0 0, 0 waits",
        "not its turn: 0 0, 0 waits",
        "down again: 1 0, 1 waits",
        "more room: 1 1 0, 2 waits",
    ]


def test_without_the_game_a_frame_ahead_a_refusal_is_for_good(exe: Path) -> None:
    lines = srccut.output(exe, "0").splitlines()
    assert lines[0] == "fits 1 0 0"
    assert lines[-1] == "more room: 0 0 0, 0 waits"


def test_a_cap_on_the_mirrors_holds(exe: Path) -> None:
    assert srccut.output(exe, "1", "2").splitlines()[-1] == "more room: 1 0 0, 1 waits"
