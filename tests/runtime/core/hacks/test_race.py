"""The hacks of a race (runtime/core/hacks/race.c), built whole over a model racer, item manager and settings, and their
sites (set racehacks) in the tables of 1.8.0 and 1.9.0:

- F6 finishes every racer who asks within its second, each through its class's own method, and once each; without the
  key, out of a race, in a time trial, with MKW_LAN or with the hacks locked, none.
- a slot that holds another method than the version's row leaves all four as they are.
- MKW_LAPS changes a course of 3 laps before the race begins, and no other; it goes back to 3 once the hack does not
  apply, and what the game stores over it is the game's.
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
} RtVersion;

// main: four vtables of 40 methods; the game's functions are numbers, each class's finish its own
enum { FN_ASK = 5000, FN_FINISH = 5010, FN_DRAW = 5020, FN_GIVE = 5021, HOSTS = 6000 };
static uint64_t image[4 * 40 + 2];
static RtVersion version = {"1.9.0", {8, 328, 648, 968}, {FN_ASK, FN_ASK + 1, FN_ASK + 2, FN_ASK + 3}, FN_DRAW, FN_GIVE, 1288};
typedef struct { uint64_t vtable; int done, finishes, by; } Racer;
static struct { uint8_t pad[0x68]; uint32_t state[4]; } manager;
static GuestFn hosts[8];
static int n_hosts, lan, trial, locked, race = 1, on = 1, held, gave;
static const char *laps = "3", *items = "game";
static uint64_t ticks = 1000;

static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return !off ? 0 : off >= 5000 ? off : (uint64_t)(uintptr_t)image + off; }
static int cfg_bool(const char *k) { return !strcmp(k, "MKW_LAN") ? lan : on; }
static int cfg_int(const char *k) { (void)k; return atoi(laps); }
static const char *cfg_value(const char *k) { (void)k; return items; }
static int hacks_locked(void) { return locked; }
static int race_scene_time_trial(void) { return trial; }
static int race_scene_on(void) { return race; }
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
    va_end(a);
    return c->x[0];
}

#include "race.inc"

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


@pytest.mark.parametrize("name", SETS)
def test_the_boxes_give_the_set(exe: Path, name: str) -> None:
    mask = hex(SETS[name])
    assert out(exe, "items", name) == [mask, mask, "1", "1", "1"]


@pytest.mark.parametrize(("name", "how"), [("game", ""), ("shells", "trial"), ("random", "lan"), ("none", "locked")])
def test_the_games_own_items(exe: Path, name: str, how: str) -> None:
    assert out(exe, "items", name, how) == [hex(1 << 18), "0x77", "1", "1", "1"]


def test_no_items(exe: Path) -> None:
    assert out(exe, "items", "none")[3:] == ["0", "0"]


@pytest.mark.parametrize(("version", "draw", "give"), [("180", "item_draw_fn", "item_give_fn"), ("190", "item_draw_fn", "item_give_fn")])
def test_sites(version: str, draw: str, give: str) -> None:
    text = (ROOT / f"recomp/patches-mkw-{version}.txt").read_text(encoding="utf-8")
    row = (ROOT / "runtime/core/boot/version.c").read_text(encoding="utf-8").split(f".number = {version}", 1)[1]
    fn = {k: int(re.search(rf"\.{k} = (0x[0-9a-f]+)", row)[1], 16) for k in (draw, give)}
    host = {k: int(v, 16) for k, v in re.findall(r"#define (\w+)_HOST (0x[0-9a-f]+)", SOURCE.read_text(encoding="utf-8"))}
    page = srccut.patch_page(text)
    assert re.search(r"^set racehacks MKW_RACE_HACKS_PATCH 1$", text, re.M)
    want = {fn[draw]: host["ITEM_DRAW"], fn[give]: host["ITEM_GIVE"]}
    seen = []
    for at, orig, repl in srccut.patch_sites(text, "racehacks"):
        seen.append(want[srccut.bl_target(at, orig)])
        assert srccut.bl_target(at, repl) == page + seen[-1]
    assert sorted(seen) == sorted([*[host["ITEM_DRAW"]] * 2, *[host["ITEM_GIVE"]] * 2])
