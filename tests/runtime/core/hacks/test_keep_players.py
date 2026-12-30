"""MKW_KEEP_PLAYERS (runtime/core/hacks/keep_players.c), built whole over a model of the game's settings object, its three
setters and the vtable slots it takes (#1075: players 2 to 4 lost their Smart Steering choice at each start):

- a choice player 2 makes in the settings page is written to the profile's file and given back at the next start's
  title menu; player 1's bytes and the others' other rows are never touched.
- what the game sets by itself outside the page is not kept, and a page closed without a change writes nothing.
- a line of the file that is not valid is told and ignored, and the valid ones still count.
- a benchmark's kart drives itself: player 1 gets both at the title menu, with the option off too, and no page is taken;
  MKW_SELF_DRIVE does the same for a measured race only on an explicit yes.
- off, on a version without the addresses or with another method in either page slot, no slot changes: all or none.

Usage: uv run pytest tests/runtime/core/hacks/test_keep_players.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/keep_players.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef void (*GuestFn)(Cpu *);
typedef struct { const char *name; uint64_t name_slot; int role; } RtRaceEvent;
#define RT_RACE_EVENTS 2
typedef struct {
    const char *display;
    uint64_t players;
    uint16_t players_at;
    uint64_t players_set[3];
    uint64_t setting_view_slot, setting_view_fn, parts_select_slot, parts_select_fn;
    RtRaceEvent race_events[RT_RACE_EVENTS];
} RtVersion;
typedef struct { const char *profile; } RtConfig;

// main: the global at 8, the two message slots at 16 and 24, the title's name getter slot at 32 (its start 10 after)
static uint64_t image[32];
static uint8_t object[64];   // the players' 8 bytes each from offset 4
enum { FN_SMART = 1000, FN_ACCEL, FN_TILT, FN_VIEW, FN_PARTS, FN_TITLE };
static RtVersion version = {"1.8.0", 8, 4, {FN_SMART, FN_ACCEL, FN_TILT}, 16, FN_VIEW, 24, FN_PARTS,
                            {{"TitleMenuMain", 32, 0}, {0, 0, 0}}};
static RtConfig config;
static int on = 1, titles;
static GuestFn hosts[8];
static int n_hosts;
static uint8_t page[32];   // what the page's handler leaves in the object

static const RtVersion *rt_version(void) { return &version; }
static const RtConfig *rt_config(void) { return &config; }
static uint64_t rt_main_addr(uint64_t off) {
    return !off ? 0 : off >= FN_SMART ? off : (uint64_t)(uintptr_t)((uint8_t *)image + off);
}
static int bench;
static const char *drive;
// the real one ends the game for a name whose row has no default (cfg.c cfg_value): MKW_SELF_DRIVE's has none
static int cfg_bool(const char *k) {
    if (!strcmp(k, "MKW_KEEP_PLAYERS")) return on;
    printf("no default: %s\n", k);
    exit(4);
}
static const char *cfg_get(const char *k) { return !strcmp(k, "MKW_SELF_DRIVE") ? drive : NULL; }
static int bench_on(void) { return bench; }   // benchmark.c
static void rt_log(const char *fmt, ...) {
    va_list a;
    va_start(a, fmt);
    vprintf(fmt, a);
    va_end(a);
    printf("\n");
}
static uint64_t hostfn_register(const char *name, GuestFn fn) { (void)name; hosts[n_hosts] = fn; return 2000 + n_hosts++; }
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list a;
    va_start(a, n);
    uint64_t v = va_arg(a, uint64_t), p = va_arg(a, uint64_t);
    va_end(a);
    if (fn >= FN_SMART && fn <= FN_TILT) {
        static const int at[3] = {0, 2, 1};
        object[4 + 8 * *(int32_t *)(uintptr_t)p + at[fn - FN_SMART]] = (uint8_t)v;
    } else if (fn == FN_VIEW || fn == FN_PARTS) memcpy(object + 4, page, 32);
    else if (fn == FN_TITLE) titles++;
    c->x[0] = 77;
    return 77;
}
static uint8_t *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    uint8_t *b = calloc(1, 4096);
    *size = fread(b, 1, 4095, f);
    fclose(f);
    return b;
}
static int plat_file_write_atomic(const char *path, const void *data, size_t n) {
    FILE *f = fopen(path, "wb");
    int ok = f && fwrite(data, 1, n, f) == n;
    if (f) fclose(f);
    printf("wrote\n");
    return ok;
}

#include "keep_players.inc"

static void run_slot(int byte_off) {
    Cpu c = {{0}};
    uint64_t at = image[byte_off / 8];
    if (at >= 2000) hosts[at - 2000](&c);
    else rt_call(&c, at, 8, (uint64_t)0, (uint64_t)0);
}
static void show(const char *what) {
    printf("%s", what);
    for (int p = 0; p < 4; p++) {
        printf(" ");
        for (int k = 0; k < 8; k++) printf("%d", object[4 + 8 * p + k]);
    }
    printf("\n");
}

int main(int argc, char **argv) {
    static const uint8_t defaults[32] = {1, 0, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 1, 0,
                                         1, 0, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 1, 0};
    const char *s = argv[2];
    config.profile = argv[1];
    image[1] = (uint64_t)(uintptr_t)object;
    image[2] = FN_VIEW, image[3] = FN_PARTS, image[4 + 10] = FN_TITLE;
    if (!strcmp(s, "off") || !strcmp(s, "benchmark") || !strcmp(s, "self drive")) on = 0;
    bench = !strcmp(s, "benchmark");
    if (!strcmp(s, "self drive")) drive = "1";
    if (argc > 4) drive = argv[4];
    if (!strcmp(s, "unknown")) version.players = 0;
    if (!strcmp(s, "view moved")) image[2] = 999;
    if (!strcmp(s, "parts moved")) image[3] = 999;
    memcpy(object + 4, defaults, 32);   // the game's start
    keep_players_init();
    printf("slots %d %d %d\n", image[2] >= 2000, image[3] >= 2000, image[4 + 10] >= 2000);
    if (argc < 4 && strcmp(s, "start") && !bench && !drive) return 0;
    run_slot((4 + 10) * 8);
    show("title");
    memcpy(page, object + 4, 32);
    if (argc > 3 && !strcmp(argv[3], "auto")) object[4 + 8 + 2] = page[8 + 2] = 1;   // outside the page
    if (argc > 3 && !strcmp(argv[3], "p1")) page[0] = 0;
    if (argc > 3 && !strcmp(argv[3], "p2")) page[8] = 0, page[8 + 6] = 0;
    if (argc > 3 && !strcmp(argv[3], "p4")) page[24 + 2] = 1;
    run_slot(argc > 3 && !strcmp(argv[3], "p4") ? 24 : 16);
    show("page");
    printf("titles %d\n", titles);
    return 0;
}
"""

