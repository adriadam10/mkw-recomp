// The head's place in the game's world (vr_view.c), apart from OpenXR so that a test can compile it alone.
#pragma once

// A pose as OpenXR gives it: metres and a unit quaternion x y z w; x to the right, y up, looking down -z
typedef struct { float pos[3], rot[4]; } VrPose;

// The game's view {eye, at, up} (as its view setter takes it, fpcam.c) as the head at `head` sees it: from the game's eye moved
// by the head's place times `scale` (the world's units in a metre), along the head's own look. Forward is where the game's
// view goes on the level: its tilt and roll are left out, for the horizon has to stay where the player's own is.
void vr_view_packet(const VrPose *head, float scale, float pk[9]);
// The half angles of view (tangents, to the right and up) that cover both eyes' fields, each {left, right, up, down} in
// radians, left and down negative: the picture is drawn once as wide as the widest side asks, the same way for each eye.
void vr_view_cover(const float fov[2][4], float *half_w, float *half_h);
