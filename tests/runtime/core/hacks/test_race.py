"""The hacks of a race (runtime/core/hacks/race.c), built whole over a model racer, item manager and settings, and their
sites (set racehacks) in the tables of 1.8.0 and 1.9.0:

- F6 finishes every racer who asks within its second, each through its class's own method, and once each; without the
  key, out of a race, in a time trial, with MKW_LAN or with the hacks locked, none.
- a slot that holds another method than the version's row leaves all four as they are.
- MKW_LAPS changes a course of 3 laps before the race begins, and no other; it goes back to 3 once the hack does not
  apply, and what the game stores over it is the game's.
- MKW_RACERS: the game's own code for who takes part (a model of main+0xcd3110) sets up a race of that many, the players in
  it, in a Grand Prix and in VS; a knockout, a battle, a time trial, MKW_LAN and locked hacks race with 24. A cup's
  standings keep the number, and the title menu is back at 24.
- MKW_ITEMS: every item given is of the chosen set, all of them come out and the roulette shows that set; "none" gives
  nothing, and as in the game the draw and the roulette are the game's own.

Usage: uv run pytest tests/runtime/core/hacks/test_race.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/race.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef void (*GuestFn)(Cpu *);
#define RT_FINISH_SLOTS 4
enum { HACK_KEY_FINISH };
typedef struct {
    const char *display;
    uint64_t finish_vtables[RT_FINISH_SLOTS], finished_fn[RT_FINISH_SLOTS], item_draw_fn, item_give_fn, race_object;
    uint64_t race_totals, racers_fn, cup_kind_fn, players;
} RtVersion;

// main: four vtables of 40 methods; the game's functions are numbers, each class's finish its own
enum { FN_ASK = 5000, FN_FINISH = 5010, FN_DRAW = 5020, FN_GIVE = 5021, FN_RACERS = 5022, FN_KIND = 5023, HOSTS = 6000 };
static uint64_t image[4 * 40 + 4];
static RtVersion version = {"1.9.0", {8, 328, 648, 968}, {FN_ASK, FN_ASK + 1, FN_ASK + 2, FN_ASK + 3}, FN_DRAW, FN_GIVE, 1288,
                             1296, FN_RACERS, FN_KIND, 1304};
typedef struct { uint64_t vtable; int done, finishes, by; } Racer;
static struct { uint8_t pad[0x68]; uint32_t state[4]; } manager;
static GuestFn hosts[8];
static int n_hosts, lan, trial, locked, race = 1, on = 1, held, gave;
static const char *laps = "3", *items = "game", *racers = "24";
static int title;
typedef struct { uint32_t mode, cup, com; } Rule;
static Rule now_rule;
static struct { uint8_t pad[0xe0]; Rule *now; } rules;
static uint32_t totals[3], people, coms;   // the players' mask and what the set-up adds
static void racer_mask(Cpu *c);
static uint64_t ticks = 1000;

static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return !off ? 0 : off >= 5000 ? off : (uint64_t)(uintptr_t)image + off; }
static int cfg_bool(const char *k) { return !strcmp(k, "MKW_LAN") ? lan : on; }
static int cfg_int(const char *k) { return atoi(!strcmp(k, "MKW_RACERS") ? racers : laps); }
static const char *cfg_value(const char *k) { (void)k; return items; }
static int hacks_locked(void) { return locked; }
static int race_scene_time_trial(void) { return trial; }
static int race_scene_on(void) { return race; }
static int race_scene_title(void) { return title; }
static uint64_t frame_step_ticks(void) { return ticks; }
static int input_hack_key(int k) { (void)k; return held; }
static void mem_mark(uint64_t at, uint64_t n) { (void)at, (void)n; }
static void rt_register_host(uint64_t at, GuestFn fn) { (void)at, (void)fn; }
static void rt_log(const char *f, ...) { (void)f; }
static uint64_t hostfn_register(const char *name, GuestFn fn) { (void)name; hosts[n_hosts] = fn; return HOSTS + n_hosts++; }
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list a;
    va_start(a, n);
    uint64_t self = va_arg(a, uint64_t);
    if (fn >= FN_ASK && fn < FN_ASK + 4) c->x[0] = (uint64_t)((Racer *)(uintptr_t)self)->done;
    else if (fn >= FN_FINISH && fn < FN_FINISH + 4) {
        Racer *r = (Racer *)(uintptr_t)self;
        r->done = 1, r->finishes++, r->by = (int)(fn - FN_FINISH), c->x[0] = 0x55;
    } else if (fn == FN_DRAW) {
        uint32_t *s = manager.state, t = s[0] ^ s[0] << 11;   // the game's xorshift
        s[0] = s[1], s[1] = s[2], s[2] = s[3], s[3] = s[3] ^ s[3] >> 19 ^ t ^ t >> 8;
        *(uint64_t *)(uintptr_t)va_arg(a, uint64_t) = 0x77, c->x[0] = 18;
    } else if (fn == FN_GIVE) gave++, c->x[0] = 1;
    else if (fn == FN_KIND) c->x[0] = *(uint32_t *)(uintptr_t)self == 77;   // the knockout's cup
    else if (fn == FN_RACERS) {   // the game's: a cup counts up to the total, VS and battles take its mask; "No COM", none
        coms = 0;
        if (now_rule.mode == 1)
            for (int i = 0, n = (int)totals[2] - __builtin_popcount(people); i < (int)totals[0] && n; i++) {
                if (!(people >> i & 1)) coms |= 1u << i, n--;
            }
        else if (now_rule.com) c->x[8] = 0x5555, racer_mask(c), coms = (uint32_t)c->x[9] & ~people, self = c->x[8] == 0x5555;
        c->x[0] = self;
    }
    va_end(a);
    return c->x[0];
}

#include "race.inc"

static void racer_mask(Cpu *c) { host_racer_mask(c); }

static int set_up(uint32_t mode, uint32_t cup, uint32_t com) {
    now_rule = (Rule){mode, cup, com};
    Cpu c = {{1}};
    host_racers(&c);
    return __builtin_popcount(people | coms);
}

static void ask(Racer *r) {
    Cpu c = {{(uint64_t)(uintptr_t)r}};
    uint64_t fn = ((uint64_t *)(uintptr_t)r->vtable)[25];
    if (fn >= HOSTS) hosts[fn - HOSTS](&c);
    else rt_call(&c, fn, 1, c.x[0]);
    printf("%d", (int)c.x[0]);
}

int main(int argc, char **argv) {
    const char *what = argv[1], *arg = argc > 2 ? argv[2] : "", *how = argc > 3 ? argv[3] : "";
    lan = !strcmp(how, "lan"), trial = !strcmp(how, "trial"), locked = !strcmp(how, "locked");
    race = strcmp(how, "menu") != 0, on = strcmp(how, "off") != 0;
    for (int k = 0; k < 4; k++) image[1 + 40 * k + 25] = FN_ASK + (unsigned)k, image[1 + 40 * k + 31] = FN_FINISH + (unsigned)k;
    if (!strcmp(how, "moved")) image[1 + 40 * 3 + 25] = 4999;
    race_hacks_init();
    if (!strcmp(what, "finish")) {
        Racer r[4];
        for (int k = 0; k < 4; k++) r[k] = (Racer){(uint64_t)(uintptr_t)&image[1 + 40 * k], 0, 0, -1};
        for (int f = 0; f < 4; f++) {   // the key goes down at the second frame and stays; the last one, 5 s later
            held = f > 0, ticks += f == 3 ? 300 : 1;
            race_hacks_poll();
            if (f == 3) r[0].done = 0;
            for (int k = 0; k < 4; k++) ask(&r[k]);
            printf(" ");
        }
        for (int k = 0; k < 4; k++) printf("%d/%d ", r[k].finishes, r[k].by);
        printf("hosts %d\n", n_hosts);
    } else if (!strcmp(what, "laps")) {
        uint32_t object[0x130 / 4] = {0}, *now = &object[0x128 / 4];
        laps = arg, *now = (uint32_t)atoi(argv[4]);
        race_hacks_poll();   // no object yet
        image[161] = (uint64_t)(uintptr_t)object;
        race_hacks_poll();   // driving already
        printf("%u ", *now);
        race = 0, race_hacks_poll(), race_hacks_poll();
        printf("%u ", *now);
        laps = "7", race = 1, race_hacks_poll();   // changed during the race: from the next one on
        printf("%u ", *now);
        race = 0, race_hacks_poll();
        printf("%u ", *now);
        trial = 1, race_hacks_poll();
        printf("%u ", *now);
        trial = 0, *now = 1, race_hacks_poll();   // the game's next course is a route
        printf("%u\n", *now);
    } else if (!strcmp(what, "racers")) {
        racers = arg, people = (1u << atoi(argv[4])) - 1, race = 0;
        race_hacks_poll();   // no totals, no rules yet
        image[162] = (uint64_t)(uintptr_t)totals, image[163] = (uint64_t)(uintptr_t)&rules;
        title = 1, race_hacks_poll(), title = 0;
        printf("%u ", totals[2]);   // the game writes its totals where it finds a 0
        totals[0] = 26, totals[1] = 4, totals[2] = 24;
        rules.now = &now_rule;
        printf("vs %d none %d ", set_up(2, 0, 2), set_up(2, 0, 0));
        printf("cup %d ", set_up(1, 5, 2));
        race_hacks_poll();
        printf("%u ", totals[2]);   // its standings
        printf("knockout %d battle %d ", set_up(1, 77, 2), set_up(5, 0, 2));
        set_up(1, 5, 2), title = 1, race_hacks_poll();
        printf("%u\n", totals[2]);   // the title menu
    } else {
        items = arg;
        for (int i = 0; i < 4; i++) manager.state[i] = 0x12345678u * (unsigned)(i + 1);
        uint32_t got = 0;
        uint64_t shown = 0;
        int count[32] = {0}, least = 1 << 30, most = 0;
        for (int i = 0; i < 28000; i++) {
            Cpu c = {{(uint64_t)(uintptr_t)&manager, (uint64_t)(uintptr_t)&shown}};
            host_item_draw(&c);
            got |= 1u << c.x[0], count[c.x[0]]++;
        }
        for (int i = 0; i < 32; i++)
            if (count[i]) least = count[i] < least ? count[i] : least, most = count[i] > most ? count[i] : most;
        Cpu c = {{1}};
        host_item_give(&c);
        printf("%#x %#llx %d %d %d\n", got, (unsigned long long)shown, most * 10 < least * 13, (int)c.x[0], gave);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "version.h"', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("race"), HARNESS, {"race.inc": body}, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_the_key_finishes_everyone_once(exe: Path) -> None:
    # each by its own class's method; a racer not done yet five seconds later is not touched
    assert out(exe, "finish") == ["0000", "1111", "1111", "0111", "1/0", "1/1", "1/2", "1/3", "hosts", "4"]


@pytest.mark.parametrize("how", ["off", "menu", "trial", "lan", "locked"])
def test_no_finish(exe: Path, how: str) -> None:
    assert out(exe, "finish", "", how) == ["0000"] * 4 + ["0/-1"] * 4 + ["hosts", "4"]


def test_another_game_code_keeps_its_slots(exe: Path) -> None:
    assert out(exe, "finish", "", "moved")[-1] == "0"


@pytest.mark.parametrize(
    ("chosen", "how", "course", "want"),
    [("1", "", "3", "3 1 1 7 3 1"), ("9", "", "3", "3 9 9 7 3 1"), ("3", "", "3", "3 3 3 7 3 1"), ("0", "", "3", "3 3 3 7 3 1"),
     ("5", "", "1", "1 1 1 1 1 1"), ("5", "", "4", "4 4 4 4 4 1"),
     ("5", "lan", "3", "3 3 3 3 3 1"), ("5", "locked", "3", "3 3 3 3 3 1")],
)  # fmt: skip
def test_laps(exe: Path, chosen: str, how: str, course: str, want: str) -> None:
    assert out(exe, "laps", chosen, how, course) == want.split()


SETS = {"mushrooms": 0x1000C10, "shells": 0xA30C, "random": 0x1F7FFFFE}


@pytest.mark.parametrize("people", ["1", "4"])
@pytest.mark.parametrize(("chosen", "how", "n"), [
    ("8", "", 8), ("12", "", 12), ("16", "", 16), ("24", "", 24), ("9", "", 24),
    ("12", "trial", 24), ("12", "lan", 24), ("12", "locked", 24),
])  # fmt: skip
def test_racers(exe: Path, chosen: str, how: str, n: int, people: str) -> None:
    want = f"0 vs {n} none {people} cup {n} {n} knockout 24 battle 24 24"
    assert out(exe, "racers", chosen, how or "-", people) == want.split()


@pytest.mark.parametrize("name", SETS)
def test_the_boxes_give_the_set(exe: Path, name: str) -> None:
    mask = hex(SETS[name])
    assert out(exe, "items", name) == [mask, mask, "1", "1", "1"]


@pytest.mark.parametrize(("name", "how"), [("game", ""), ("shells", "trial"), ("random", "lan"), ("none", "locked")])
def test_the_games_own_items(exe: Path, name: str, how: str) -> None:
    assert out(exe, "items", name, how) == [hex(1 << 18), "0x77", "1", "1", "1"]


def test_no_items(exe: Path) -> None:
    assert out(exe, "items", "none")[3:] == ["0", "0"]


@pytest.mark.parametrize("version", ["180", "190"])
def test_sites(version: str) -> None:
    text = (ROOT / f"recomp/patches-mkw-{version}.txt").read_text(encoding="utf-8")
    row = (ROOT / "runtime/core/boot/version.c").read_text(encoding="utf-8").split(f".number = {version}", 1)[1]
    host = {k: int(v, 16) for k, v in re.findall(r"#define (\w+)_HOST (0x[0-9a-f]+)", SOURCE.read_text(encoding="utf-8"))}
    page = srccut.patch_page(text)
    assert re.search(r"^set racehacks MKW_RACE_HACKS_PATCH 1$", text, re.M)
    calls = {"item_draw_fn": "ITEM_DRAW", "item_give_fn": "ITEM_GIVE", "racers_fn": "RACERS"}
    want = {int(re.search(rf"\.{k} = (0x[0-9a-f]+)", row)[1], 16): host[v] for k, v in calls.items()}
    seen = []
    for at, orig, repl in srccut.patch_sites(text, "racehacks"):
        if orig == 0x12BFE009:  # mov w9, #0xffffff
            assert srccut.bl_target(at, repl) == page + host["RACER_MASK"]
        elif orig == 0x32005D08:  # orr w8, w8, #0xffffff
            assert re.search(rf"^site racehacks main {at:x} 32005d08 b85fc3a9 2a080128\b", text, re.M)
        else:
            seen.append(want[srccut.bl_target(at, orig)])
            assert srccut.bl_target(at, repl) == page + seen[-1]
            continue
        seen.append(orig)
    assert sorted(seen) == sorted([*want.values()] * 2 + [0x12BFE009, 0x32005D08])
