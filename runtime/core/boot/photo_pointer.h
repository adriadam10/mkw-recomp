// The photo mode's pointer moved by the PC's mouse (photo_pointer.c, MKW_MOUSE_POINTER)
#pragma once
#include <stdint.h>

void photo_pointer_move(uint8_t *obj, float dx, float dy);   // the game's pointer object by dx, dy mouse counts (y down)
void photo_pointer_host(uint64_t patch_page);                // register the set pointer host function (patches.c)
