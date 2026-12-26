// First-person race camera (fpcam.c, MKW_FPCAM, #1133)
#pragma once
#include <stdint.h>

// Where the eye goes in the kart's frame: metres above and ahead of the kart's position, and the look's pitch in
// degrees (negative: down, so the wheel and the kart's front are in view)
typedef struct { float up, ahead, pitch; } FpcamSeat;

// The view packet {eye, at, up} (floats 0-8) of the chase camera made from the driver's seat: rot is the kart's 3x3
// rotation (column-major: right, up, forward), pos its position. The game's look-back view (eye ahead of the kart)
// looks backwards from the seat.
void fpcam_packet(const float rot[9], const float pos[3], const FpcamSeat *seat, float pk[9]);
int fpcam_on(void);                      // MKW_FPCAM is on (live)
// What is nearer than this to the eye is not drawn (metres, MKW_FPCAM_NEAR) while the race is seen from the seat: the driver's
// own head is around it. 0: the game's own camera
float fpcam_near(void);
void fpcam_host(uint64_t patch_page);    // register the set fpcam host function (patches.c)
