"""The start screen's first decision of runtime/ui/shell/host/shell_launch.cpp (LaunchInit), cut from the real source
with the setup's record scripted:

- the game files are set up again (with the warm step's progress bar) when another version set them up or when the
  warm step's caches are for another GPU driver (e88abb3f, #1051 #1034: after a driver update the next start compiled
  every pipeline before its window opened, 26 s to 133 s with nothing on screen).
- neither right after an update installs itself (that path sets up anyway) nor for a screenshot run.

Usage: uv run pytest tests/runtime/ui/shell/host/test_shell_launch.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/ui/shell/host/shell_launch.cpp"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define PLAT_PATH_MAX 4096
static int other_version, gpu_changed, updated;
static bool SetupFromOtherVersion() { return other_version; }
static bool setup_gpu_changed(const char *dir) { return gpu_changed && dir; }
static int update_just_installed(const char *d, char *o, size_t n) { (void)d, (void)o, (void)n; return updated; }
static const char *cfg_game_dir() { return "/game"; }
static int plat_exe_path(char *o, size_t n) { snprintf(o, n, "/opt/mkw/mkw"); return 1; }
static char *plat_last_sep(char *s) { return strrchr(s, '/'); }

#include "launch.inc"

int main(int argc, char **argv) {
    (void)argc;
    other_version = argv[1][0] == '1', gpu_changed = argv[2][0] == '1', updated = argv[3][0] == '1';
    LaunchInit(argv[4][0] == '1');
    printf("%d %s\n", L.other_version, L.exe_dir);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "struct {\n    char exe_dir[1024];", "void StatePath(")
    cut = state + srccut.function(SOURCE, "void LaunchInit(")
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("launch"), HARNESS, {"launch.inc": cut}, flags=flags)


@pytest.mark.parametrize(
    ("other", "gpu", "updated", "shot", "again"),
    [
        (0, 0, 0, 0, 0),
        (1, 0, 0, 0, 1),
        (0, 1, 0, 0, 1),  # e88abb3f, #1051 #1034: another driver
        (0, 1, 1, 0, 0),
        (1, 1, 0, 1, 0),
    ],
)
def test_set_up_again_for_another_version_or_driver(exe: Path, other, gpu, updated, shot, again) -> None:
    assert srccut.output(exe, *(str(v) for v in (other, gpu, updated, shot))).split() == [str(again), "/opt/mkw"]
