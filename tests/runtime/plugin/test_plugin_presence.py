"""The plugins' "presence" extension (runtime/plugin/mkw_presence.h): plugin.c's extension table per plugin slot and
core/presence/presence.c's holds, cut from the real sources and built together with the public header. A plugin
holds the runtime's Discord status off and lets go of its own hold only: holding twice is holding once, a second
plugin's hold keeps it off, each slot gets its own table (step_aside has no context argument), another version or
name gets NULL or the "ui" extension, and the log says each change of the runtime's status once.

Usage: uv run pytest tests/runtime/plugin/test_plugin_presence.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
PLUGIN = ROOT / "runtime/plugin/plugin.c"
PRESENCE = ROOT / "runtime/core/presence/presence.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "mkw_presence.h"

#define MAX_PLUGINS 32
static struct { char mod_name[64], mod_dir[8], file[8]; } plugins[MAX_PLUGINS];
static int discord_setting = 1;
static int cfg_bool(const char *key) { return !strcmp(key, "MKW_DISCORD") && discord_setting; }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("log ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}
static int ui_asked;
static const void *ui_ext_api(const char *mod, const char *dir, const char *file, const char *name, uint32_t v) {
    (void)mod, (void)dir, (void)file, (void)v;
    ui_asked++;
    return name && !strcmp(name, "ui") ? (const void *)&ui_asked : NULL;
}

#include "presence.inc"
#include "plugin.inc"

int main(void) {
    snprintf(plugins[0].mod_name, 64, "online");
    snprintf(plugins[1].mod_name, 64, "other");
    printf("slots %d\n", extension_slot[1](MKW_PRESENCE_EXT_NAME, 1) == (const void *)&presence_slot[1]);
    const MkwPresenceApi *a = extension_of(0, MKW_PRESENCE_EXT_NAME, 1), *b = extension_of(1, "presence", 1);
    printf("tables %d %d size %d same %d\n", a != NULL, b != NULL, a ? (int)a->size : 0, a == b);
    int v2 = extension_of(0, "presence", 2) == NULL, v0 = extension_of(0, "presence", 0) == NULL;
    printf("versions %d %d ui %d\n", v2, v0, extension_of(0, "ui", 1) == (const void *)&ui_asked && ui_asked == 1);
    int h1 = a->step_aside(1);
    int h2 = a->step_aside(1);   // twice is once
    printf("hold %d %d held %d\n", h1, h2, presence_held());
    int h3 = b->step_aside(1);
    int r1 = a->step_aside(0);
    printf("second %d release %d held %d\n", h3, r1, presence_held());
    int r2 = a->step_aside(0);   // another let go: b still holds
    printf("again %d held %d\n", r2, presence_held());
    discord_setting = 0;
    int r3 = b->step_aside(0);
    printf("last %d held %d\n", r3, presence_held());
    int r4 = b->step_aside(0);
    int bad = presence_step_aside(32, 1, "x");   // no such slot: nothing held
    printf("idle %d bad %d held %d\n", r4, bad, presence_held());
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    cuts = {
        "presence.inc": srccut.between(PRESENCE, "static _Atomic uint32_t held_by;", "// SET_ACTIVITY with what"),
        "plugin.inc": srccut.between(PLUGIN, "#define SLOT(i) static int aside##i(", "// gfx/nvn/procs/nvn2.c"),
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", f"-I{ROOT / 'runtime/plugin'}")
    exe = srccut.build(tmp_path_factory.mktemp("plugin_presence"), HARNESS, cuts, flags=flags)
    r = srccut.run(exe)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def lines(out: list[str], head: str) -> list[str]:
    return [line.split(" ", 1)[1] for line in out if line.startswith(head + " ")]


def test_each_slot_has_its_own_table_of_version_1(out: list[str]) -> None:
    assert lines(out, "slots") == ["1"]  # MkwPluginApi.extension of slot 1 reaches slot 1's table
    assert lines(out, "tables") == ["1 1 size 16 same 0"]  # size: a uint32_t and a pointer, on 64-bit
    assert lines(out, "versions") == ["1 1 ui 1"]


def test_a_hold_is_the_plugins_own(out: list[str]) -> None:
    assert lines(out, "hold") == ["1 1 held 1"]
    assert lines(out, "second") == ["2 release 1 held 1"]
    assert lines(out, "again") == ["1 held 1"]
    assert lines(out, "last") == ["0 held 0"]
    assert lines(out, "idle") == ["0 bad 0 held 0"]


def test_the_log_says_each_change_once(out: list[str]) -> None:
    assert lines(out, "log") == [
        "discord: a plugin (online) shows its own Discord status; the runtime's steps aside",
        "discord: a plugin (other) let go of the Discord status; the runtime's is back (MKW_DISCORD off)",
    ]
