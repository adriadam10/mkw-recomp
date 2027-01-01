"""An imported mod with a merge/merge.py hook stays off until the player turns it on (runtime/ui/launcher/mods.cpp,
auto_enable_after_import), so its code never runs before the Mods page has warned about it; other imported mods still
come on.

Usage: uv run pytest tests/runtime/ui/launcher/test_mods_import.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/mods.cpp"

HARNESS = r"""
#include <stdio.h>
#include <string.h>

struct Mod { char name[64]; int has_merge; };

static struct { struct Mod mods[4]; int n; } G = {};

#include "cut.inc"

int main(int argc, char **argv) {   // NAME[:merge]...
    for (int i = 1; i < argc; i++) {
        snprintf(G.mods[G.n].name, sizeof G.mods[G.n].name, "%s", argv[i]);
        char *colon = strstr(G.mods[G.n].name, ":merge");
        if (colon) *colon = 0, G.mods[G.n].has_merge = 1;
        G.n++;
    }
    char *colon = strstr(argv[1], ":merge");
    if (colon) *colon = 0;
    printf("%d\n", auto_enable_after_import(argv[1]));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if os.name == "nt":
        pytest.skip("the harness is POSIX C")
    cut = srccut.function(SOURCE, "static int auto_enable_after_import(const char *name)")
    return srccut.build(tmp_path_factory.mktemp("mods_import"), HARNESS, {"cut.inc": cut},
                        flags=("-x", "c++", "-std=c++17"))


def enabled(exe: Path, *mods: str) -> str:
    r = srccut.run(exe, *mods)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_plain_mod_is_enabled(exe: Path) -> None:
    assert enabled(exe, "Plain") == "1"


def test_a_mod_with_a_merge_hook_stays_off(exe: Path) -> None:
    assert enabled(exe, "Hooked:merge") == "0"


def test_a_mod_the_list_lacks_is_enabled(exe: Path) -> None:
    assert enabled(exe, "Other") == "1"
