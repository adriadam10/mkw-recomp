"""The order of the game's LDAR and STLR (runtime/cpu/cpu.h lda, stl), with the real header: two threads each store their
own word and then read the other's. On ARM one of the two always sees the other's store; as a plain x86 mov both can
read the old value, and a thread that looks whether anybody is there to tell never tells it.

Usage: uv run pytest tests/runtime/cpu/test_cpu_order.py
"""

from __future__ import annotations

from pathlib import Path
import os
import shutil
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]

MAIN = r"""
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#define RT_MARK(a) ((void)(a))   // no table of page marks here
#include "cpu.h"
uint8_t rt_patch_on[1];
enum { ROUNDS = 200000 };
static struct { _Alignas(128) uint32_t word, seen; } s[2];
static _Alignas(128) uint32_t turn[2], end[2], out[2];
static int lost;
static uint64_t at(void *p) { return (uint64_t)(uintptr_t)p; }

static void meet(uint32_t *at, int i, uint32_t r) {   // both threads are past round r of this meeting
    __atomic_store_n(&at[i], r, __ATOMIC_SEQ_CST);
    while (__atomic_load_n(&at[!i], __ATOMIC_SEQ_CST) < r) sched_yield();
}

static void *side(void *arg) {
    int i = arg != NULL;
    for (uint32_t r = 1; r <= ROUNDS; r++) {
        meet(turn, i, r);   // both start the round within a few cycles
        stl32(at(&s[i].word), r);
        s[i].seen = (uint32_t)lda32(at(&s[!i].word));
        meet(end, i, r);
        if (!i) lost += s[0].seen < r && s[1].seen < r;
        meet(out, i, r);
    }
    return NULL;
}

int main(void) {
    pthread_t t;
    pthread_create(&t, NULL, side, &t);
    side(NULL);
    pthread_join(t, NULL);
    printf("lost %d\n", lost);
    return 0;
}
"""


@pytest.mark.skipif(os.name == "nt", reason="its clang has no pthread.h; the header and the code it makes are the same")
@pytest.mark.skipif((os.cpu_count() or 1) < 2, reason="two threads at once need two processors")
def test_a_store_release_is_seen_before_the_load_acquire_after_it(tmp_path: Path) -> None:
    cc = shutil.which("clang")   # cpu.h is clang's, as the game code's build
    if not cc:
        pytest.skip("clang builds the game code")
    (tmp_path / "main.c").write_text(MAIN)
    exe = tmp_path / "order"
    subprocess.run([cc, "-std=gnu11", "-O1", f"-I{ROOT / 'runtime/cpu'}", "-o", exe, tmp_path / "main.c", "-pthread"],
                   check=True)  # fmt: skip
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.strip() == "lost 0"
