// Players 2 to 4 keep their settings page (#1075): MKW_KEEP_PLAYERS=1. The game saves the page's choices (Smart
// Steering, Auto-Accelerate...) for player 1 only; players 2 to 4 start with the defaults at each start.
//
// While it runs the game holds each local player's choices as 8 bytes, one byte per row, in one object (version.h
// `players`): main+0x8ff3f0 (1.8.0) fills player 1's from the save and the others' with the defaults, and the page
// writes them back when it closes. Two classes of sequence nodes show the page: SettingView (title menu, pause) and
// PartsSelectEx (character select); both write in their message handler. As core/boot/race_scene.c does, those two
// vtable slots and the title menu's start point at a host function that calls the class's own method: nothing runs on
// any other call. What a handler changes for players 2-4 goes to <profile>/local-players.txt, never to the game's save;
// the title menu gives them back through the game's own setters.
//
// Smart Steering and Auto-Accelerate are what #1075 asks for. Tilt Controls and the "defaults given" byte go with them:
// for some controllers the game itself turns Auto-Accelerate and Tilt Controls on, once per player, while that byte is 0
// (main+0xa90a40), which would undo a remembered "off".
//
// MKW_SELF_DRIVE=1 (diagnosis): player 1 gets Smart Steering and Auto-Accelerate at the title menu, as in the benchmark, so a
// measured Grand Prix (MKW_QUICK_RACE=gp) has a kart that stays on the road whatever the save says: with both off it
// left the first bend for the grass and drove alone from ~20 s on, and the frames were lighter than a player's. The game's setters
// write the choice to the save too: for runs on a copy of the profile.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "benchmark.h"
#include "cfg.h"
#include "hacks.h"
#include "host.h"
#include "platform/platform.h"
#include "version.h"

#define SLOT_ENTER 10   // from a node class's name getter to the method that starts it (race_scene.c)
enum { PLAYERS = 4, STRIDE = 8, KEPT = 4 };

typedef struct { uint8_t v[KEPT]; } Choices;
static const struct { const char *name; uint8_t at; } kept[KEPT] = {
    {"smart", 0}, {"accel", 2}, {"tilt", 1}, {"given", 7}};   // the file's names; the byte of the player's 8

// This diagnostic has no menu default for cfg_bool. Require an explicit yes before touching the save.
int self_drive(void) {
    const char *v = cfg_get("MKW_SELF_DRIVE");
    if (!v || !*v || !strcmp(v, "0") || !strcasecmp(v, "off") || !strcasecmp(v, "false") || !strcasecmp(v, "no")) return 0;
    if (!strcmp(v, "1") || !strcasecmp(v, "on") || !strcasecmp(v, "true") || !strcasecmp(v, "yes")) return 1;
    rt_log("MKW_SELF_DRIVE=%s is not a boolean, leaving self-drive off", v);
    return 0;
}

static Choices store[PLAYERS];
static int stored[PLAYERS];
static uint64_t orig_view, orig_parts, orig_title;

// ---- the file: "p2 smart=0 accel=0 tilt=0 given=1", one line per player who changed something

// One line into store: 1 when it is valid, 0 for a comment or an empty line, -1 when it is neither.
static int parse_line(const char *line) {
    line += strspn(line, " \t\r");
    if (!*line || *line == '#') return 0;
    int p = 0, v[KEPT], end = 0;
    if (sscanf(line, "p%1d smart=%1d accel=%1d tilt=%1d given=%1d %n", &p, &v[0], &v[1], &v[2], &v[3], &end) != 5 ||
        !end || line[end] || p < 2 || p > PLAYERS)
        return -1;
    for (int k = 0; k < KEPT; k++)
        if (v[k] != 0 && v[k] != 1) return -1;
    for (int k = 0; k < KEPT; k++) store[p - 1].v[k] = (uint8_t)v[k];
    stored[p - 1] = 1;
    return 1;
}

static int file_path(char *out, size_t cap) {
    return snprintf(out, cap, "%s/local-players.txt", rt_config()->profile) < (int)cap;
}

static void load(void) {
    char path[4200];
    uint64_t n = 0;
    char *text = file_path(path, sizeof path) ? (char *)plat_file_read(path, &n) : NULL;
    if (!text) return;   // nothing kept yet
    int line_no = 1;
    for (char *at = text; at < text + n; line_no++) {
        char *nl = memchr(at, '\n', (size_t)(text + n - at)), *next = nl ? nl + 1 : text + n;
        if (nl) *nl = 0;
        if (parse_line(at) < 0)
            rt_log("keep players: %s line %d is not valid: ignored, that player starts with the game's defaults", path,
                   line_no);
        at = next;
    }
    free(text);
}

static void save(void) {
    char path[4200], text[512];
    int n = snprintf(text, sizeof text, "# Players 2 to 4's choices in the game's settings page (MKW_KEEP_PLAYERS)\n");
    for (int p = 1; p < PLAYERS; p++)
        if (stored[p])
            n += snprintf(text + n, sizeof text - (size_t)n, "p%d smart=%d accel=%d tilt=%d given=%d\n", p + 1,
                          store[p].v[0], store[p].v[1], store[p].v[2], store[p].v[3]);
    if (!file_path(path, sizeof path) || !plat_file_write_atomic(path, text, (size_t)n))
        rt_log("keep players: cannot write %s: the change is not kept", path);
}

// ---- the game's side

static uint8_t *game_bytes(void) {   // player 1's 8 bytes, then the others'; NULL before the game made the object
    uint64_t object = *(uint64_t *)(uintptr_t)rt_main_addr(rt_version()->players);
    return object ? (uint8_t *)(uintptr_t)(object + rt_version()->players_at) : NULL;
}

