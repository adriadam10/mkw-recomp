"""The frame rate and game clock of runtime/core/boot/game.c, cut from the real source and built with stubs for the
game, the settings and the race state:

- host_frame_update: MKW_FPS 60/30/20/15 write the game's fixed interval and this frame's; 20 and 15 only in a race,
  30 at most outside one (ff023bf7); a cup opening goes at 1 and a movie at the game's own choice (b1da7f91); auto
  leaves 1-2 to the game and writes 3-4 in a race (abb6f092), its whole interval with frame generation; back to the
  game's value when nothing is forced; auto while a plugin holds the hacks' lock (#442).
- frame_logic_hz: MKW_LOGIC_HZ only from the environment, a value in mkw.ini ignored (#817), 60 out of 30..480, with
  MKW_LAN, and in time trial unless MKW_LOGIC_HZ_TT.
- MKW_FPS=120: 120 steps a second and a free frame rate from the start, in 1.9.0 alone. In the menus an image takes the
  console's two steps at most, and a movie or a cup's opening the console's interval: with four, and with images of no
  length in a load, most loads of a course ended in a null read (main+0x678280).
- MKW_FPS over 60, "monitor" and "unlimited" (1.9.0): which start a free frame rate, and the most images a second each
  allows, live; 60 while a plugin holds the hacks' lock; nothing asked of a game that is not loaded (start screen).
- frame_step_present: the game clock in 60 Hz ticks whatever the step rate.
- frame_ab_clock_us: without MKW_SEQ_UNTIL the A/B blocks count from the first race frame (#590).

Usage: uv run pytest tests/runtime/core/boot/test_game.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/boot/game.c"

HARNESS = r"""
#include <assert.h>
#include <math.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef struct { uint64_t frame_update; } RtVersion;
static const RtVersion version = {0x1000};
static int game_version = 190;   // 0: no game code loaded yet
static double refresh;
static int rt_game_version_loaded(void) { return game_version; }
static double vk_present_refresh_hz(void) { return refresh; }
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t a) { return a; }
static int calls;
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, uint64_t a) { (void)c, (void)fn, (void)n, (void)a; return ++calls; }
static void lat_mark(const char *s) { (void)s; }
static void vk_rfx_frame_start(uint64_t id) { (void)id; }
static void vk_rfx_frame_end(void) {}
static void vk_al_frame_start(uint64_t id) { (void)id; }
static uint64_t vk_be_next_frame_id(void) { return 0; }
static void frame_trace(uint64_t obj, uint64_t t0) { (void)obj, (void)t0; }
enum { FREE_STEPS_MAX = 4 };   // host.h
static _Atomic uint64_t free_total_ns;
static void speed_note(int interval) { (void)interval; }
static int lan_said;
static void rt_log(const char *fmt, ...) { lan_said += strstr(fmt, "with MKW_LAN on: no more than 60") != NULL; }

// settings: from the environment ("env") or mkw.ini ("ini")
static const char *ini_fps = "auto", *ini_framegen = "off", *logic = NULL, *seq = NULL;
static int logic_from_env, lan, logic_tt, locked, in_race, time_trial, movie, opening, auto_iv = 1;
static uint64_t now_ns, seq_us;
static const char *slow;
static const char *cfg_get(const char *k) {
    return !strcmp(k, "MKW_LOGIC_HZ") ? logic : !strcmp(k, "MKW_SEQ_UNTIL") ? seq : !strcmp(k, "MKW_FREE_SLOW") ? slow : NULL;
}
static const char *cfg_value(const char *k) { return !strcmp(k, "MKW_FPS") ? ini_fps : ini_framegen; }
static int cfg_from_env(const char *k) { (void)k; return logic_from_env; }
static int cfg_bool(const char *k) { (void)k; return lan; }
static int rt_knob(const char *k, const char *d) { return strcmp(k, "LOGIC_HZ_TT") ? atoi(d) : logic_tt; }
static int hacks_locked(void) { return locked; }
static int race_scene_on(void) { return in_race; }
static int countdown;
static int race_countdown(void) { return countdown; }
static double turbo_speed(void) { return 1; }
// patches.c: the image's game time and the steps it takes
static double frame_free_image(int *console);
static double game_s;
static int frame_free_begin(void) {
    int k;
    game_s += frame_free_image(&k);
    return k ? k : 1;
}
static int race_scene_time_trial(void) { return time_trial; }
static int ov_movie_playing(void) { return movie; }
static int skip_opening_playing(void) { return opening; }
static uint64_t kern_now_ns(void) { return now_ns; }
static int64_t seqwatch_since_us(void) { return (int64_t)seq_us; }
static int screen_fits = 1;   // the screen splits 60 or 30 fps evenly
static int vk_fg_can_show(void) { return strcmp(ini_framegen, "off") != 0 && screen_fits; }   // vk_framegen.c's, for auto
static int auto_interval(uint64_t obj) { (void)obj; return auto_iv; }   // fps_auto.c's controller, tested on its own

