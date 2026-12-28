// The race without its HUD: F7 takes it off and puts it back (MKW_HUD_KEY; 1.8.0 and 1.9.0). The pause menu, the dialogs,
// the photo mode and the fades stay.
//
// Each frame the game readies a layer of the 2D by going through its layouts (1.9.0 main+0x3247c0), and reads each one's
// method for it: while the HUD is off (patch set hidehud, off otherwise) that read comes here, and the root pane of a layout
// of the HUD is made invisible. Both ways it draws ask that: from the root down (main+0x8ace0), and some panes on their own,
// in their order, once every pane above them is visible (main+0x8adf0). The game does not make a root visible again by
// itself, so those taken are kept in a list and given back as they come by here. Not through the panes' matrices: the game
// builds one again only when its pane changes, so a still pane would not notice the key.
#include <stdatomic.h>
#include <string.h>

#include "cfg.h"
#include "cpu.h"
#include "hacks.h"
#include "host.h"
#include "input.h"
#include "version.h"

#define LAYOUT_READY_HOST 0xbc0   // patch page offset (set hidehud): ldr x8, [x8, #0xb8], x8 the vtable of the layout x20

// A layout's root pane and the method in its vtable; a pane's flags
enum { ROOT_AT = 0x18, READY_AT = 0xb8, FLAGS_AT = 0x58, FLAG_VISIBLE = 1 };

// ALWAYS: only there in a race. MAP: also on the world map. PROMPT: also with the pause menu.
enum { HUD_NOT, HUD_ALWAYS, HUD_MAP, HUD_PROMPT };
static int hud_kind(const char *layout) {
    static const struct { const char *name; int kind; } kinds[] = {
        {"RaceInfo_1", HUD_ALWAYS},        {"RaceInfo_2", HUD_ALWAYS},    {"RaceInfo_4", HUD_ALWAYS},
        {"MiniMap_01", HUD_ALWAYS},        {"SubMonitor", HUD_ALWAYS},    {"MapInfo_00", HUD_ALWAYS},
        {"Mission_00", HUD_ALWAYS},        {"MissionTitle_00", HUD_ALWAYS}, {"PassedNum_00", HUD_ALWAYS},
        {"TimeLimit_00", HUD_ALWAYS},      {"TimerBattleMode_00", HUD_ALWAYS}, {"Watching_00", HUD_ALWAYS},
        {"RaceText_00", HUD_ALWAYS},       {"rc_View_00", HUD_ALWAYS},    {"Chat_1", HUD_ALWAYS},
        {"Chat_2", HUD_ALWAYS},            {"MapIcon_00", HUD_MAP},       {"MapIcon_01", HUD_MAP},
        {"MapIcon_02", HUD_MAP},           {"MapIcon_03", HUD_MAP},       {"MapMassIcon_00", HUD_MAP},
        {"KeyAssign_00", HUD_PROMPT},
    };
    for (size_t i = 0; layout && i < sizeof kinds / sizeof *kinds; i++)
        if (!strcmp(kinds[i].name, layout)) return kinds[i].kind;
    return HUD_NOT;
}

static volatile uint64_t map_at, pause_at;   // 1 + the tick the world map and the pause menu were last drawn
static int seen_now(volatile uint64_t *at) { return *at && frame_step_ticks() + 1 - *at < 4; }

static int hud_hides(const char *layout) {
    if (layout && !strcmp(layout, "Map_00")) map_at = frame_step_ticks() + 1;
    if (layout && (!strcmp(layout, "PauseMenu_00") || !strcmp(layout, "OnlinePauseMenu_00"))) pause_at = frame_step_ticks() + 1;
    int kind = race_scene_course() ? hud_kind(layout) : HUD_NOT;
    return kind == HUD_ALWAYS || (kind == HUD_MAP && !seen_now(&map_at)) || (kind == HUD_PROMPT && !seen_now(&pause_at));
}

