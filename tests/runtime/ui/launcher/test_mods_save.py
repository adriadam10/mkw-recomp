"""A saved game picked on the Mods page is asked about, then imported into the player's save
(runtime/ui/launcher/mods_save.cpp), built whole over a scripted import and job: the question comes first even when the
Tools page has just imported another save, and nothing of it is left for the next pick.

Usage: uv run pytest tests/runtime/ui/launcher/test_mods_save.py
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/launcher/mods_save.cpp"

PROBE = r"""
#include <stdio.h>
#include <string.h>
#define PLAT_PATH_MAX 260
enum { UI_MOD_SAVE };
enum { TOOL_IDLE, TOOL_RUNNING, TOOL_DONE, TOOL_FAILED };
enum { MODS_SAVE_NONE, MODS_SAVE_ASK, MODS_SAVE_RUNNING, MODS_SAVE_DONE, MODS_SAVE_FAILED };
struct ModsState { int running, finished; char code[32]; };
struct ToolState { int phase; };
static ModsState ms;
static ToolState job;
static int can_start = 1;
static char started[600];
static ModsState mods_state() { return ms; }
static ToolState tool_state() { return job; }
static const char *mods_pick_path() { return "dl/save.zip"; }
static const char *menu_text(int) { return "replace %s?"; }
static const char *launcher_player_name() { return "Ana"; }
static void launcher_player_dir(char *out, size_t cap) { snprintf(out, cap, "profile/2"); }
static const char *cfg_game_dir() { return "game"; }
static void rt_log(const char *, ...) {}
static void save_import_note(const ToolState &j, const char *, char *out, size_t cap, bool *bad) {
    *bad = j.phase == TOOL_FAILED;
    snprintf(out, cap, "%s", *bad ? "failed" : "imported");
}
static int save_import_from(const char *source, const char *, const char *dir, const char *backups, const char *name) {
    snprintf(started, sizeof started, "%s>%s>%s>%s", source, dir, backups, name);
    return can_start;
}
#include "cut.inc"
static void step(const char *what) {
    char note[200];
    int s = mods_save_step(note, sizeof note);
    printf("%s=%d:%s\n", what, s, note);
}
int main() {
    job.phase = TOOL_DONE;   // the Tools page imported another save before
    step("idle");
    ms.finished = -1, strcpy(ms.code, "layout");
    step("other");
    strcpy(ms.code, "save");
    step("ask");
    can_start = 0, mods_save_import("exe");
    step("refused");
    can_start = 1, mods_save_import("exe");
    job.phase = TOOL_RUNNING;
    step("running");
    job.phase = TOOL_FAILED;
    step("failed");
    job.phase = TOOL_DONE;
    step("done");
    ms.finished = 0;   // Back
    step("back");
    ms.finished = -1;
    step("again");
    printf("%s\n", started);
}
"""


def test_the_question_the_import_and_the_next_pick(tmp_path: Path) -> None:
    cxx = shutil.which("g++") or shutil.which("clang++") or shutil.which("c++")
    if not cxx:
        pytest.skip("no C++ compiler")
    source = SOURCE.read_text(encoding="utf-8")
    (tmp_path / "cut.inc").write_text(source[source.index("static bool g_started;") :], encoding="utf-8")
    (tmp_path / "probe.cpp").write_text(PROBE, encoding="utf-8")
    exe = tmp_path / "probe.exe"
    subprocess.run([cxx, "-std=c++17", str(tmp_path / "probe.cpp"), "-o", str(exe)], check=True, timeout=60)
    out = subprocess.run([str(exe)], capture_output=True, text=True, check=True, timeout=10).stdout.split("\n")
    assert out[:9] == [
        "idle=0:",
        "other=0:",
        "ask=1:replace Ana?",
        "refused=1:replace Ana?",
        "running=2:",
        "failed=4:failed",
        "done=3:imported",
        "back=0:",
        "again=1:replace Ana?",
    ]
    assert out[9] == "dl/save.zip>profile/2>game/backups>Ana"