#include "defines.inc"
#include "clock.inc"
#include "logic.inc"
#include "fps_setting.inc"
#include "present.inc"
#include "fixed.inc"
#include "auto_want.inc"
#include "menu_want.inc"
#include "update.inc"
#include "ab.inc"

static uint32_t obj[0x400];   // the game's frame object: [+0x210] fixed interval, [+0x214] this frame's

static void frame(const char *fps, uint32_t game_fixed, uint32_t want_fixed, uint32_t want_iv) {
    Cpu c = {{(uint64_t)(uintptr_t)obj}};
    ini_fps = fps;
    obj[FRAME_FIXED / 4] = game_fixed, obj[FRAME_INTERVAL / 4] = 7;
    host_frame_update(&c);
    if (obj[FRAME_FIXED / 4] != want_fixed || obj[FRAME_INTERVAL / 4] != want_iv) {
        printf("MKW_FPS %s race %d movie %d opening %d auto %d: fixed %u interval %u, want %u %u\n", fps, in_race,
               movie, opening, auto_iv, obj[FRAME_FIXED / 4], obj[FRAME_INTERVAL / 4], want_fixed, want_iv);
        exit(1);
    }
}

static void update(void) {
    frame("auto", 0, 0, 7);              // auto at 1: the game picks, nothing written
    frame("60", 0, 1, 1);
    frame("30", 0, 2, 2);
    frame("15", 0, 2, 2);                // out of a race: 30 at most
    in_race = 1;
    frame("15", 0, 4, 4);
    frame("20", 0, 3, 3);
    movie = 1;
    frame("15", 0, 0, 7);                // a movie: the game's own choice, its value (0) back
    movie = 0, opening = 1;
    frame("15", 0, 1, 1);                // a cup opening at 1
    opening = 0, auto_iv = 2;
    frame("auto", 0, 0, 7);              // 30 fps: still the game's choice
    auto_iv = 3;
    frame("auto", 0, 3, 3);              // below 30 in a race: the controller's
    in_race = 0;
    frame("auto", 0, 0, 7);
    ini_framegen = "auto", auto_iv = 2;
    frame("auto", 0, 2, 2);              // frame generation keeps the controller's whole interval
    screen_fits = 0;
    frame("auto", 0, 0, 7);              // no made frame can be shown (144 Hz): the game's choice, as without it
    screen_fits = 1;
    ini_framegen = "off", in_race = 1, locked = 1, auto_iv = 1;
    frame("15", 0, 0, 7);                // a plugin's lock: auto whatever MKW_FPS says
    locked = 0;
    frame("game", 1, 1, 7);              // the game's own fixed value untouched
    puts("ok");
}

static int hz_with(const char *v, int env) {
    logic = v, logic_from_env = env;
    frame_logic_hz_reread();
    return frame_logic_hz();
}