// The layout's name comes from its tree of panes (patches.c ui_layout_name), too much to read for each every frame: kept
// by root for a quarter of a second, as the game builds a layout at the address of a closed one.
static const char *layout_of(uint64_t root) {
    enum { KEPT = 256, TICKS = 16 };
    static _Thread_local struct { uint64_t root, until; const char *name; } kept[KEPT];
    uint64_t now = frame_step_ticks();
    unsigned at = (unsigned)((root >> 4) * 0x9e3779b1u >> 24) % KEPT;
    if (kept[at].root != root || now >= kept[at].until)
        kept[at].root = root, kept[at].until = now + TICKS, kept[at].name = ui_layout_name(root);
    return kept[at].name;
}

static _Atomic int hidden;

// The roots made invisible here. One whose layout the game closed stays until the course is left; another layout built at
// its address has another name.
enum { TAKEN = 64 };
static struct { uint64_t root; const char *name; } taken[TAKEN];
static _Atomic int ntaken;
static atomic_flag taken_lock = ATOMIC_FLAG_INIT;   // the game readies its layers in more than one thread
static void taken_enter(void) { while (atomic_flag_test_and_set_explicit(&taken_lock, memory_order_acquire)) {} }
static void taken_leave(void) { atomic_flag_clear_explicit(&taken_lock, memory_order_release); }

static void root_show(uint64_t root, const char *name, int show) {
    uint8_t *flags = (uint8_t *)(uintptr_t)(root + FLAGS_AT);
    if (show ? !ntaken : !(*flags & FLAG_VISIBLE)) return;
    taken_enter();
    int at = 0, n = ntaken;
    while (at < n && taken[at].root != root) at++;
    if (!show && at < TAKEN) {
        taken[at].root = root, taken[at].name = name;
        ntaken = at == n ? n + 1 : n;
        *flags &= (uint8_t)~FLAG_VISIBLE;
    } else if (show && at < n) {
        if (taken[at].name == name) *flags |= FLAG_VISIBLE;
        taken[at] = taken[n - 1], ntaken = n - 1;
    }
    taken_leave();
}

static void host_layout_ready(Cpu *c) {
    uint64_t root = *(const uint64_t *)(uintptr_t)(c->x[20] + ROOT_AT);
    const char *name = root ? layout_of(root) : NULL;
    int hides = hud_hides(name);   // asked also while shown: it notes the map and the pause menu
    if (name) root_show(root, name, !(hides && hidden));
    c->x[8] = *(const uint64_t *)(uintptr_t)(c->x[8] + READY_AT);
}

static int hud_set(void) {   // the set's index in this game code; -1 when it has none (1.0.0, or an older preparation)
    const RtGame *g = rt_game();
    for (int i = 0; i < g->npatch_sets; i++)
        if (!strcmp(g->patch_sets[i].name, "hidehud")) return i;
    return -1;
}

void hide_hud(int want) {   // 1 hides it, 0 shows it, -1 the other way
    if (want < 0) want = !hidden;
    if (hacks_locked()) want = 0;
    if (want == hidden) return;
    int set = hud_set();
    hidden = want;
    if (want) rt_patch_switch(set, 1);   // off again in hide_hud_poll, once every root is given back
    rt_log("hud: %s", set < 0 ? "this game code cannot hide it: F7 has no effect" : want ? "hidden" : "shown");
}

void hide_hud_poll(void) {
    static int was, listened;
    int listens = cfg_bool("MKW_HUD_KEY"), down = listens && input_hack_key(HACK_KEY_HUD);
    if (down && !was) hide_hud(-1);
    if ((listened && !listens) || hacks_locked()) hide_hud(0);   // no key to bring it back with
    was = down, listened = listens;

    static uint64_t raced;   // the last tick with the course on screen: a second later its layouts are gone
    uint64_t now = frame_step_ticks();
    if (race_scene_course()) raced = now;
    else if (ntaken && now - raced > 60) taken_enter(), ntaken = 0, taken_leave();
    if (!hidden && !ntaken) rt_patch_switch(hud_set(), 0);
}

void hide_hud_host(uint64_t patch_page) {
    rt_register_host(patch_page + LAYOUT_READY_HOST, host_layout_ready);
}
