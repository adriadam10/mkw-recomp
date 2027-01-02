// The rows of version.h. 1.0.0's are the addresses the runtime had before there was a second version; 1.8.0's were
// found in its executable (11/11/2026) by the same features the 1.0.0 comments describe:
// - nvn_ret: main+0xdd07c8 is the first of the two nvnBootstrapLoader calls in the graphics bring-up (main+0xdd0720,
//   after nv::InitializeGraphics and nn::vi::GetDisplayVsyncEvent, as 1.0.0's main+0xcf39b4).
// - frame_update: main+0x69cbb0 is the only function of main using the frame object's +0x210 (fixed interval), +0x214,
//   +0x218, +0x128 and +0xf0 (game.c); vtable column main+0x367a9e0 slot 28, as 1.0.0's; the game clock is the u32
//   it adds [+0x214] to (adrp/ldr/add/str at main+0x69cd30).
// - zstd: recomp/patches-mkw-180.txt says how each function was found.
// - sdk: tools/gpu/nvn2_procs.py locate(), checked by disassembly.
// - shadow, seed, aspect and the menu focus probe (13/11/2026): recomp/patches-mkw-180.txt says how each site was
//   matched; rb_create is the only function using the string "shadow_map_depth", rb_alloc_init and rb_pool_init the
//   ones naming "agl::utl::DynamicTextureAllocator(DL)" and "...Allocator", rb_pool_new the operator new main+0xeb1a10
//   calls as 1.0.0's main+0x8eb85c does; the two sead::Random constructors are byte-identical to 1.0.0's;
//   ui_focus_fn has 1.0.0's shape (copies 16 bytes of x1 to this+0x3d0, tail call to a twin of main+0xce8620);
//   expheap_create is the one function the game's "RootHeap" creator (main+0xbeb470, as 1.0.0's main+0xcf3050) calls:
//   the same shape (a size check against the 0x120-byte header, the constructor, the free block). main carries two
//   heap libraries: the game's (pead, its heaps' layout: name at +0x20, lock flag at +0xc8) and a middleware's sead
//   (1.0.0 main+0x15511f4, 1.8.0 main+0x1699b30, layout 8 bytes longer: a SafeString name); the game's allocator
//   reads a heap by the first layout (s255h/s255i: a sead heap given to it crashed in main+0x247320).
// - players (23/12/2026): main+0x2514310 is the only function using the settings page's texts ("9222" Smart Steering,
//   "9225" Tilt Controls, "9228" Auto-Accelerate); from it, the page's window, the function that fills its rows
//   (main+0x242f310) and the one that writes them back (main+0x242f680), whose callers are the two node classes' message
//   handlers. In the game, player 2's rows changed the bytes at players_at + 8 as read here.
// - display size (16/11/2026): 1.8.0's render targets and window crop follow the display object's requested size
//   at +0x10 (main+0x471c70 scales it into the targets, main+0x471700 makes it the crop that main+0x69d110 passes
//   to nvnWindowSetCrop), not the output set's GraphicsSystem fields: with a 2448x1848 output the crop stayed
//   2560x1440, and with MKW_RESOLUTION=1080 it was 1920x1080 (MKW_TRACE=gfx). Its only writers are
//   str x12, [x9, #0x10] at main+0x3723b4 (the per-mode size, in main+0x372240, which saves x30) and the leaf
//   setter main+0xde6060 (str x9, [x0 + w2 * 8 + 0x10]), called from main+0x372840 and main+0xde5b58 (the initial
//   size). A leaf's own store cannot take a bl: its ret would return there, so its two calls are hooked instead.
#include <string.h>

#include "version.h"
#include "host.h"