static void logic_rate(void) {
    assert(hz_with(NULL, 0) == 60);
    assert(hz_with("120", 1) == 120);
    assert(hz_with("120", 0) == 60);     // mkw.ini: ignored (#817)
    assert(hz_with("1000", 1) == 60 && hz_with("20", 1) == 60);
    lan = 1;
    assert(hz_with("120", 1) == 60);
    lan = 0, time_trial = 1;
    assert(hz_with("120", 1) == 60 && frame_logic_hz_set() == 120);
    logic_tt = 1;
    assert(hz_with("120", 1) == 120);
    logic_tt = time_trial = 0;
    puts("ok");
}

static void rates(void) {   // MKW_FPS's interval at n Hz, 0 for a rate it does not know
    assert(fixed_interval("60", 120) == 2 && fixed_interval("30", 144) == 5);
    assert(fixed_interval("120", 120) == 1 && fixed_interval("120", 240) == 2);   // it was 0: the game's own choice
    assert(!fixed_interval("120", 60) && !fixed_interval("100", 120) && !fixed_interval("auto", 120));
    puts("ok");
}

static double free_at(const char *fps) { return ini_fps = fps, frame_free_max(); }

// What each MKW_FPS over 60 gives as the most images a second of a race, live
static void free_rates(void) {
    logic = NULL, in_race = 1;
    for (const char **v = (const char *[]){"auto", "game", "60", "30", "15", "", NULL}; *v; v++) {
        ini_fps = *v, frame_logic_hz_reread();
        assert(!frame_fps_free() && !frame_fps_free_chosen() && frame_logic_hz() == 60 && !frame_free());
    }
    for (const char **v = (const char *[]){"90", "144", "monitor", "unlimited", "75", "45", NULL}; *v; v++) {
        ini_fps = *v, frame_logic_hz_reread();
        assert(frame_fps_free() && frame_fps_free_chosen() && frame_free() && !strcmp(fps_setting(), "auto"));
    }
    assert(free_at("90") == 90 && free_at("165") == 165 && free_at("75") == 75);
    assert(free_at("unlimited") == 480 && free_at("2000") == 480);   // the shortest step there is
    refresh = 143.98;
    assert(free_at("monitor") == 143.98);
    refresh = 0;
    assert(free_at("monitor") == 60);        // not told by the system
    assert(free_at("60") == 60 && free_at("30") == 30 && free_at("auto") == 60);   // a console's rate chosen meanwhile
    locked = 1;
    assert(free_at("240") == 60);            // the same race on every PC
    int console;
    now_ns = 1000000000, frame_free_image(&console);
    for (int i = 0; i < 20; i++) now_ns += 16666667, frame_free_image(&console), assert(console == 1);
    locked = 0;
    // 1/480 s is the shortest: a faster image would not make the game run faster than the clock
    ini_fps = "unlimited", game_s = 0;
    double sum = 0;
    for (int i = 0; i < 4800; i++) now_ns += 2083334, sum += frame_free_image(&console);
    assert(sum > 9.9 && sum < 10.1 && !console);
    game_version = 0;                        // the start screen, before the game code is loaded: unknown, and not loaded
    frame_logic_hz_reread();
    assert(frame_fps_free_here() == -1 && !frame_fps_free() && !frame_fps_after_restart());
    game_version = 180;
    frame_logic_hz_reread();
    assert(frame_fps_free_here() == 0 && !frame_fps_free() && !frame_fps_after_restart());
    puts("ok");
}

