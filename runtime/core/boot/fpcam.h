// First-person race camera (fpcam.c, MKW_FPCAM, #1133)
#pragma once
#include <stdint.h>

// The view packet {eye, at, up} (floats 0-8) of the chase camera made from the driver's seat: rot is the kart's 3x3
// rotation (column-major: right, up, forward), pos its position. The game's look-back view (eye ahead of the kart)
// looks backwards from the seat.
void fpcam_packet(const float rot[9], const float pos[3], float pk[9]);
int fpcam_on(void);                      // MKW_FPCAM is on (live)
void fpcam_host(uint64_t patch_page);    // register the set fpcam host function (patches.c)
