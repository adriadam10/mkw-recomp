// The layouts of a stereoscopic picture (gfx_eyes.h): side by side and over-under, each squeezed to half the window as
// 3D displays take them (the display stretches every half back over its whole surface) or with each eye's picture in its own
// shape (full: a window twice as wide or high as the picture), and the two pictures a lenticular display weaves.
#include "gfx_eyes.h"

#include <math.h>

void gfx_eyes_layout(int mode, int w, int h, int swap, GfxEyes *e) {
    *e = (GfxEyes){1, w, h, w, h, {{0, 0, w, h}, {0, 0, w, h}}};
    int hw = w / 2, hh = h / 2;
    switch (mode) {
    case EYES_SBS: case EYES_SBS_FULL:
        if (hw < 1) return;
        e->n = 2;
        if (mode == EYES_SBS_FULL) e->vw = hw;
        e->area[0][2] = e->area[1][2] = hw, e->area[1][0] = w - hw;
        break;
    case EYES_OU: case EYES_OU_FULL:
        if (hh < 1) return;
        e->n = 2;
        if (mode == EYES_OU_FULL) e->vh = hh;
        e->area[0][3] = e->area[1][3] = hh, e->area[1][1] = h - hh;
        break;
    case EYES_WEAVE:
        e->n = 2, e->tw = 2 * w, e->area[1][0] = w;
        break;
    default: return;
    }
    if (swap)
        for (int i = 0; i < 4; i++) {
            int t = e->area[0][i];
            e->area[0][i] = e->area[1][i], e->area[1][i] = t;
        }
}

void gfx_eyes_rect(const GfxEyes *e, int eye, const int in[4], int out[4]) {
    const int *a = e->area[eye];
    for (int k = 0; k < 2; k++) {
        long long v = k ? e->vh : e->vw, s = a[2 + k];
        if (v < 1) v = 1;
        int lo = (int)((in[k] * s + v / 2) / v), hi = (int)(((in[k] + in[2 + k]) * s + v / 2) / v);   // edges, not sizes:
        out[k] = a[k] + lo, out[2 + k] = hi > lo ? hi - lo : 1;                                 // neighbours keep touching
    }
}

void gfx_eyes_point(int mode, float *x, float *y) {
    float *p = mode == EYES_SBS || mode == EYES_SBS_FULL ? x : mode == EYES_OU || mode == EYES_OU_FULL ? y : 0;
    if (!p || *p < 0 || *p >= 1) return;
    *p *= 2;
    if (*p >= 1) *p -= 1;
}