DEFAULTS = "10000010"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "version.h"', 1)[1]
    cuts = {"keep_players.inc": body}
    return srccut.build(tmp_path_factory.mktemp("keep"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_a_choice_comes_back_at_the_next_start(exe: Path, tmp_path: Path) -> None:
    first = out(exe, str(tmp_path), "start", "p2")
    assert f"title {DEFAULTS} {DEFAULTS} {DEFAULTS} {DEFAULTS}" in first and "wrote" in first
    again = out(exe, str(tmp_path), "start")
    # Smart Steering off again; the minimap row (byte 6), not kept, is back at its default
    assert f"title {DEFAULTS} 00000010 {DEFAULTS} {DEFAULTS}" in again
    assert "wrote" not in again and "titles 1" in again


def test_the_character_select_keeps_too_and_players_add_up(exe: Path, tmp_path: Path) -> None:
    out(exe, str(tmp_path), "start", "p2")
    out(exe, str(tmp_path), "start", "p4")
    assert f"title {DEFAULTS} 00000010 {DEFAULTS} 10100010" in out(exe, str(tmp_path), "start")


def test_a_benchmark_drives_itself(exe: Path, tmp_path: Path) -> None:
    for case in ("benchmark", "self drive"):  # MKW_SELF_DRIVE: the same for a measured race
        got = out(exe, str(tmp_path), case)
        assert "slots 0 0 1" in got and f"title 10100010 {DEFAULTS} {DEFAULTS} {DEFAULTS}" in got
        assert f"{case}: smart steering on, auto-accelerate on (the save: on, off)" in got and "wrote" not in got


@pytest.mark.parametrize("value", ["", "0", "Off", "FALSE", "no", "ab", "2", "oops", "1", "On", "TRUE", "yes"])
def test_only_an_explicit_yes_changes_player_one(exe: Path, tmp_path: Path, value: str) -> None:
    drive = value in ("1", "On", "TRUE", "yes")
    for keep in ("start", "off"):
        got = out(exe, str(tmp_path), keep, "", value)
        slots = "1 1 1" if keep == "start" else f"0 0 {int(drive)}"
        assert f"slots {slots}" in got
        assert f"title {'10100010' if drive else DEFAULTS} {DEFAULTS} {DEFAULTS} {DEFAULTS}" in got
        assert any("MKW_SELF_DRIVE=" in line for line in got) == (value in ("ab", "2", "oops"))


@pytest.mark.parametrize("change", ["p1", "auto"])
def test_player_1_and_the_games_own_changes_are_not_kept(exe: Path, tmp_path: Path, change: str) -> None:
    assert "wrote" not in out(exe, str(tmp_path), "start", change)
    assert not (tmp_path / "local-players.txt").exists()


@pytest.mark.parametrize(
    "line",
    [
        "p2 smart=2 accel=0 tilt=0 given=0",
        "p2 smart=0 accel=0 tilt=0",
        "p2 smart=0 accel=0 tilt=0 given=0 more",
        "p1 smart=0 accel=0 tilt=0 given=0",
        "p5 smart=0 accel=0 tilt=0 given=0",
        "p2 smart=-1 accel=0 tilt=0 given=0",
        "rubbish",
    ],
)
def test_a_bad_line_is_told_and_ignored(exe: Path, tmp_path: Path, line: str) -> None:
    good = "p3 smart=0 accel=1 tilt=0 given=1"
    (tmp_path / "local-players.txt").write_bytes(f"# a comment\r\n\r\n{line}\r\n{good}".encode())
    got = out(exe, str(tmp_path), "start")
    assert any("line 3 is not valid" in x for x in got)
    assert f"title {DEFAULTS} {DEFAULTS} 00100011 {DEFAULTS}" in got


@pytest.mark.parametrize(
    ("case", "told"),
    [("off", ""), ("unknown", "1.8.0"), ("view moved", "not where"), ("parts moved", "not where")],
)
def test_no_slot_changes_when_it_cannot_run(exe: Path, tmp_path: Path, case: str, told: str) -> None:
    got = out(exe, str(tmp_path), case)
    assert got[-1] == "slots 0 0 0"
    assert (len(got) == 1) if not told else told in got[0]