// race_scene.c's nodes, by their name getter's vtable slot (build/seq_nodes.tsv, build/seq_nodes-180.tsv). A GP's
// order (dn1, dn2, 15/11/2026): ReadyRace (the world map), StartIntroMovie, WaitIntroMovie (the cup opening), then
// IsSequenceFlag ~130 frames after the movie (the countdown): the race; ChatUIReady at its finish, under the
// standings (vf1). Free roam: ReadyFreeRun, then ChatUIReady as it begins; from the title menu, only IntoRace2, which a
// race starts too, after its menus (rel-free, rel-bench, 29/12/2026). StartRace and WaitRaceStart never start.
#define RACE_EVENTS(ready, start_movie, wait_movie, flag, finish, gp_end, gp_list, title, vs, tt, to_title, parts, \
                    chat, free, into)                                                                         \
    {{"ReadyRace", ready, RT_RACE_ARM}, {"StartIntroMovie", start_movie, RT_RACE_ARM},                       \
     {"WaitIntroMovie", wait_movie, RT_RACE_ARM}, {"IsSequenceFlag", flag, RT_RACE_START},                   \
     {"RaceFinishFaderOpenCheck", finish, RT_RACE_LEAVE}, {"GrandprixEndMovie", gp_end, RT_RACE_LEAVE},      \
     {"GrandprixListup", gp_list, RT_RACE_LEAVE},                                                            \
     {"TitleMenuMain", title, RT_RACE_LEAVE | RT_RACE_TT_OFF | RT_RACE_TITLE},                               \
     {"VSCourseSelect", vs, RT_RACE_LEAVE | RT_RACE_TT_OFF},                                                 \
     {"MenuTimeAttackMain", tt, RT_RACE_LEAVE | RT_RACE_TT_ON},                                              \
     {"ReturnToTitleMenu", to_title, RT_RACE_LEAVE | RT_RACE_TT_OFF}, {"PartsSelectEx", parts, RT_RACE_LEAVE}, \
     {"ChatUIReady", chat, RT_RACE_CHAT}, {"ReadyFreeRun", free, RT_RACE_FREE_ARM}, {"IntoRace2", into, RT_RACE_INTO}}