// MKW_FPS=120 from the menu: 120 Hz steps and a free frame rate, in 1.9.0 alone, from the next start
static void fps120_menu(void) {
    logic = NULL, ini_fps = "120", lan = 1, lan_said = 0;
    frame_logic_hz_reread();
    assert(frame_logic_hz() == 60 && !frame_fps_free() && lan_said == 1);   // and the log says why (#1543)
    lan = 0;
    frame_logic_hz_reread();
    assert(frame_logic_hz() == 120 && frame_fps_free() && !frame_fps_after_restart());
    assert(frame_free() && frame_free_max() == 120);   // the menus too
    now_ns = 1000000000;
    for (int i = 0; i < 200; i++) now_ns += 8333333, frame("120", 0, 1, 1);
    assert(game_s > 1.6 && game_s < 1.7);
    game_s = 0;
    for (int i = 0; i < 100; i++) now_ns += 66666667, frame("120", 0, 2, 2);   // a slow load: two steps, not four
    assert(game_s > 3.2 && game_s < 3.4);
    auto_iv = 2, movie = 1;
    assert(!frame_free());
    frame("120", 0, 2, 2);               // a movie: 60 images a second, two steps each
    movie = 0, opening = 1;
    assert(!frame_free());
    frame("120", 0, 2, 2);
    opening = 0, movie = 1;
    for (int i = 0; i < 80; i++) now_ns += 30000000, host_frame_update(&(Cpu){{(uint64_t)(uintptr_t)obj}});
    assert(obj[FRAME_INTERVAL / 4] == 4);   // a PC that takes 30 ms an image: 30 a second, as on the console
    for (int i = 0; i < 30; i++) now_ns += 33333333, host_frame_update(&(Cpu){{(uint64_t)(uintptr_t)obj}});
    now_ns += 500000000;                    // a load's stall alone
    for (int i = 0; i < 80; i++) now_ns += 16666667, host_frame_update(&(Cpu){{(uint64_t)(uintptr_t)obj}});
    frame("120", 0, 2, 2);               // tried again after two seconds, and it holds
    movie = 0, in_race = countdown = 1;
    assert(frame_free() && frame_free_max() == 60);
    countdown = 0;
    assert(frame_free_max() == 120);
    now_ns += 2000000000, game_s = 0;
    for (int i = 0; i < 200; i++) now_ns += 8333333, frame("120", 0, 1, 1);
    assert(game_s > 1.6 && game_s < 1.7);   // the clock's 200 * 8.33 ms
    game_s = 0;
    int took = 0;
    for (int i = 0; i < 200; i++) {
        now_ns += 25000000, host_frame_update(&(Cpu){{(uint64_t)(uintptr_t)obj}});
        assert(obj[FRAME_INTERVAL / 4] == 1 || obj[FRAME_INTERVAL / 4] == 2);
        took += (int)obj[FRAME_INTERVAL / 4];
    }
    assert(took >= 298 && took <= 302);     // 40 images a second: the console's steps, 60 a second
    assert(game_s > 4.97 && game_s < 5.03);
    ini_fps = "60";
    assert(frame_fps_after_restart() && frame_free());   // chosen now, in effect after a restart
    time_trial = 1;
    assert(frame_logic_hz() == 60 && !frame_free());
    time_trial = 0, ini_fps = "120", lan = 1;
    frame_logic_hz_reread();
    assert(frame_logic_hz() == 60 && !frame_free() && !strcmp(fps_setting(), "auto"));
    lan = 0, game_version = 180;
    frame_logic_hz_reread();
    assert(frame_logic_hz() == 60 && !strcmp(fps_setting(), "auto"));
    game_version = 190;
    frame_logic_hz_reread();
    frame_logic_hz();
    frame_logic_hz_60();                 // game code without the set
    assert(frame_logic_hz() == 60 && !frame_fps_free() && !frame_free());
    puts("ok");
}

// MKW_FREE_SLOW=3: 50 images a second, which alone take the console's steps, give the steps of 150
static void slow_clock(void) {
    slow = "3", logic = NULL, ini_fps = "unlimited", in_race = 1;
    frame_logic_hz_reread();
    int console;
    double sum = 0;
    now_ns = 1000000000, frame_free_image(&console);
    for (int i = 0; i < 50; i++) now_ns += 20000000, frame_free_image(&console);
    for (int i = 0; i < 300; i++) now_ns += 20000000, sum += frame_free_image(&console), assert(!console);
    assert(sum > 1.98 && sum < 2.02);
    puts("ok");
}

