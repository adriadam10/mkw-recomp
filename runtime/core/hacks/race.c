// Hacks of a race (1.8.0 and 1.9.0): finish it now (F6, MKW_FINISH_KEY), its number of laps (MKW_LAPS), its racers
// (MKW_RACERS) and the items the boxes give (MKW_ITEMS). None in a time trial, whose times are records, with MKW_LAN on or while a plugin locks the
// hacks (lock.c). Addresses in version.h; the sites are patch set racehacks (recomp/patches-mkw-180.txt, -190.txt).
//
// Finish: each racer has a strategy object that says when it is done. Its slot 25, "finished?", is asked every frame of
// the race, and its slot 31 finishes the racer as the game does with those still driving when it stops waiting: with the
// time they would have made at their pace. Slot 25 points at a host function here; with the key pressed it calls slot 31
// first. The knockout's strategies have their own two methods in the same slots.
//
// Laps: the race's object holds them (3 as it is made, which a cup's first course keeps; 0 or 1 is a route from place to
// place, counted in stretches). Until the race begins, a 3 there becomes the number chosen, and goes back to 3 when the
// hack does not apply any more: the object outlives the race. A route, or a course of another number, keeps its own.
//
// Racers: the game keeps its totals in one object (26 places, 4 local players, 24 racers) and fills a race with COMs up to
// the third; the teams and the standings divide and count by it too. It is changed there for a Grand Prix or a VS race
// (#1348), and is 24 for any other: the knockout's cuts, battles and free roam are made for that many. VS has its own
// constant for "everyone", which takes the total too. With "No COM" the game itself races with fewer.
//
// Items: one function draws the item of a box and gives the caller the mask of the items the roulette may show. Its two
// callers call here: the game's own draw runs, and with a choice the item is another of the chosen mask, whatever the
// place in the race. With "none" the function above it, which starts the roulette, says that nothing was given.
#include <stdatomic.h>
#include <string.h>

#include "cfg.h"
#include "cpu.h"
#include "hacks.h"
#include "host.h"
#include "input.h"
#include "version.h"

#define ITEM_DRAW_HOST 0xbe0   // patch page offsets (set racehacks): bl of the item's draw (manager, u64 *mask, request)
#define ITEM_GIVE_HOST 0xbd0   // bl of what starts a box's roulette (item holder, ...): 1 when it did
#define RACERS_HOST 0xbb0      // bl of what chooses who takes part in a race (its sequence node)
#define RACER_MASK_HOST 0xba0  // mov w9, #0xffffff: VS's mask of everyone

enum { SLOT_FINISHED = 25, SLOT_FINISH = 31, FINISH_TICKS = 60, COURSE_LAPS = 3, LAPS_AT = 0x128, DRAW_STATE = 0x68 };
enum { RACERS = 24, RACERS_AT = 8, RULE_NOW = 0xe0, MODE_CUP = 1, MODE_VS = 2 };   // rule: mode, cup id, ...

static int hacks_apply(void) { return !hacks_locked() && !cfg_bool("MKW_LAN") && !race_scene_time_trial(); }

// ---- finish the race

static _Atomic uint64_t finish_until;   // the tick the key's order ends at; 0 none
static uint64_t orig_finished[RT_FINISH_SLOTS];

static int finish_asked(void) {
    uint64_t until = atomic_load_explicit(&finish_until, memory_order_relaxed);
    return until && frame_step_ticks() < until;
}

static void host_finished(Cpu *c, int k) {
    uint64_t self = c->x[0];
    rt_call(c, orig_finished[k], 1, self);
    if ((c->x[0] & 1) || !finish_asked()) return;
    const uint64_t *methods = (const uint64_t *)(uintptr_t)*(const uint64_t *)(uintptr_t)self;
    rt_call(c, methods[SLOT_FINISH], 1, self);
    rt_call(c, orig_finished[k], 1, self);
}

static void host_finished_0(Cpu *c) { host_finished(c, 0); }
static void host_finished_1(Cpu *c) { host_finished(c, 1); }
static void host_finished_2(Cpu *c) { host_finished(c, 2); }
static void host_finished_3(Cpu *c) { host_finished(c, 3); }

