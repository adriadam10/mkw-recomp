"""Add to Steam as both start screens run it (runtime/ui/launcher/launcher_shortcuts.cpp), cut from the source:

- pressed once it runs once, at the next tick, with steam.py's arguments for this program (the AppImage when the
  program runs from one) and the images only when all five were drawn;
- steam.py's last line becomes the row's words: added, some profiles skipped, Steam open, no Steam, or its own reason,
  and another job's result says nothing here.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_shortcuts.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/launcher_shortcuts.cpp"
TOOLS = ROOT / "runtime/ui/launcher/launcher_tools.h"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PLAT_PATH_MAX = 1024 };
typedef enum { UI_TOOLS_STEAM_PARTIAL, UI_TOOLS_STEAM_DONE, UI_TOOLS_STEAM_RUNNING, UI_TOOLS_STEAM_NONE, UI_TOOLS_FAILED } UiTextId;
static const char *menu_text(UiTextId id) {
    static const char *const t[] = {"%d of %d", "added", "steam is open", "no steam", "failed: %s"};
    return t[id];
}
struct SDL_Renderer;
static int drawn;
static const char kTitle[] = "Mario Kart World";
static bool SDL_CreateDirectory(const char *) { return true; }
static const char *cfg_game_dir(void) { return "/game"; }
static void rt_log(const char *, ...) {}
static int plat_exe_path(char *out, size_t cap) { return snprintf(out, cap, "/pkg/mkw"), 1; }
static int art_all(SDL_Renderer *, const char *, const char *) { return drawn; }

#include "tools.inc"
static int tool_start(const char *, int job, const char *script, const char *const *args) {
    printf("start %d %s", job, script);
    for (; *args; args++) printf(" %s", *args);
    return puts(""), 1;
}

#include "cut.inc"

static void note(int job, int phase, const char *line) {
    ToolState s = {phase, job, ""};
    snprintf(s.line, sizeof s.line, "%s", line);
    char out[300];
    bool failed = false;
    steam_add_note(s, out, sizeof out, &failed);
    printf("%d %s\n", failed, out);
}

int main(int argc, char **) {
    if (argc > 1) {
        for (int i = 0; i < 4; i++) steam_add_tick(nullptr, "/pkg");   // the frames before anyone presses it
        drawn = 5, steam_add(), steam_add_tick(nullptr, "/pkg"), steam_add_tick(nullptr, "/pkg");
        drawn = 4, steam_add(), steam_add_tick(nullptr, "/pkg");
        return 0;
    }
    note(TOOL_JOB_STEAM, TOOL_DONE, "1"), note(TOOL_JOB_STEAM, TOOL_DONE, "1 2");
    note(TOOL_JOB_STEAM, TOOL_FAILED, "running"), note(TOOL_JOB_STEAM, TOOL_FAILED, "nosteam");
    note(TOOL_JOB_STEAM, TOOL_FAILED, "io denied"), note(TOOL_JOB_STEAM, TOOL_RUNNING, "");
    note(TOOL_JOB_BACKUP, TOOL_DONE, "3"), note(TOOL_JOB_BACKUP, TOOL_FAILED, "running");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("bool shortcut_target(", "void steam_add_tick(", "void steam_add_note(")
    cuts = {
        "tools.inc": srccut.between(TOOLS, "enum ToolPhase", "// script: under tools/")
        + srccut.between(TOOLS, "enum { TOOL_JOB_BACKUP", "// Import a save"),
        "cut.inc": srccut.between(SOURCE, "static bool g_steam_asked;", "void steam_add_tick(")
        + "\n".join(srccut.function(SOURCE, h) for h in heads),
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Wno-format-security")
    return srccut.build(tmp_path_factory.mktemp("steam"), HARNESS, cuts, flags=flags)


def ticks(exe: Path, monkeypatch: pytest.MonkeyPatch, **env: str) -> list[str]:
    for name in ("APPIMAGE", "MKW_LAUNCHER_STEAM_ART"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    r = srccut.run(exe, "ticks")
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_runs_once_for_each_press(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    start = "start 2 prepare/steam.py add --name Mario Kart World --exe /pkg/mkw --dir /pkg"
    assert ticks(exe, monkeypatch) == [f"{start} --art /game/steam-art", start]


def test_an_appimage_is_what_steam_starts(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines = ticks(exe, monkeypatch, APPIMAGE="/home/p/mkw.AppImage")
    assert all("--exe /home/p/mkw.AppImage --dir" in ln for ln in lines) and len(lines) == 2


def test_the_hook_presses_it_on_the_second_frame(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(ticks(exe, monkeypatch, MKW_LAUNCHER_STEAM_ART="1")) == 3


def test_the_scripts_line_in_words(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    assert r.stdout.replace(os.linesep, "\n").split("\n")[:8] == [
        "0 added",
        "1 1 of 3",
        "1 steam is open",
        "1 failed: no steam",
        "1 failed: io denied",
        "0 ",
        "0 ",
        "0 ",
    ]
