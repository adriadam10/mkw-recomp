"""The freeze of runtime/core/hacks/freeze.c (freeze_present, F3/F4 with MKW_FREEZE_KEYS, ctl pause/step), cut from the
real source with the keys scripted per poll:

- F3 freezes the game in its present and again lets it go; a key held over several polls counts once.
- F4 lets one more frame through while frozen (and nothing while running); ctl's step N lets N frames through and
  then holds.
- a plugin's lock (hacks_locked) lets a frozen game go and keeps the keys from freezing it.

Usage: uv run pytest tests/runtime/core/hacks/test_freeze.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/freeze.c"

HARNESS = r"""
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { HACK_KEY_FREEZE, HACK_KEY_STEP };
static const char *script;   // per poll: '3' F3 held, '4' F4 held, 'L' locked, '.' nothing
static int tick, sleeps;
static char now(void) { return script[tick] ? script[tick] : '.'; }
static void pause_poll(void) {}
static int cfg_bool(const char *k) { (void)k; return 1; }
static int hacks_locked(void) { return now() == 'L'; }
static int input_hack_key(int k) { return now() == (k == HACK_KEY_FREEZE ? '3' : '4'); }
static void plat_sleep_ms(int ms) { (void)ms; sleeps++; if (script[tick]) tick++; else { printf("stuck\n"); exit(0); } }
static void rt_log(const char *f, ...) { (void)f; }

#include "freeze.inc"

// each present: the poll it started at, and how many sleeps it waited
int main(int argc, char **argv) {
    script = argv[1];
    if (argc > 2) freeze_set(1, atoll(argv[2]));
    for (int f = 0; f < 6; f++) {
        int at = tick, s0 = sleeps;
        freeze_present();
        printf("%d:%d ", at, sleeps - s0);
        if (script[tick]) tick++;   // the next frame's poll
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "static _Atomic int frozen;", "void freeze_set(")
    cut += "".join(
        srccut.function(SOURCE, h) for h in ("void freeze_set(", "static void keys(", "void freeze_present(")
    )
    return srccut.build(tmp_path_factory.mktemp("freeze"), HARNESS, {"freeze.inc": cut})


def run(exe: Path, *args: str) -> str:
    return srccut.output(exe, *args).strip()


def test_f3_freezes_and_lets_go(exe: Path) -> None:
    # frame 2 polls F3: frozen in that present, F3 held 3 more polls counts once, the press at poll 8 lets it go
    assert run(exe, "..3333..3......") == "0:0 1:0 2:6 9:0 10:0 11:0"


def test_f4_steps_one_frame(exe: Path) -> None:
    # frozen at frame 1; F4 at poll 3 lets that frame go; the next present holds until F4 again
    assert run(exe, ".3.4...4..3....") == "0:0 1:2 4:3 8:2 11:0 12:0"
    assert run(exe, ".3.444..3......") == "0:0 1:2 4:4 9:0 10:0 11:0"  # F4 held: one frame


def test_ctl_step_and_the_lock(exe: Path) -> None:
    out = run(exe, "......", "2")
    assert out.startswith("0:0 1:0 ") and out.endswith("stuck")  # two frames through, then held
    assert run(exe, ".3..L......") == "0:0 1:3 5:0 6:0 7:0 8:0"  # the lock lets it go