void race_hacks_init(void) {
    static const GuestFn host[RT_FINISH_SLOTS] = {host_finished_0, host_finished_1, host_finished_2, host_finished_3};
    const RtVersion *v = rt_version();
    if (!v->finish_vtables[0]) return;
    for (int k = 0; k < RT_FINISH_SLOTS; k++) {   // every slot before any is taken
        uint64_t at = rt_main_addr(v->finish_vtables[k]) + 8 * SLOT_FINISHED;
        if (*(const uint64_t *)(uintptr_t)at != rt_main_addr(v->finished_fn[k])) {
            rt_log("race hacks: the racers' finish is not where version %s has it: F6 has no effect", v->display);
            return;
        }
    }
    for (int k = 0; k < RT_FINISH_SLOTS; k++) {
        uint64_t *slot = (uint64_t *)(uintptr_t)rt_main_addr(v->finish_vtables[k]) + SLOT_FINISHED;
        orig_finished[k] = *slot;
        *slot = hostfn_register("<finish the race>", host[k]);
    }
}

void race_finish(void) {
    const char *no = !orig_finished[0]        ? "not known for this game version"
                     : race_scene_time_trial() ? "not in a time trial"
                     : !hacks_apply()          ? "not in a LAN race or while a plugin locks the hacks"
                     : !race_scene_on()        ? "there is no race"
                                               : NULL;
    if (!no) atomic_store_explicit(&finish_until, frame_step_ticks() + FINISH_TICKS, memory_order_relaxed);
    rt_log("race hacks: finish the race%s%s", no ? ": " : "", no ? no : "");
}

static void laps_poll(void) {
    static uint32_t ours;   // the number written over the game's 3; 0: none
    const RtVersion *v = rt_version();
    uint64_t object = v->race_object ? *(const uint64_t *)(uintptr_t)rt_main_addr(v->race_object) : 0;
    if (!object || race_scene_on()) return;
    uint32_t *laps = (uint32_t *)(uintptr_t)(object + LAPS_AT);
    if (*laps != ours) ours = 0;   // the game stored its own since
    if (!ours && *laps != COURSE_LAPS) return;
    int want = cfg_int("MKW_LAPS");
    if (want < 1 || want > 9 || !hacks_apply()) want = COURSE_LAPS;
    if (*laps == (uint32_t)want) return;
    rt_log("race hacks: a course of 3 laps has %d (MKW_LAPS)", want);
    *laps = (uint32_t)want;
    mem_mark(object + LAPS_AT, 4);
    ours = want == COURSE_LAPS ? 0 : (uint32_t)want;
}

// ---- racers

static uint32_t *racer_total(void) {
    const RtVersion *v = rt_version();
    uint64_t totals = v->race_totals ? *(const uint64_t *)(uintptr_t)rt_main_addr(v->race_totals) : 0;
    return totals ? (uint32_t *)(uintptr_t)(totals + RACERS_AT) : NULL;
}

static void racers_set(int ours) {
    uint32_t *total = racer_total(), want = ours && hacks_apply() ? (uint32_t)cfg_int("MKW_RACERS") : RACERS;
    if (want != 8 && want != 12 && want != 16) want = RACERS;
    if (!total || !*total || *total == want) return;   // 0: the game has not written it yet
    rt_log("race hacks: a race has %u racers (MKW_RACERS)", want);
    *total = want;
    mem_mark((uint64_t)(uintptr_t)total, 4);
}

// A race is being set up, its rules known only now (in the VS rules' pages the mode is still 0: the COMs are shared out
// among the teams for 24, always to the team with the most room, so the first ones leave the teams even too)
static void host_racers(Cpu *c) {
    const RtVersion *v = rt_version();
    uint64_t node = c->x[0], rules = *(const uint64_t *)(uintptr_t)rt_main_addr(v->players);
    const uint32_t *rule = rules ? *(const uint32_t *const *)(uintptr_t)(rules + RULE_NOW) : NULL;
    int ours = rule && rule[0] == MODE_VS;
    if (rule && rule[0] == MODE_CUP)   // 0: a cup of the Grand Prix, 1: a rally of the knockout
        ours = !(uint32_t)rt_call(c, rt_main_addr(v->cup_kind_fn), 1, (uint64_t)(uintptr_t)&rule[1]);
    racers_set(ours);
    rt_call(c, rt_main_addr(v->racers_fn), 1, node);
}