static const RtVersion versions[] = {
    {
        .number = 100,
        .display = "1.0.0",
        .step_apart_slots = {0x326a5f8, 0x32a4bc8},
        .step_apart_fn = 0x22e8730,
        .output_lines = 1440,
        .nvn_ret = 0xcf3a60,
        .frame_update = 0x3a9e28,
        .frame_slot = 0x329fd50,
        .game_clock = 0x33e6ae8,
        .zstd_multiframe = 0x407e00,
        .zstd_stream = 0x6532b4,
        .rb_create = 0x233358,
        .rb_alloc_init = 0x8eb6b0,
        .rb_pool_new = 0x67aa40,
        .rb_pool_init = 0x8eb9dc,
        .expheap_create = 0xcf30c0,
        .random_ctor_lr = 0x922088,
        .param_load = 0x3cbf64,
        .random_ctor2_lr = 0x15585a8,
        .ui_text_lr = 0x169aeb4,
        .ui_renderer_vtable = 0x32d6300,   // 1.8.0's 36b1340: its destructor's twin (slot 2), the same member offsets
        .ui_canvas = 0x33d6be0,
        .ui_capture_v = {6, 7, 3},
        .fx_group_lr = 0x14e328,    // main+0x14df10's bl to main+0xd58f8, which copies the view in main+0xd60a0
        .fx_group_frame = 2,        // main+0x14df10's w3 in x27, saved by main+0xd58f8's prologue at [x29 + 0x18]
        .fx_group_word = 3,
        .fx_screen_group = 7,       // wi425j: the rainbow's pass; 2 and 12 are the world's effects
        .fx_view_alloc = 0x1672748,   // main+0xd60a0 calls both, with 1.8.0's arguments and registers
        .fx_view_bind = 0x16743b8,
        .fx_set_hook = 0x988,         // main+0xd5e80 loads it for main+0x164c9e0, one set's draw
        .render_sizes_next = 0xc10870,   // main+0xc0ff60's last call (its return object), at main+0xc10410
        .aspect_first_lr = 0x460d44,
        .fov_entry_x = 24,   // main+0x45fba4: fmul s8, s0, s13, entry in x24
        .fov_half_v = 13,
        .pane_matrix_fn = 0x168defc,   // 1.8.0's 17f89f0: its three callers, as there (#959)
        .fpcam_set_view = 0x2e1c60,    // called by the chase camera main+0x2dfb04 at 2e0a78 and 2e0a98
        .fpcam_kart_pos = 0x274,
        .fpcam_shake_fn = 0x497414,     // called by the blender main+0x495f00 at 496c20
        .fpcam_shake_clear = 0x7b2ff4,
        .fpcam_fade_fn = 0x527248,      // called by main+0x5268c0 at 526944
        .fpcam_fade_eyes = 0x928,
        .ui_focus_fn = 0xce8564,
        .players = 0x33d2548,          // 1.8.0's functions, found by their caller (main+0x79ec7c) and by the pages' slots
        .players_at = 0xb84,
        .players_set = {0x79f058, 0x79f76c, 0x79f980},
        .setting_view_slot = 0x3170e00,
        .setting_view_fn = 0xd4e00c,
        .parts_select_slot = 0x316cfa8,
        .parts_select_fn = 0x8560d0,
        .race_events = RACE_EVENTS(0x316e2a0, 0x3172538, 0x3177780, 0x316ac10, 0x316dfb0, 0x31697c0, 0x3169910,
                                   0x3174f08, 0x3176490, 0x316c268, 0x316f400, 0x316cf10, 0x3165fe0, 0x316e100, 0x316a578),
        .sdk_name_pool = 0xb74c26,
        .sdk_name_offsets = 0xb79b90,
        .sdk_pointers = 0xd95168,
        .sdk_last_index = 0x2b9,
        .inits = {{"main", 2866}, {"subsdk0", 4}, {"sdk", 86}},
    },
    {
        .number = 180,
        .display = "1.8.0",
        .step_apart_slots = {0x3645030, 0x367f958},
        .step_apart_fn = 0x2628390,
        .output_lines = 2160,
        .final_at_screen = 1,
        .nvn_ret = 0xdd07cc,
        .frame_update = 0x69cbb0,
        .frame_slot = 0x367aac0,
        .game_clock = 0x37c8438,
        .zstd_multiframe = 0xe2280,
        .zstd_stream = 0xdeca0,
        .rb_create = 0xb72c0,
        .rb_alloc_init = 0xeb1870,
        .rb_pool_new = 0x3e3550,
        .rb_pool_init = 0xeb1e60,
        .expheap_create = 0xbeb4e0,
        .random_ctor_lr = 0xbe9b78,
        .random_ctor2_lr = 0x16a0ef0,
        .ui_text_lr = 0x1805f20,
        .ui_renderer_vtable = 0x36b1340,
        .ui_canvas = 0x37b84b0,
        .ui_capture_v = {4, 3, 5},
        .fx_group_lr = 0x137f4c,    // main+0x137b40's (1.0.0's 14df10) bl to main+0x139570, which copies the view in
                                    // main+0x139aa0; its twin main+0x136f30 (return 13734c) draws the world's group 12
        .fx_group_frame = 1,        // the group as a mask (w4 = 1 << w3) in w22 of main+0x139570, saved by
        .fx_group_word = 6,         // main+0x139aa0's prologue at [x29 + 0x30]
        .fx_screen_group = 0x80,    // wi425l: 1 << 7, the rainbow's group as in 1.0.0
        .fx_view_alloc = 0x17dccc0,   // main+0x139aa0 calls both
        .fx_view_bind = 0x17dee40,
        .fx_set_hook = 0x988,         // main+0x17b5920, one set's draw, calls it with {set, view} when not null
        .aspect_first_lr = 0x8a6d8,   // 1.0.0's 460d44 (its fdiv at 8a6d4)
        .fov_entry_x = 20,            // main+0x894a4, 1.0.0's 45fba4: fmul s8, s0, s14, entry in x20
        .fov_half_v = 14,
        .display_store = 0x3723b4,    // str x12, [x9, #0x10]
        .display_set_fn = 0xde6060,
        .display_value_reg = 12,
        .display_base_reg = 9,
        .pane_matrix_fn = 0x17f89f0,
        .fpcam_set_view = 0x2f11b0,    // 1.0.0's 2e1c60; its chase camera 2eedf0 calls it at 2efc38 and 2efc54
        .fpcam_kart_pos = 0x280,
        .fpcam_shake_fn = 0x2937590,    // 1.0.0's 497414, called by the blender 4eb1c0 at 4ec4d0
        .fpcam_shake_clear = 0x7ce480,
        .fpcam_fade_fn = 0x124860,      // 1.0.0's 527248, called at 124428
        .fpcam_fade_eyes = 0x9e8,
        .pointer_pad_fn = 0x293eba0,    // called at 293e670 (its frame) and 402254 (the same, inlined in 401cc0)
        .ui_focus_fn = 0x7fd810,
        .param_load = 0x5cf370,        // 1.0.0's 3cbf64
        .path_score = 0x2155ef0,
        .path_lists = 0x37c9a30,       // RELATIVE at main+0x36ce848, which main+0x964b60 loads
        .curves = {0x303680, 0x300b10, 0x3021b0},
        .sin_table = 0x2d6d380,
        .atan_table = 0x2d6e390,
        .camera_service = 0x378ecb8,   // RELATIVE at main+0x36f4148; 9 functions load it
        .haze_map_slot = 0x3599530,    // the twins of 1.9.0's below: the same code, class, slot and mask offsets
        .haze_map_fn = 0x2f5060,
        .scene_blocks = 0x36cf058,     // GOT entry, loaded at main+0x13a454
        .scene_ready = 0x4ac,          // main+0x313320 sets the bits, main+0x10e860 moves them to 0x4a8
        .scene_ready_last = 0x4a8,
        .scene_fill_slot = 0x355b390,
        .scene_fill_fn = 0x313320,
        .lod_prepare_slot = 0x359fd50,  // the twin of 1.9.0's below: the same code and slot (main+0xe669b0 sets the vtable)
        .lod_prepare_fn = 0x230c20,
        .players = 0x37b3858,
        .players_at = 0xba4,           // the page's rows write there (main+0x242f680) and read there (main+0x242f310)
        .players_set = {0x8ff170, 0x8feab0, 0x8ffd50},
        .setting_view_slot = 0x3542bd8,
        .setting_view_fn = 0x9a1d60,
        .parts_select_slot = 0x353dfa8,
        .parts_select_fn = 0xa8ea50,
        .finish_vtables = {0x36012e0, 0x36014e0, 0x36016c8, 0x3601908},
        .finished_fn = {0x23b5660, 0x23b5660, 0x5c1e20, 0x5c1e20},
        .item_draw_fn = 0xa7cf90,
        .item_give_fn = 0xa7e140,
        .race_object = 0x37c9a30,
        .race_totals = 0x37cfbc8,      // main+0xded5a0 writes 26, 4 and 24 there at start
        .racers_fn = 0xd92dc0,
        .cup_kind_fn = 0x554d60,
        .race_events = RACE_EVENTS(0x353f5c0, 0x35448c0, 0x354a5d8, 0x353b3a0, 0x353f180, 0x3539c68, 0x3539db8,
                                   0x3547698, 0x35492e8, 0x353ce78, 0x35409c8, 0x353df10, 0x3534d90, 0x353f420, 0x353aa58),
        .sdk_name_pool = 0xc26452,
        .sdk_name_offsets = 0xc2b870,
        .sdk_pointers = 0xe45aa8,
        .sdk_last_index = 0x2da,
        .inits = {{"main", 2960}, {"subsdk0", 0}, {"subsdk1", 4}, {"sdk", 88}},
    },
    {
        // 1.9.0 (02/12/2026): only main differs from 1.8.0 (sdk, subsdk0 and subsdk1 are byte-identical, so the sdk
        // rows are 1.8.0's). Each main address is the 1.8.0 one's twin, matched by the code around it (the functions
        // moved, their code is the same; recomp/patches-mkw-190.txt says how) and checked by the same features as
        // above: "shadow_map_depth", "agl::utl::DynamicTextureAllocator(DL)" and "RootHeap" name the same functions
        // at the same offsets; game_clock is the u32 the frame update adds [+0x214] to (main+0x1b2b70); frame_slot and
        // the race events are the RELATIVE slots holding the twins of 1.8.0's (each AIGlobalSeq* name getter returns
        // the same string); camera_service is the RELATIVE at main+0x3727108 that the twins of its loaders read.
        .number = 190,
        .display = "1.9.0",
        .step_apart_slots = {0x3677f28, 0x36b27e0},
        .step_apart_fn = 0x2658f30,
        .output_lines = 2160,
        .final_at_screen = 1,
        .nvn_ret = 0xf141cc,
        .frame_update = 0x1b29f0,
        .frame_slot = 0x36ad948,
        .game_clock = 0x37f9b98,
        .zstd_multiframe = 0xf340,
        .zstd_stream = 0xbc90,
        .rb_create = 0x100100,
        .rb_alloc_init = 0xed8480,
        .rb_pool_new = 0x38c720,
        .rb_pool_init = 0xed8a70,
        .expheap_create = 0xcf7210,
        .random_ctor_lr = 0xcf4b08,
        .random_ctor2_lr = 0x16e23f0,
        .ui_text_lr = 0x1847420,
        .ui_renderer_vtable = 0x36e42e0,   // 1.8.0's 36b1340: the same five slots' twins
        .ui_canvas = 0x37e9c10,
        .ui_capture_v = {4, 3, 5},
        .fx_group_lr = 0x1c5f7c,    // 1.8.0's 137f4c: bl main+0x16e3d0 (1.8.0's 139570), the view copy in main+0x16e900
        .fx_group_frame = 1,
        .fx_group_word = 6,
        .fx_screen_group = 0x80,
        .fx_view_alloc = 0x181e1c0,   // main+0x16e900 calls both; the code around is 1.8.0's word for word
        .fx_view_bind = 0x1820340,
        .fx_set_hook = 0x988,         // main+0x16e200 loads it for main+0x17f6e20, 1.8.0's 17b5920
        .aspect_first_lr = 0x7c928,
        .fov_entry_x = 20,          // main+0x7b6f4, the same block as 1.8.0's 894a4
        .fov_half_v = 14,
        .display_store = 0x43dce4,
        .display_set_fn = 0xe85b20,
        .display_value_reg = 12,
        .display_base_reg = 9,
        .pane_matrix_fn = 0x1839ef0,
        .fpcam_set_view = 0x321090,    // 1.8.0's 2f11b0; its chase camera 31ed70 calls it at 31fbbc and 31fbd8
        .fpcam_kart_pos = 0x280,
        .fpcam_shake_fn = 0x2968ed0,    // 1.8.0's 2937590, called by the blender 4cdc20 at 4cef30
        .fpcam_shake_clear = 0x7d9640,
        .fpcam_fade_fn = 0xa1c00,       // 1.8.0's 124860, called at a17d8
        .fpcam_fade_eyes = 0x9e8,
        .pointer_pad_fn = 0x29705e0,    // 1.8.0's 293eba0; called at 29700b0 and 3af584
        .ui_focus_fn = 0x7e7820,
        .param_load = 0x2f6860,        // 1.0.0's 3cbf64
        .path_score = 0x2183410,       // 1.8.0's 2155ef0
        .path_lists = 0x37fb190,       // RELATIVE at main+0x3701830, which main+0x9f3c00 loads
        .curves = {0x513500, 0x5109b0, 0x512050},   // 1.8.0's 303680, 300b10, 3021b0
        .sin_table = 0x2d9f900,        // the RELATIVEs at main+0x37012c0 and main+0x3714f80; 1.8.0's bytes
        .atan_table = 0x2da0910,
        .camera_service = 0x37becf8,
        .haze_map_slot = 0x35cbae8,     // +0x50 of its class's vtable, called at main+0x1b3aa4
        .haze_map_fn = 0x324f40,
        .scene_blocks = 0x3702040,      // GOT entry: main+0x16f290 reads the mask through it before it binds a block
        .scene_ready = 0x4ac,           // main+0x33b440 sets the bits, main+0xb3640 moves them to 0x4a8 and clears them
        .scene_ready_last = 0x4a8,
        .scene_fill_slot = 0x358d950,   // +0x48 of its class's vtable (main+0x358d908)
        .scene_fill_fn = 0x33b440,
        .lod_prepare_slot = 0x35d2308,  // +0x58 of its class's vtable (main+0xe92510 sets it)
        .lod_prepare_fn = 0x22d4c0,
        .players = 0x37e4f70,
        .players_at = 0xbb4,           // 1.8.0's 0xba4; the setters and the page's functions are the same code
        .players_set = {0xdadf00, 0xdad840, 0xdaeae0},
        .setting_view_slot = 0x3574d88,
        .setting_view_fn = 0x9537b0,
        .parts_select_slot = 0x356ffd0,
        .parts_select_fn = 0xb35310,
        .finish_vtables = {0x3633990, 0x3633b90, 0x3633d78, 0x3633fb8},   // set in main+0xbb76f0, 0xbb7210, 0xbb7120
        .finished_fn = {0x23e3820, 0x23e3820, 0x23e76a0, 0x23e76a0},
        .item_draw_fn = 0xae83a0,
        .item_give_fn = 0xaeb390,
        .race_object = 0x37fb190,
        .race_totals = 0x3801328,      // main+0x9e3210
        .racers_fn = 0xcd3110,
        .cup_kind_fn = 0x544d80,
        .race_events = RACE_EVENTS(0x35715e8, 0x3576a70, 0x357c788, 0x356d3c8, 0x35711a8, 0x356bc90, 0x356bde0,
                                   0x3579848, 0x357b498, 0x356eea0, 0x3572b70, 0x356ff38, 0x3566db8, 0x3571448, 0x356ca80),
        .sdk_name_pool = 0xc26452,
        .sdk_name_offsets = 0xc2b870,
        .sdk_pointers = 0xe45aa8,
        .sdk_last_index = 0x2da,
        .inits = {{"main", 2965}, {"subsdk0", 0}, {"subsdk1", 4}, {"sdk", 88}},
    },
};

const RtVersion *rt_version(void) {
    static const RtVersion *cur;
    if (cur) return cur;
    int v = rt_game()->version;
    for (size_t i = 0; i < sizeof versions / sizeof *versions; i++)
        if (versions[i].number == v) return cur = &versions[i];
    rt_fatal("version: the game code is for game version %d, which this runtime has no addresses for", v);
}

uint64_t rt_main_addr(uint64_t off) {
    if (!off) return 0;
    for (int i = 0; i < ldr_count(); i++)
        if (!strcmp(ldr_module(i)->name, "main")) return ldr_module(i)->base + off;
    rt_fatal("version: main is not loaded");
}
