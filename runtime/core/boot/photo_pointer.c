// The photo mode's pointer (stickers, 1.8.0 and 1.9.0) moved by the PC's mouse (MKW_MOUSE_POINTER, on by default).
//
// The game has one pointer object for the pad, the touch screen and the Joy-Con 2 used as a mouse, and picks which one
// moves it each frame (1.9.0 main+0x2970100). The Joy-Con 2 path needs a Joy-Con style controller, which would change
// every button icon, so the PC's mouse goes in where the pad moves the pointer (1.9.0 main+0x29705e0: the d-pad 7 and
// the sticks up to 20 units a frame, then the clamp to the picture): both calls of it go through host_photo_pointer (set
// pointer, recomp/patches-mkw-180.txt and -190.txt), which adds the mouse's motion first. While the game keeps asking,
// the mouse camera takes no motion, the left button is A and the right one what the left one was (input.c
// input_pointer_motion, pointer_buttons).
//
// The object: +0x14d9 no pad input this frame, +0x14e8 and +0x14ec the pointer (x right, y up, 0 at the middle), +0x14fc
// and +0x1500 half the picture's width and height in the same units (int).
#include <stdint.h>

#include "cfg.h"
#include "host.h"
#include "input.h"
#include "photo_pointer.h"
#include "version.h"

#define POINTER_HOST 0xc80   // patch page offset of host_photo_pointer (set pointer)
#define POINTER_IDLE 0x14d9
#define POINTER_X 0x14e8
#define POINTER_Y 0x14ec
#define POINTER_HALF_W 0x14fc
#define COUNTS_ACROSS 1920.0f   // mouse counts (window points at the OS's speed) that cross the picture at sensitivity 1

void photo_pointer_move(uint8_t *obj, float dx, float dy) {
    float unit = 2 * (float)*(const int32_t *)(obj + POINTER_HALF_W) / COUNTS_ACROSS;
    *(float *)(obj + POINTER_X) += dx * unit;
    *(float *)(obj + POINTER_Y) -= dy * unit;   // the mouse's y grows downwards
    obj[POINTER_IDLE] = 0;
}

static void host_photo_pointer(Cpu *c) {
    uint64_t obj = c->x[0];
    float dx, dy;
    if (cfg_int("MKW_MOUSE_POINTER") && input_pointer_motion(&dx, &dy) && mem_guest_readable(obj + POINTER_IDLE, 0x30)) {
        photo_pointer_move((uint8_t *)(uintptr_t)obj, dx, dy);
        mem_mark(obj + POINTER_IDLE, 0x30);
        static int said;
        if (!said++) rt_log("input: the mouse moves the photo mode's pointer (MKW_MOUSE_POINTER)");
    }
    rt_call(c, rt_main_addr(rt_version()->pointer_pad_fn), 1, obj);
}

void photo_pointer_host(uint64_t patch_page) {
    if (rt_version()->pointer_pad_fn) rt_register_host(patch_page + POINTER_HOST, host_photo_pointer);
}