static void host_racer_mask(Cpu *c) {
    const uint32_t *total = racer_total();
    c->x[9] = (1u << (total ? *total : RACERS)) - 1;
}

void race_hacks_poll(void) {
    static int was;
    laps_poll();
    if (race_scene_title()) racers_set(0);   // whatever is chosen next counts on 24 until its race is set up
    int down = cfg_bool("MKW_FINISH_KEY") && input_hack_key(HACK_KEY_FINISH);
    if (down && !was) race_finish();
    was = down;
}

// ---- items: bit n is item n of the game's list (1.9.0 main+0x35853e0)

enum { ITEMS_GAME, ITEMS_NONE, ITEMS_SOME };

// The setting now; *mask the items to draw from with ITEMS_SOME
static int items_choice(uint32_t *mask) {
    static const struct { const char *name; uint32_t mask; } sets[] = {
        {"mushrooms", 0x1000c10},   // mushroom, three, golden, mega: the game's own VS set of them
        {"shells", 0xa30c},         // green and red, one and three, spiny, coin: its set too
        {"random", 0x1f7ffffe},     // every item but the food, which has its own draw
    };
    const char *want = cfg_value("MKW_ITEMS");
    if (!strcmp(want, "game") || !hacks_apply()) return ITEMS_GAME;
    if (!strcmp(want, "none")) return ITEMS_NONE;
    for (int i = 0; i < 3; i++)
        if (!strcmp(want, sets[i].name)) return *mask = sets[i].mask, ITEMS_SOME;
    return ITEMS_GAME;
}

// Item number `random` of the mask, each as likely
static int item_of(uint32_t mask, uint32_t random) {
    int nth = (int)(((uint64_t)random * (unsigned)__builtin_popcount(mask)) >> 32);
    while (nth--) mask &= mask - 1;
    return __builtin_ctz(mask);
}

// The first items of each choice, in the log: item 0 is none given
static void item_note(int item, uint32_t mask) {
    static _Atomic uint32_t noted;
    static _Atomic int n;
    if (atomic_exchange(&noted, mask) != mask) atomic_store(&n, 0);
    if (atomic_fetch_add(&n, 1) < 8) rt_log("race hacks: a box gives item %d (MKW_ITEMS=%s)", item, cfg_value("MKW_ITEMS"));
}

static void host_item_draw(Cpu *c) {
    uint64_t manager = c->x[0], shown = c->x[1];
    uint32_t mask, state[4];
    rt_call(c, rt_main_addr(rt_version()->item_draw_fn), 3, manager, shown, c->x[2]);
    if (items_choice(&mask) != ITEMS_SOME) return;
    // the game's own generator, which its draw has just moved on: the same seed gives the same items (MKW_SEED)
    memcpy(state, (const void *)(uintptr_t)(manager + DRAW_STATE), sizeof state);
    c->x[0] = (uint64_t)item_of(mask, (state[0] ^ state[1] ^ state[2] ^ state[3]) * 0x9e3779b1u);
    *(uint64_t *)(uintptr_t)shown = mask;
    mem_mark(shown, 8);
    item_note((int)c->x[0], mask);
}

static void host_item_give(Cpu *c) {
    uint32_t mask;
    if (items_choice(&mask) == ITEMS_NONE) c->x[0] = 0, item_note(0, 1);
    else rt_call(c, rt_main_addr(rt_version()->item_give_fn), 3, c->x[0], c->x[1], c->x[2]);
}

void race_hacks_host(uint64_t patch_page) {
    rt_register_host(patch_page + ITEM_DRAW_HOST, host_item_draw);
    rt_register_host(patch_page + ITEM_GIVE_HOST, host_item_give);
    rt_register_host(patch_page + RACERS_HOST, host_racers);
    rt_register_host(patch_page + RACER_MASK_HOST, host_racer_mask);
}
