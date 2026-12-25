// Stereoscopic 3D: where the two eyes' pictures go in the window (MKW_STEREO; the pictures: gfx/vk/exec/vk_stereo.h).
// No GPU work here: gfx_present.c places the picture, the menu and the mouse by it.
#pragma once

enum { EYES_ONE, EYES_SBS, EYES_SBS_FULL, EYES_OU, EYES_OU_FULL, EYES_WEAVE };   // as MKW_STEREO's values (VK_ST_*)

typedef struct {
    int n;            // 1: a plain picture, 2: one per eye
    int vw, vh;       // the window an eye sees: the picture is fitted into it and the menu laid out in it
    int tw, th;       // the image drawn into: the window's own, or with EYES_WEAVE one of both eyes side by side
    int area[2][4];   // where that window goes in the image, x y w h: the left eye's, the right eye's
} GfxEyes;

// The layout of a w x h window; swap: the left eye's picture in the right eye's place (MKW_STEREO_SWAP).
void gfx_eyes_layout(int mode, int w, int h, int swap, GfxEyes *e);
void gfx_eyes_rect(const GfxEyes *e, int eye, const int in[4], int out[4]);   // of the eye's window -> of the image
// A point of the window, 0..1 both ways, as the eye's window has it: the two halves of a side-by-side picture are
// the same place to the player
void gfx_eyes_point(int mode, float *x, float *y);
