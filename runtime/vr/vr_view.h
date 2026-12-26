// The head's place in the game's world (vr_view.c), apart from OpenXR so that a test can compile it alone.
#pragma once
#include <stdint.h>

// A pose as OpenXR gives it: metres and a unit quaternion x y z w; x to the right, y up, looking down -z
typedef struct { float pos[3], rot[4]; } VrPose;

// The game's view {eye, at, up} (as its view setter takes it, fpcam.c) as the head at `head` sees it: from the game's eye moved
// by the head's place times `scale` (the world's units in a metre), along the head's own look. Forward is where the game's
// view goes on the level: its tilt and roll are left out, for the horizon has to stay where the player's own is.
void vr_view_packet(const VrPose *head, float scale, float pk[9]);
// The half angles of view (tangents, to the right and up) that cover both eyes' fields, each {left, right, up, down} in
// radians, left and down negative: the picture is drawn once as wide as the widest side asks, the same way for each eye.
void vr_view_cover(const float fov[2][4], float *half_w, float *half_h);

// The lines the game draws for a headset that asks for `want` lines per eye: the most of the Resolution setting's that are not
// more (each eye's picture covers both eyes' fields, so it is already wider than the headset's own). 0: it asks for none
int vr_view_lines(uint32_t want);

// Which of the views the head gave the game a picture was drawn with, told by its camera: the game may simulate a frame before
// it presents the last one, so its number when the head is asked for is not always the number its picture has.
typedef struct {
    uint64_t at;         // the order they were given in, from 1; 0: none
    float eye[2][3], look[2][3];   // the chase camera asks twice a frame (its smoothed eye, its view); look: unit length
    int n;               // how many of the two it asked
} VrGiven;
void vr_view_given(VrGiven *g, const float pk[9]);   // one more view, a packet as vr_view_packet leaves it
// World units (and radians) between a view and the camera drawn with it, at most. The game draws with the view it was given to
// the last digit, or with another camera (0.2 off at the nearest, where it moves from one to the other; 1.8.0, 26/12/2026)
#define VR_GIVEN_OFF 0.02f
// The closest of the n to a camera at eye looking along look (unit length), the latest of equal ones; -1: none is. off: how far
int vr_view_drawn(const VrGiven *g, int n, const float eye[3], const float look[3], float *off);

// Between the flat screen and the view around the player the headset is dark for VR_DARK_NS, for the one not to jump into the
// other before the player's eyes. kind: what there is to show, 1 or 2, 0 nothing. 1: show it now
#define VR_DARK_NS 250000000ull
typedef struct { int kind; uint64_t since; } VrDark;
int vr_view_shows(VrDark *d, int kind, uint64_t now_ns);