static void ticks_at(const char *v, int interval, int frames) {
    logic = v, logic_from_env = 1;
    frame_logic_hz_reread();
    uint64_t t0 = frame_step_ticks();
    for (int i = 0; i < frames; i++) frame_step_present(0, interval);
    printf("%llu %d\n", (unsigned long long)(frame_step_ticks() - t0), frame_present_interval());
}

static void ab_clock(void) {
    seq_us = 123;
    now_ns = 5000000;
    printf("%lld", (long long)frame_ab_clock_us());
    in_race = 1;
    printf(" %lld", (long long)frame_ab_clock_us());
    now_ns += 2000000;
    in_race = 0;
    printf(" %lld\n", (long long)frame_ab_clock_us());   // from the first race frame on, in a race or not
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "update")) update();
    if (!strcmp(argv[1], "logic")) logic_rate();
    if (!strcmp(argv[1], "rates")) rates();
    if (!strcmp(argv[1], "fps120")) fps120_menu();
    if (!strcmp(argv[1], "free")) free_rates();
    if (!strcmp(argv[1], "slow")) slow_clock();
    if (!strcmp(argv[1], "ticks")) ticks_at(argv[2], atoi(argv[3]), atoi(argv[4]));
    if (!strcmp(argv[1], "ab")) seq = argc > 2 ? argv[2] : NULL, ab_clock();
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "defines.inc": srccut.between(SOURCE, "#define FRAME_FIXED", "#define SPEED_WINDOW_NS"),
        "clock.inc": srccut.between(SOURCE, "static _Atomic uint64_t ticks;", "// MKW has no save-load point"),
        "logic.inc": srccut.between(SOURCE, "static int hz, hz_tt, fps_free", "// MKW_FPS in effect"),
        "fps_setting.inc": srccut.function(SOURCE, "static const char *fps_setting("),
        "present.inc": srccut.between(SOURCE, "static _Atomic int last_interval", "// MKW_FRAME_TRACE"),
        "fixed.inc": srccut.function(SOURCE, "static int fixed_interval("),
        "auto_want.inc": srccut.function(SOURCE, "static int auto_want("),
        "menu_want.inc": srccut.between(SOURCE, "#define MENU_LATE_S", "// The game thread, once per frame"),
        "update.inc": srccut.function(SOURCE, "static void host_frame_update("),
        "ab.inc": srccut.function(SOURCE, "int64_t frame_ab_clock_us("),
    }
    cuts["clock.inc"] += srccut.function(SOURCE, "uint64_t frame_step_ticks(")
    return srccut.build(tmp_path_factory.mktemp("game"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror",
                        "-Wno-unused-function", "-Wno-unused-variable"))  # fmt: skip


def test_frame_update_intervals(exe: Path) -> None:
    r = srccut.run(exe, "update")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_fps_rates_above_60(exe: Path) -> None:
    r = srccut.run(exe, "rates")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_logic_rate(exe: Path) -> None:
    r = srccut.run(exe, "logic")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_fps_120(exe: Path) -> None:
    r = srccut.run(exe, "fps120")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_free_rates(exe: Path) -> None:
    r = srccut.run(exe, "free")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


def test_free_slow_clock(exe: Path) -> None:
    r = srccut.run(exe, "slow")
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


@pytest.mark.parametrize(("hz", "interval", "frames", "ticks"), [
    ("60", 1, 10, 10), ("60", 2, 10, 20), ("120", 1, 10, 5), ("120", 3, 4, 6), ("90", 1, 3, 2),
])  # fmt: skip
def test_game_clock_in_60_hz_ticks(exe: Path, hz: str, interval: int, frames: int, ticks: int) -> None:
    assert srccut.run(exe, "ticks", hz, str(interval), str(frames)).stdout == f"{ticks} {interval}\n"


def test_ab_clock(exe: Path) -> None:
    assert srccut.run(exe, "ab").stdout == "-1 0 2000\n"  # from the first race frame (#590)
    assert srccut.run(exe, "ab", "race").stdout == "123 123 123\n"  # MKW_SEQ_UNTIL: the world clock
