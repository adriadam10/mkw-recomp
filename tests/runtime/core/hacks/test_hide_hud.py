"""The race without its HUD (runtime/core/hacks/hide_hud.c), built whole over model layouts, and its site (set
hidehud) in the tables of 1.8.0 and 1.9.0:

- F7 takes the HUD's layouts off at once and puts them back; the pause menu, the fades and what has no name are drawn.
  Off is the layout's root made invisible, and one the game had hidden itself is not shown.
- the site is live only while something is hidden; a layout built at the address of another keeps its own.
- the map's icons stay on the world map and the prompts with the pause menu; out of a race everything is drawn.
- the setting off, or a plugin's lock, brings the HUD back.
- every name it hides is a layout of the reviewed table (recomp/hud-classes-180.tsv).

Usage: uv run pytest tests/runtime/core/hacks/test_hide_hud.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/hacks/hide_hud.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef void (*GuestFn)(Cpu *);
typedef struct { const char *name; } RtPatchSet;
typedef struct { const RtPatchSet *patch_sets; int npatch_sets; } RtGame;
enum { HACK_KEY_HUD, FN_READY = 100 };
static const RtPatchSet sets[] = {{"uiproj"}, {"hidehud"}};
static const RtGame game = {sets, 2};
static uint64_t vtable[64], ticks = 50;
static int patch, set_on, race = 1, locked, held;
typedef struct { uint64_t vt; const char *name; uint8_t pad[0x48], flags; } Root;   // the model: the root knows its layout's name
static Root roots[16];
static int nroots;
typedef struct { uint64_t vt, pad[2], root; } Layout;

static const RtGame *rt_game(void) { return &game; }
static int cfg_bool(const char *k) { (void)k; return set_on; }
static int hacks_locked(void) { return locked; }
static int input_hack_key(int k) { (void)k; return held; }
static int race_scene_course(void) { return race; }
static uint64_t frame_step_ticks(void) { return ticks; }
static const char *ui_layout_name(uint64_t root) { return ((const Root *)(uintptr_t)root)->name; }
static void rt_patch_switch(int set, int on) { if (set == 1) patch = on; }
static void rt_register_host(uint64_t at, GuestFn fn) { (void)at, (void)fn; }
static void rt_log(const char *f, ...) { (void)f; }
#include "hud.inc"

// Arguments: "key" a press, "off" / "lock" the setting off / a plugin's lock, "menu" out of the race, "wait" a second;
// "set": s when the site is live, "reuse NAME": the first layout closed and NAME built there; another one, a frame of the
// layout of that name ("-": unknown, "NAME!": hidden by the game itself): 1 when its root is visible
int main(int argc, char **argv) {
    vtable[0xb8 / 8] = FN_READY, set_on = 1;
    hide_hud_host(0);
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        ticks++;
        if (!strcmp(a, "key")) {
            held = 1, hide_hud_poll(), hide_hud_poll(), held = 0, hide_hud_poll();
            continue;
        }
        if (!strcmp(a, "off")) set_on = 0;
        else if (!strcmp(a, "lock")) locked = 1;
        else if (!strcmp(a, "menu")) race = 0;
        else if (!strcmp(a, "wait")) ticks += 60;
        else if (!strcmp(a, "set")) printf("%s", patch ? "s" : "-");
        else if (!strcmp(a, "reuse")) roots[0].name = argv[++i], roots[0].flags = 0xc0;
        else {
            int k = 0;
            while (k < nroots && strcmp(roots[k].name ? roots[k].name : "-", a)) k++;
            if (k == nroots) roots[nroots++] = (Root){(uint64_t)(uintptr_t)vtable, strcmp(a, "-") ? a : NULL, {0}, 0xc1};
            Layout layout = {(uint64_t)(uintptr_t)vtable, {0}, (uint64_t)(uintptr_t)&roots[k]};
            Cpu c = {{0}};
            c.x[8] = layout.vt, c.x[20] = (uint64_t)(uintptr_t)&layout;
            if (patch) host_layout_ready(&c);   // the site is live only with the set on
            printf("%s", patch && c.x[8] != FN_READY ? "?" : roots[k].flags == 0xc1 ? "1" : roots[k].flags == 0xc0 ? "0" : "?");
            continue;
        }
        hide_hud_poll();
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").split('#include "version.h"', 1)[1]
    return srccut.build(tmp_path_factory.mktemp("hud"), HARNESS, {"hud.inc": body}, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("steps", "want"),
    [
        ("RaceInfo_1 key RaceInfo_1 MiniMap_01 MapIcon_00 KeyAssign_00 PauseMenu_00 Fader_1 - key RaceInfo_1", "100001111"),
        ("key Map_00 MapIcon_00 MapMassIcon_00 wait MapIcon_00 MapMassIcon_00", "11100"),
        ("key PauseMenu_00 KeyAssign_00 RaceInfo_1 wait KeyAssign_00", "1100"),
        ("key menu RaceInfo_1 MapIcon_00", "11"),
        ("key RaceInfo_4 off RaceInfo_4", "01"),
        ("key RaceInfo_2 lock RaceInfo_2 key RaceInfo_2", "011"),
        ("off key RaceInfo_1", "1"),
        ("set key set RaceInfo_1 MiniMap_01 key set RaceInfo_1 wait set MiniMap_01 set", "-s00s1s1s"),
        ("RaceInfo_1 key RaceInfo_1 reuse RaceInfo_2 key wait RaceInfo_2", "100"),
        ("key RaceInfo_1 menu wait wait key set", "0-"),
    ],
)
def test_the_key(exe: Path, steps: str, want: str) -> None:
    assert srccut.run(exe, *steps.split()).stdout.strip() == want


def test_the_names_are_layouts() -> None:
    names = re.findall(r'\{"(\w+)", HUD_', SOURCE.read_text(encoding="utf-8"))
    known = {x.split("\t")[0] for x in (ROOT / "recomp/hud-classes-180.tsv").read_text(encoding="utf-8").splitlines()}
    assert len(names) == len(set(names)) == 22 and set(names) <= known


@pytest.mark.parametrize("version", ["180", "190"])
def test_sites(version: str) -> None:
    text = (ROOT / f"recomp/patches-mkw-{version}.txt").read_text(encoding="utf-8")
    page = srccut.patch_page(text)
    assert re.search(r"^set hidehud MKW_HIDE_HUD_PATCH 0$", text, re.M)
    ((at, orig, repl),) = srccut.patch_sites(text, "hidehud")
    assert orig == 0xF9405D08 and srccut.bl_target(at, repl) == page + 0xBC0   # ldr x8, [x8, #0xb8]
