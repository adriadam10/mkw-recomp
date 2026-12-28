"""The start screen opens fullscreen or in a window as the player left it (runtime/ui/launcher/launcher_fullscreen.cpp),
built whole over a scripted mkw.ini (discussion #1403):

- F11 or the button writes MKW_LAUNCHER_FULLSCREEN once per change, and the next start follows it.
- From Steam's Big Picture or Gaming Mode it always opens fullscreen, and leaving it there changes nothing kept.
- A window opened in the background or for a screenshot never opens fullscreen.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_fullscreen.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/launcher_fullscreen.cpp"

HARNESS = r"""
#include <stdio.h>
#include <string.h>

static int steam, kept, saves;
extern "C" {
int cfg_steam_console(void) { return steam; }
int cfg_bool(const char *k) { return !strcmp(k, "MKW_LAUNCHER_FULLSCREEN") && kept; }
void cfg_set(const char *k, const char *v) { if (!strcmp(k, "MKW_LAUNCHER_FULLSCREEN")) kept = *v == '1'; }
int cfg_save(void) { return ++saves; }
}

#include "whole.inc"

static void show(const char *what) {
    printf("%s: opens %d held %d saves %d\n", what, launcher_opens_fullscreen(false), launcher_opens_fullscreen(true), saves);
}

int main(void) {
    show("first");
    launcher_keep_fullscreen(true), show("on");
    launcher_keep_fullscreen(true), show("on again");
    launcher_keep_fullscreen(false), show("off");
    steam = 1, show("steam");
    launcher_keep_fullscreen(true), steam = 0, show("after steam");
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    text = SOURCE.read_text(encoding="utf-8")
    body = text[text.index("bool launcher_opens_fullscreen(") :]  # without its includes: the harness is its cfg.h
    exe = srccut.build(tmp_path_factory.mktemp("full"), HARNESS, {"whole.inc": body}, flags=("-x", "c++", "-std=c++17"))
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_opens_as_the_player_left_it(out: list[str]) -> None:
    assert out[:4] == [
        "first: opens 0 held 0 saves 0",
        "on: opens 1 held 0 saves 1",
        "on again: opens 1 held 0 saves 1",
        "off: opens 0 held 0 saves 2",
    ]


def test_steams_own_fullscreen_is_not_kept(out: list[str]) -> None:
    assert out[4:] == ["steam: opens 1 held 0 saves 2", "after steam: opens 0 held 0 saves 2"]