static Choices read_choices(const uint8_t *all, int p) {
    Choices c;
    for (int k = 0; k < KEPT; k++) c.v[k] = all[p * STRIDE + kept[k].at] & 1;
    return c;
}

// The class's own handler, then what it changed for players 2-4: only a choice made in the page is kept, not what the
// game sets by itself elsewhere.
static void page_message(Cpu *c, uint64_t orig) {
    const uint8_t *all = game_bytes();
    Choices before[PLAYERS];
    for (int p = 1; all && p < PLAYERS; p++) before[p] = read_choices(all, p);
    rt_call(c, orig, 8, c->x[0], c->x[1], c->x[2], c->x[3], c->x[4], c->x[5], c->x[6], c->x[7]);
    int changed = 0;
    for (int p = 1; all && p < PLAYERS; p++) {
        Choices now = read_choices(all, p);
        if (!memcmp(&now, &before[p], sizeof now)) continue;
        store[p] = now, stored[p] = changed = 1;
        rt_log("keep players: player %d chose smart steering %s, auto-accelerate %s, tilt %s", p + 1,
               now.v[0] ? "on" : "off", now.v[1] ? "on" : "off", now.v[2] ? "on" : "off");
    }
    if (changed) save();
}

static void host_view_message(Cpu *c) { page_message(c, orig_view); }
static void host_parts_message(Cpu *c) { page_message(c, orig_parts); }

// The title menu starts: the save is loaded and nobody but player 1 has joined
static void host_title_start(Cpu *c) {
    const RtVersion *v = rt_version();
    uint64_t arg[8];
    memcpy(arg, c->x, sizeof arg);
    uint8_t *all = game_bytes();
    if (all && (bench_on() || self_drive())) {   // the benchmark's kart: nothing of its run is saved (fs_host.c)
        int32_t player = 0;
        const Choices was = read_choices(all, 0);
        rt_call(c, rt_main_addr(v->players_set[0]), 2, (uint64_t)1, (uint64_t)(uintptr_t)&player);
        rt_call(c, rt_main_addr(v->players_set[1]), 2, (uint64_t)1, (uint64_t)(uintptr_t)&player);
        Choices now = read_choices(all, 0);
        rt_log("%s: smart steering %s, auto-accelerate %s (the save: %s, %s)", bench_on() ? "benchmark" : "self drive",
               now.v[0] ? "on" : "off", now.v[1] ? "on" : "off", was.v[0] ? "on" : "off", was.v[1] ? "on" : "off");
    }
    for (int p = 1; all && p < PLAYERS; p++) {
        Choices now = read_choices(all, p);
        if (!stored[p] || !memcmp(&now, &store[p], sizeof now)) continue;
        int32_t player = p;   // the setters take a pointer to the player's number
        for (int k = 0; k < 3; k++)
            rt_call(c, rt_main_addr(v->players_set[k]), 2, (uint64_t)store[p].v[k], (uint64_t)(uintptr_t)&player);
        all[p * STRIDE + kept[3].at] = store[p].v[3];   // its setter also writes player 1's save
        now = read_choices(all, p);
        rt_log("keep players: player %d has smart steering %s, auto-accelerate %s, tilt %s%s", p + 1,
               now.v[0] ? "on" : "off", now.v[1] ? "on" : "off", now.v[2] ? "on" : "off",
               memcmp(&now, &store[p], sizeof now) ? " (the game refused a kept choice)" : "");
    }
    rt_call(c, orig_title, 8, arg[0], arg[1], arg[2], arg[3], arg[4], arg[5], arg[6], arg[7]);
}

// The vtable slot's method becomes fn
static void take_slot(uint64_t slot_off, const char *name, GuestFn fn, uint64_t *orig) {
    uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(slot_off);
    *orig = *slot;
    *slot = hostfn_register(name, fn);
}

// Whether a slot holds the method this version's row names
static int slot_holds(uint64_t slot_off, uint64_t fn_off) {
    return *(const uint64_t *)(uintptr_t)rt_main_addr(slot_off) == rt_main_addr(fn_off);
}

// After race_scene_init (both take the title menu's start: this one calls that one) and before hostfn_seal
void keep_players_init(void) {
    const int keep = cfg_bool("MKW_KEEP_PLAYERS");
    if (!keep && !bench_on() && !self_drive()) return;
    const RtVersion *v = rt_version();
    uint64_t title = 0;
    for (int k = 0; k < RT_RACE_EVENTS && v->race_events[k].name_slot; k++)
        if (!strcmp(v->race_events[k].name, "TitleMenuMain")) title = v->race_events[k].name_slot + 8u * SLOT_ENTER;
    if (!v->players || !title) {
        rt_log("keep players: not known for game version %s: MKW_KEEP_PLAYERS has no effect", v->display);
        return;
    }
    // Both page slots before any is taken: with one of them the feature would run in part after saying it does not. The
    // title's holds race_scene.c's host function by now, so there is no method to compare it with.
    if (keep && (!slot_holds(v->setting_view_slot, v->setting_view_fn) || !slot_holds(v->parts_select_slot, v->parts_select_fn))) {
        rt_log("keep players: the settings page is not where version %s has it: MKW_KEEP_PLAYERS has no effect",
               v->display);
        return;
    }
    if (keep) {
        load();
        take_slot(v->setting_view_slot, "<keep players: settings page>", host_view_message, &orig_view);
        take_slot(v->parts_select_slot, "<keep players: character select>", host_parts_message, &orig_parts);
    }
    take_slot(title, "<keep players: title menu>", host_title_start, &orig_title);
}
