"""The texture precheck of MKW_REPLAY_PAR in runtime/gfx/vk/exec/vk_exec_par.c, cut from the real source with the
texture cache scripted: every texture slot a submission may sample is noted as the walk finds its binding, and checked
once, under one texture lock, before the chunks start (#449's chunks again for split-screen frames; lpc1: 142 ms a
second of lock waits when each chunk thread took it):

- tid_note keeps the slot id (the low 20 bits of the handle) of every bound texture, empty ones left out, growing its
  list past its first 4096.
- precheck checks only the slots noted since the last call, skips the ones the cache already checked in this epoch,
  and takes the lock once per call (none when nothing is new).

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void rt_fatal(const char *f, ...) { printf("fatal: %s\n", f); exit(3); }
static struct { uint32_t *tids; int ntid, ctid, pre_from; uint64_t n_pre, pre_ns; } P;
static uint64_t kern_now_ns(void) { return 0; }
static uint32_t vk_texture_epoch(void) { return 7; }
static int locks;
static void vk_texture_lock(void) { locks++; }
static void vk_texture_unlock(void) {}
static int vk_texture_checked(int id, uint32_t ep) { return ep == 7 && id % 2 == 0; }   // even slots: checked already
static int vk_texture_by_id_locked(int id, void *a, void *b) { (void)a, (void)b; printf("check %#x\n", id); return 1; }

static uint32_t vk_texture_precheck_batch(const uint32_t *tids, int n) {
    uint32_t ep = vk_texture_epoch(), done = 0;
    int locked = 0;
    for (int i = 0; i < n; i++) {
        if (!vk_texture_checked((int)tids[i], ep)) {
            if (!locked) vk_texture_lock(), locked = 1;
            vk_texture_by_id_locked((int)tids[i], NULL, NULL);
            done++;
        }
    }
    if (locked) vk_texture_unlock();
    return done;
}

#include "par.inc"

int main(int argc, char **argv) {
    (void)argc;
    if (!strcmp(argv[1], "note")) {
        uint64_t h[4] = {0x700000003ull, 0, 0x123456ull, 0x5};
        tid_note(h, 4);
        for (int i = 0; i < P.ntid; i++) printf("%#x ", P.tids[i]);
        printf("n %d\n", P.ntid);
        uint64_t many[5000];
        for (int i = 0; i < 5000; i++) many[i] = (uint64_t)i + 1;
        tid_note(many, 5000);
        printf("n %d cap %d last %#x\n", P.ntid, P.ctid, P.tids[P.ntid - 1]);
        tid_reset();
        tid_note(h, 4);
        printf("after_reset %d\n", P.ntid);
    }
    if (!strcmp(argv[1], "pre")) {
        uint64_t a[3] = {1, 2, 3}, b[2] = {5, 6};
        tid_note(a, 3);
        precheck();
        printf("locks %d n_pre %llu\n", locks, (unsigned long long)P.n_pre);
        precheck();   // nothing new: no lock
        tid_note(b, 2);
        precheck();
        printf("locks %d n_pre %llu\n", locks, (unsigned long long)P.n_pre);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.between(SOURCE, "static uint64_t tid_seen", "static void precheck(")
        + srccut.function(SOURCE, "static void precheck(")
    )
    flags = ("-std=gnu11", "-Wall", "-Werror")
    return srccut.build(tmp_path_factory.mktemp("vk_exec_par"), HARNESS, {"par.inc": cut}, flags=flags)


def out(exe: Path, case: str) -> list[str]:
    r = srccut.run(exe, case)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


def test_bound_texture_slots_are_noted(exe: Path) -> None:
    # 0x3 and 0x5 are deduplicated when 1..5000 are noted, leaving 5001 unique ids; tid_reset clears the seen bitset.
    assert out(exe, "note") == ["0x3 0x23456 0x5 n 3", "n 5001 cap 8192 last 0x1388", "after_reset 3"]


def test_precheck_checks_new_unchecked_slots_once_per_call(exe: Path) -> None:
    # 1 and 3 checked (2 was already), one lock; a call with nothing new takes none; then 5 (6 was already)
    assert out(exe, "pre") == ["check 0x1", "check 0x3", "locks 1 n_pre 2", "check 0x5", "locks 2 n_pre 3"]


HEAD_HARNESS = r"""
#include <stdio.h>
#include <string.h>

static struct { int pipe_now, threads, head_draws, head_auto, head_ab, last_big_draws; } P;
static int ab_val;
static int rt_ab(void) { return ab_val; }

#include "head.inc"

int main(void) {
    P.pipe_now = 1, P.threads = 5, P.head_draws = 256, P.head_auto = 1, P.head_ab = 0;
    P.last_big_draws = 1800;
    int a = use_serial_head();   // 1P: keep serial head
    P.last_big_draws = 4800;
    int b = use_serial_head();   // 2P+: skip serial head when auto
    P.head_auto = 0;
    int c = use_serial_head();   // explicit MKW_REPLAY_PAR_HEAD=256: honored even at 4800 draws
    P.head_ab = 1, ab_val = 0;
    int d = use_serial_head();   // ab block A: on
    ab_val = 1;
    int e = use_serial_head();   // ab block B: off
    printf("%d %d %d %d %d\n", a, b, c, d, e);
    return 0;
}
"""


def test_serial_head_auto_skips_large_split_screen_submissions(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define HEAD_AUTO_DRAWS", "static int par_run(")
    exe = srccut.build(tmp_path, HEAD_HARNESS, {"head.inc": cut}, flags=("-std=gnu11", "-Wall", "-Werror"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "1 0 1 1 0"
