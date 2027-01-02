// The fixed addresses of each game version the port knows: one row per executable, chosen by RtGame.version (the
// number recomp/versions.py gives the dump the game code was generated from). Every guest address the runtime reads
// or calls by number lives here, so a new version is one more row and the code that uses them stays the same.
// A field at 0 is not known for that version: the feature that needs it is off, with a log line, never a guess.
#pragma once
#include <stdint.h>

#include "gamelib.h"

typedef struct { const char *name; uint64_t entries; } RtInitCount;

// A sequence node class whose start tells race_scene.c where the game is: its name getter's vtable slot (main offset,
// build/seq_nodes*.tsv) and what its start means; RT_RACE_TT_* over it: time trial begins or ends there (MKW_LOGIC_HZ
// back to 60, game.c); RT_RACE_TITLE: the title menu, whose next node of these is IntoRace2 only in free roam
enum { RT_RACE_ARM = 1, RT_RACE_START, RT_RACE_LEAVE, RT_RACE_FREE_ARM, RT_RACE_CHAT, RT_RACE_INTO, RT_RACE_ROLE = 0xf };
enum { RT_RACE_TT_ON = 0x10, RT_RACE_TT_OFF = 0x20, RT_RACE_TITLE = 0x40 };
typedef struct { const char *name; uint64_t name_slot; int role; } RtRaceEvent;
#define RT_RACE_EVENTS 16
#define RT_FINISH_SLOTS 4
#define RT_RACE_HOST 0xe00   // patch page offset of race_scene.c's first host function, one every 0x10 (patches.c)

