// The camera arithmetic of stereoscopic 3D (vk_stereo_cam.c), apart from Vulkan so that a test can compile it alone.
#pragma once
#include <stdint.h>

// One camera of the game as its constant block holds it: 4x4 matrices by rows for column vectors, clip x to the right,
// view space looking down -z. [0]: this frame's, [1]: the last frame's.
typedef struct {
    struct { float v[4][4], vp[4][4], p[4][4], iv[4][4]; } m[2];
    float shadow[4][4];   // the fourth row of each shadow cascade's world matrix
    float near_, far_;
} StCam;
enum { ST_CAM_ROWS = 58, ST_CAM_BYTES = 0x980 };
int st_cam_read(const float *rows, StCam *c);   // from the block's first ST_CAM_ROWS vec4; 0: not a perspective camera

// An eye sits d (world units, to the right) from the game's camera along its x axis, and its picture is shifted so that
// a point conv away lands where the game's camera has it: clip x' = x - p00 d + k w, k = p00 d / conv. k is also where
// a point far away goes, in half picture widths.
typedef struct { float d, k; } StEye;
// eye 1 left, 2 right. parallax: how far apart the two eyes' pictures of the far distance are, as a share of the width.
StEye st_eye(const StCam *c, int eye, float parallax, float conv);

// The rows that hold a camera's numbers in the uniform blocks, and what each eye adds to them.
enum { ST_PATS = 320 };
typedef struct { float v[4], tol[4], add[2][4]; uint8_t mask, kind, cam, prev; } StPat;
typedef struct {
    StPat p[ST_PATS];
    int n, ncam;
    struct { StEye e[2]; float p02, p11, offy; } cam[8];
    uint8_t key[1 << 16];   // by the upper half of a float's bits: which of a row's four numbers a pattern may start with
} StPats;
void st_pats_reset(StPats *t);
void st_pats_add(StPats *t, const StCam *c, const StEye e[2]);
// Every row of the n bytes at b (16-byte rows) that a pattern matches: hit gets its index and what each eye adds to it.
// pos: the row is the camera's position alone, which simulations read as well (what is near the camera).
typedef void StHit(void *ctx, uint32_t row, const float add[2][4], int pos);
int st_scan(const StPats *t, const uint8_t *b, uint64_t n, StHit *hit, void *ctx);   // rows found
// eye: a camera's constant block as eye e reads it. The eye's position alone goes back towards the camera's, until the eyes
// are no further apart than where the far distance has the parallax `most` (vk_st_mirrors).
void st_mirror_eye(const StCam *c, StEye e, float most, float *eye);
// The boxes drawn onto the scene's depth (the soft shadows under karts and items): records of ST_BOX_BYTES, each with the
// matrix from the box to camera c's clip space, that matrix's inverse and 8 more numbers. hit gets the rows that change.
enum { ST_BOX_BYTES = 160 };
int st_boxes(const StCam *c, const StEye e[2], const uint8_t *b, uint64_t n, StHit *hit, void *ctx);   // boxes found
