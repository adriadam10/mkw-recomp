// The automatic convergence of stereoscopic 3D (vk_stereo_auto.c), apart from Vulkan so that a test can compile it alone.
#pragma once
#include <stdint.h>

#include "vk_stereo_cam.h"

// How much of a view's picture lies at which distance (st_depth.comp): bin i starts at 2^(i / 8 - 2) world units, the
// last one is the sky's.
enum { ST_BINS = 128 };

typedef struct {
    float v[4][4], p00;   // the camera of the frame before
    float conv, goal;     // log2 of the distance at the screen's plane, and of where it is going
    float fill, fill_goal;   // st_auto_fill, and where it is going
    float ease;           // how much of the depth is shown: less from a cut until its scene has been measured
    uint64_t cut;         // the frame of the last cut
    int seen, waiting;    // waiting: nothing measured since the cut
} StAuto;

// The distance to put at the screen's plane, from a picture's counts; 0: nothing in it.
float st_auto_distance(const uint32_t bin[ST_BINS]);
// How much deeper than an open one the picture may be drawn, 1 to 2, because nothing in it is far away: st_rig's fill.
float st_auto_fill(const uint32_t bin[ST_BINS], float plane);
// The view's camera in this frame, dt seconds after the last one, and the newest counts with the frame they are of (NULL:
// none). wide: the convergence that is set by hand, used until something is measured. Returns the convergence (st_rig's
// plane); a->ease is how much of the depth to show, a->fill the share st_auto_fill found.
float st_auto_step(StAuto *a, const StCam *c, uint64_t frame, float dt, const uint32_t *bin, uint64_t bin_frame, float wide);

// How the two eyes stand: what is d away lies far_ (1 - conv / d) of the picture's width apart in them (st_eye). So far_
// scales all of it, and the depth between two things grows with far_ * conv.
typedef struct { float far_, conv; } StRig;
// strength: the far distance's parallax at a depth of 1. depth: how much of the course's depth is shown next to that of
// what is near: at 1 the screen's plane is `plane`, the kart's distance in a race; at 2 everything has twice the depth
// between it, a quarter of what that adds coming out of the screen and the rest going in; at 0 the picture is flat. fill:
// times the parallax. most: no more parallax than this.
StRig st_rig(float strength, float depth, float plane, float fill, float most);
