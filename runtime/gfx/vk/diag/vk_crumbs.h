// What a GPU breadcrumb (vk_crumbs.c) is, for the timer that puts a clock on each one (vk_passtime.c). The rest of the
// back end makes marks through vk.h's vk_crumb_* calls; the calls below are vk_crumbs.c's alone.
#pragma once

#include <stdint.h>

#include "vk.h"

typedef struct {
    uint32_t id;
    uint32_t past;        // marks made when its end was recorded: a pass ends after the marks of its draws
    uint64_t timed;       // vk_pt_begin's answer
    VkCommandBuffer cb;
    uint8_t kind, ncolor;
    uint8_t marked;       // its start is in the marker words or the checkpoints: its end goes there too
    uint64_t frame;
    uint32_t w, h, d;   // pass: render area and layers; dispatch: groups (0 indirect); upload: w its batch number
    VkFormat color[8], depth;
    const char *what;   // VK_CRUMB_OP
    uint8_t key[2][32], has_fs;   // VK_CRUMB_DRAW: the program's vertex and fragment keys
    uint64_t ind, ind_count;      // VK_CRUMB_DRAW, indirect: guest addresses of the arguments and of the count (0 none)
} Mark;

int vk_pt_init(void);       // 1 when a setting asked for the timer and it runs
void vk_pt_release(void);   // before the device goes
// The start of m, on the thread that records it: a number for m->timed, 0 when it gets no time of its own.
uint64_t vk_pt_begin(VkCommandBuffer cb, const Mark *m);
void vk_pt_end(VkCommandBuffer cb, const Mark *m);   // its end; m is complete by now
// A draw of the open pass, fs NULL for none, vs too for one replayed whole (MKW_REUSE), whose programs nobody looks up.
void vk_pt_draw(VkCommandBuffer cb, const uint8_t *vs, const uint8_t *fs);