typedef struct {
    int number;                // RtGame.version: 100, 180, 190
    const char *display;       // as the game shows it (nn::oe::GetDisplayVersion): "1.0.0"
    int output_lines;          // the output height GraphicsSystem fixes in code at 16:9 (set output): 1440, 2160
    int final_at_screen;       // 1: the last pass draws the picture at the screen render's size into the window
                               // texture's corner and the window crop says that size (1.8.0: 2560x1440 in a 3840x2160
                               // output, the console's display scales the crop); 0: scaled to the whole output (1.0.0)
    // main offsets
    uint64_t nvn_ret;          // return address of the first nvnBootstrapLoader call (boot.c checkpoint)
    uint64_t frame_update;     // the frame object's per-frame virtual (game.c, MKW_FPS)
    uint64_t frame_slot;       // its vtable slot (main's data segment, writable)
    uint64_t game_clock;       // u32, += the present interval every frame
    uint64_t zstd_multiframe;  // ZSTD_decompressMultiFrame (ov_zstd.c, patch set zstd)
    uint64_t zstd_stream;      // the loads' stream function (stream, src, size, ddict)
    uint64_t rb_create;        // gsys RenderBuffer creation (patches.c, set shadow)
    uint64_t rb_alloc_init;    // render-buffer allocator setup
    uint64_t rb_pool_new;      // operator new(size, heap, alignment), as the allocator calls it
    uint64_t rb_pool_init;     // one pool of that allocator
    uint64_t expheap_create;   // pead::ExpHeap::create(void *start, size_t size, const char **name, int lock, 0)
    uint64_t random_ctor_lr;   // sead::Random::Random, after its GetSystemTick call (set seed)
    uint64_t random_ctor2_lr;  // another Random constructor, the same
    uint64_t ui_text_lr;       // return address of the 2D text setup's projection getter call (set aspect)
    uint64_t ui_renderer_vtable; // DrawInfo embedded in the UI renderer; its rendering layer supplies the viewport
    uint64_t ui_canvas;        // the 2D's canvas {float w, h} as ScissorPane's draw reads it (set uiproj); 0 x 0: the layout's
    uint8_t ui_capture_v[3];   // at host_ui_capture's site, the v registers of the view's width and height and the 0.5
    uint64_t fx_group_lr;      // the effect group draw's return from its call to the view copy's caller (set aspect,
                               // issue #425); 0: the screen effects keep the widened view
    uint8_t fx_group_frame;    // the frame record holding the draw group: 1 the view copy's, 2 its caller's
    uint8_t fx_group_word;     // the group's 8-byte word in that frame record (x29-relative)
    uint64_t fx_screen_group;  // the screen effects' value there (Knockout Tour's checkpoint rainbow)
    uint64_t fx_view_alloc, fx_view_bind;   // nn::vfx2's allocator of a frame's uniform memory (context, &out, size) and
                               // its bind (command buffer, slot, stage, &buffer, size), as the view copy calls them; 0:
                               // one view for the whole group, the world's effects in it widened too (issue #718)
    uint16_t fx_set_hook;      // nn::vfx2::System's field with the callback before each emitter set's draw
    uint64_t ui_focus_fn;      // a menu button taking the cursor (seqwatch.c, MKW_UI_FOCUS)
    uint64_t path_score, path_lists;   // the score of a segment against the course's paths, and the global holding the
                                       // object with their list (path_score.c, set paths; none in 1.0.0)
    uint64_t param_load;       // the load of a parameter file, waited for (missing_params.c, set missparam)
    uint64_t curves[3];              // the thinning of a recorded curve of rotations, values and points (curve_thin.c, set
    uint64_t sin_table, atan_table;  // curves), and the first one's two tables; none in 1.0.0
    uint64_t camera_service;   // the global holding the camera service object (patches.c, set camera; 1.8.0)
    uint64_t aspect_first_lr;  // return of the camera aspect's first fdiv (set aspect): its projection stays 16:9 when
                               // tall; 0: tall Window is not offered (set vertplus)
    uint8_t fov_entry_x, fov_half_v;   // at set vertplus's site: the x register of the camera entry being written and
                                       // the v register of the replaced fmul's second operand
    // set display (1.8.0): the display's requested size (w | h << 32 at [display + 0x10 + 8 * slot]), which the render
    // targets and the window crop follow: its store in the per-mode update (value and base registers) and its setter
    // (display, const size *, slot); 0 where the version has none (1.0.0 scales its picture to the whole output)
    uint64_t display_store, display_set_fn;
    uint8_t display_value_reg, display_base_reg;
    uint64_t render_sizes_next;   // set rendersize (1.0.0): the call its hook replaces, the graphics settings' last
    uint64_t pane_matrix_fn;   // nn::ui2d's pane global-matrix builder (pane, draw info) (set aspect, host_pane_matrix);
                               // 0: its callers are not in the version's table
    // set fpcam (core/boot/fpcam.c, MKW_FPCAM): the camera manager's view setter (manager, player, &mode, {eye, at,
    // up}) the chase camera calls, and the kart's position in the kart object (its rotation is at +8 in all three);
    // 0: no first-person camera
    uint64_t fpcam_set_view;
    uint16_t fpcam_kart_pos;
    // the camera blender's shakes (x0, x1): the function that adds them and the one that clears them
    uint64_t fpcam_shake_fn, fpcam_shake_clear;
    uint64_t fpcam_fade_fn;     // fades out the racer a view's camera goes into (its manager)
    uint16_t fpcam_fade_eyes;   // where that manager keeps the number of eyes, and at +8 their array
    // set pointer (core/boot/photo_pointer.c, MKW_MOUSE_POINTER): what moves the photo mode's pointer by the pad
    // (pointer object); 0: the version has no such pointer (1.0.0)
    uint64_t pointer_pad_fn;
    // scene_order.c: the vtable slot of the haze density map's draw and the method in it; the global holding the object
    // with the views' scene blocks, and in it the mask of the blocks ready this frame and last frame's; 0: no wait. And
    // the slot and the method that fills a view's block (0: a wait ends at the mask's bit)
    uint64_t haze_map_slot, haze_map_fn, scene_blocks, scene_fill_slot, scene_fill_fn;
    uint16_t scene_ready, scene_ready_last;
    // lod_distance.c: the vtable slot of the levels of detail's preparation, once a frame, and the method in it; 0: the
    // detail distance is only what the RomFS overlay says at start
    uint64_t lod_prepare_slot, lod_prepare_fn;
    // draw_steps.c: the two 3D layer classes' vtable slots of the question whether a step is recorded beside the others,
    // and the method in them
    uint64_t step_apart_slots[2], step_apart_fn;
    // core/hacks/keep_players.c (MKW_KEEP_PLAYERS): the global holding the object with the local players' settings, the
    // offset in it of their 8 bytes each, the setters (value, &player) of Smart Steering, Auto-Accelerate and Tilt
    // Controls, and the message handlers of the two node classes with the page (vtable slot, method); 0: none
    uint64_t players;
    uint16_t players_at;
    uint64_t players_set[3];
    uint64_t setting_view_slot, setting_view_fn, parts_select_slot, parts_select_fn;
    // core/hacks/race.c: the vtables of the racers' finish strategies (two of the knockout, two of laps), the method each
    // has in slot 25, the draw of a box's item, what starts its roulette, and the pointer to the race's object (its laps
    // at +0x128); 0: none of those hacks. The racers: the pointer to the game's totals (+8 the racers, 24), what chooses
    // who takes part in a race, and what says whether a cup id is of the knockout; the rules are in the object `players`
    uint64_t finish_vtables[RT_FINISH_SLOTS], finished_fn[RT_FINISH_SLOTS];
    uint64_t item_draw_fn, item_give_fn, race_object;
    uint64_t race_totals, racers_fn, cup_kind_fn;
    RtRaceEvent race_events[RT_RACE_EVENTS];   // race_scene.c; none: 20 and 15 fps apply everywhere
    // sdk offsets: the NVN2 driver's proc table (tools/gpu/nvn2_procs.py TABLES, the same rows)
    uint64_t sdk_name_pool, sdk_name_offsets, sdk_pointers;
    int sdk_last_index;
    // DT_INIT_ARRAYSZ / 8 of each module, in load order (boot.c): a different count is a different build
    RtInitCount inits[RT_MAX_MODULES];
} RtVersion;

const RtVersion *rt_version(void);                 // the row of the game code in use; fatal for a version not listed
uint64_t rt_main_addr(uint64_t main_offset);       // main's base + offset, 0 for an offset of 0
