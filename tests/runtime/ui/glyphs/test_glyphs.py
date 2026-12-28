"""The button icon sheet is drawn off the render path (runtime/ui/glyphs/glyphs.c), with the drawing itself faked.

Why: going from the keyboard to the controller redrew the sheet inside the texture upload, with the texture lock held:
50-62 ms frames in a player's logs (27/12/2026). A change now starts a thread, the old icons stay until its picture is
whole, and the upload copies it. The thread runs when the test says so, so any drawing on the caller's side shows.

Usage: uv run pytest tests/runtime/ui/glyphs/test_glyphs.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/glyphs/glyphs.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "input.h"
#include "input_map.h"
#include "ui/glyphs/glyphs.h"
#include "ui/glyphs/glyph_draw.h"
#define CHECK(x) do { if (!(x)) { printf("line %d: %s\n", __LINE__, #x); return 1; } } while (0)
typedef struct { int held; } PlatMutex;
#define PLAT_MUTEX_INIT {0}
static void plat_mutex_lock(PlatMutex *m) { if (m->held++) abort(); }
static void plat_mutex_unlock(PlatMutex *m) { if (--m->held) abort(); }
static void (*thread)(void *);
static int spawns, spawn_ok = 1;
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *name, size_t stack) {
    (void)arg, (void)name, (void)stack;
    if (spawn_ok) thread = fn, spawns++;
    return spawn_ok;
}
void rt_log(const char *f, ...) { (void)f; }
static const char *icons = "xbox";
#define cfg_value(k) (!strcmp(k, "MKW_BUTTON_ICONS") ? icons : "xbox")
#define cfg_get(k) NULL
int input_last_device(void) { return INPUT_DEVICE_PAD; }
int input_pad_layout(void) { return PAD_LAYOUT_XBOX; }
int input_player_label(int p, int b) { return p == 1 ? (b == PAD_SOUTH ? PAD_LABEL_CROSS : PAD_LABEL_CIRCLE) : 0; }
uint32_t input_player_mask(void) { return 3; }
int input_pad_layout_pick(const char *set, int east_a) { (void)set, (void)east_a; return PAD_LAYOUT_XBOX; }
void input_map_snapshot(InputMap *m) { memset(m, 0, sizeof *m); }
void input_pointer_map(InputMap *m) { (void)m; }
uint32_t input_key_char(int k) { (void)k; return 0; }
const unsigned char *menu_look_font_data(void) { return NULL; }
void glyph_font_set(const unsigned char *t) { (void)t; }
static int colour, drawn;
void glyph_round(GlyphCanvas *c, GlyphBox b, const char *l) { (void)c, (void)b, (void)l; colour = 1; }
void glyph_circle(GlyphCanvas *c, float x, float y, float r, float w) { (void)c, (void)x, (void)y, (void)r, (void)w; colour = 1; }
void glyph_tab(GlyphCanvas *c, GlyphBox b, const char *l) { (void)c, (void)b, (void)l; colour = 1; }
void glyph_ps_face(GlyphCanvas *c, GlyphBox b, int f) { (void)c, (void)b, (void)f; colour = 1; }
void glyph_menu_button(GlyphCanvas *c, GlyphBox b, int s, int p) { (void)c, (void)b, (void)s, (void)p; colour = 1; }
void glyph_dpad(GlyphCanvas *c, GlyphBox b, int d) { (void)c, (void)b, (void)d; colour = 1; }
void glyph_keycap(GlyphCanvas *c, GlyphBox b, const char *l, int d) { (void)c, (void)b, (void)l, (void)d; colour = 2; }
void glyph_mouse(GlyphCanvas *c, GlyphBox b, int k) { (void)c, (void)b, (void)k; colour = 2; }
void glyph_compose(const GlyphCanvas *c, uint8_t *p, size_t row, const GlyphLook *l) {
    (void)l;
    for (int y = 0; y < c->size; y++) memset(p + (size_t)y * row, colour, (size_t)c->size * 4);
    drawn++;
}
static uint64_t test_hash;
#include "glyphs.inc"

static uint8_t game[SHEET * SHEET * 4], up[SHEET * SHEET * 4];
static uint32_t gen;
static int upload(void) {
    memcpy(up, game, sizeof up);
    return glyphs_apply(0x1000, FMT_RGBA8_SRGB, SHEET, SHEET, up, SHEET * 4, &gen);
}
static int first_cell(void) { return up[(size_t)(SHEET - 1) * SHEET * 4]; }

int main(void) {
    memset(game, 0xff, sizeof game);
    CHECK(!upload() && !memcmp(up, game, sizeof up));
    CHECK(!glyphs_ready(0) && !spawns);
    CHECK(!glyphs_player_draw(1, up));
    test_hash = fnv1a(game, sizeof game, 0xcbf29ce484222325ull);
    CHECK(upload() && drawn > 0 && first_cell() == 1);
    CHECK(gen == glyphs_generation() && !glyphs_ready(gen) && !spawns);

    icons = "keyboard";
    int before = drawn;
    uint32_t xbox = gen;
    spawn_ok = 0;
    CHECK(!glyphs_ready(gen));
    spawn_ok = 1;
    CHECK(!glyphs_ready(gen) && !glyphs_ready(gen) && spawns == 1);
    CHECK(upload() && first_cell() == 1 && gen == xbox);
    CHECK(drawn == before);
    thread(NULL);
    CHECK(drawn > before && glyphs_ready(gen));
    before = drawn;
    CHECK(upload() && first_cell() == 2 && drawn == before);
    CHECK(gen == glyphs_generation() && !glyphs_ready(gen));

    icons = "xbox";
    CHECK(!glyphs_ready(gen) && spawns == 2);
    icons = "playstation";
    thread(NULL);
    CHECK(!glyphs_ready(gen) && spawns == 3);
    thread(NULL);
    CHECK(glyphs_ready(gen) && upload() && gen == glyphs_generation());

    icons = "nintendo";
    CHECK(!glyphs_ready(gen));
    thread(NULL);
    CHECK(glyphs_ready(gen) && upload() && !memcmp(up, game, sizeof up));

    icons = "auto";   // player 2's own sheet, a PlayStation controller's (#1400): player 1's stays as it is
    CHECK(!glyphs_ready(gen));
    thread(NULL);
    CHECK(upload() && first_cell() == 1 && gen != glyphs_player_generation(1));
    memset(up, 0, sizeof up), before = spawns;
    CHECK(glyphs_player_draw(1, up) == glyphs_player_generation(1) && first_cell() == 1 && up[0] == 0xff);
    CHECK(!glyphs_ready(gen) && spawns == before);
    puts("ok");
    return 0;
}
"""


def test_the_caller_never_draws_a_change(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("#define FMT_RGBA8 ") :].replace("0x832514785d492576ull", "test_hash")
    assert "test_hash" in cut
    dirs = ("runtime", "runtime/input", "runtime/core/base", "runtime/ui/glyphs")
    flags = ("-std=gnu11", "-O1", *(f"-I{ROOT / d}" for d in dirs))
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"glyphs.inc": cut}, flags=flags))
    assert r.returncode == 0, r.stdout + r.stderr
