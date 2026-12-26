// The immersive view's arithmetic (vr_view.h).
#include "vr_view.h"

#include <math.h>

static void rotate(const float q[4], const float v[3], float o[3]) {
    float t[3] = {2 * (q[1] * v[2] - q[2] * v[1]), 2 * (q[2] * v[0] - q[0] * v[2]), 2 * (q[0] * v[1] - q[1] * v[0])};
    o[0] = v[0] + q[3] * t[0] + q[1] * t[2] - q[2] * t[1];
    o[1] = v[1] + q[3] * t[1] + q[2] * t[0] - q[0] * t[2];
    o[2] = v[2] + q[3] * t[2] + q[0] * t[1] - q[1] * t[0];
}

void vr_view_packet(const VrPose *head, float scale, float pk[9]) {
    float fx = pk[3] - pk[0], fz = pk[5] - pk[2], n = sqrtf(fx * fx + fz * fz);
    if (!(n > 1e-4f)) {   // straight up or down: the top of the picture points forward
        float s = pk[4] > pk[1] ? -1.f : 1.f;
        fx = s * pk[6], fz = s * pk[8], n = sqrtf(fx * fx + fz * fz);
        if (!(n > 1e-4f)) return;
    }
    fx /= n, fz /= n;
    // the head's axes in the world: x along the right of the level view, y up, z against its forward
    const float right[3] = {-fz, 0, fx}, back[3] = {-fx, 0, -fz};
    float look[3], up[3];
    rotate(head->rot, (const float[3]){0, 0, -1}, look);
    rotate(head->rot, (const float[3]){0, 1, 0}, up);
    for (int i = 0; i < 3; i++) {
        float y = i == 1;
        pk[i] += scale * (right[i] * head->pos[0] + y * head->pos[1] + back[i] * head->pos[2]);
        pk[6 + i] = right[i] * up[0] + y * up[1] + back[i] * up[2];
    }
    for (int i = 0; i < 3; i++) pk[3 + i] = pk[i] + 8 * (right[i] * look[0] + (i == 1) * look[1] + back[i] * look[2]);
}

void vr_view_cover(const float fov[2][4], float *half_w, float *half_h) {
    *half_w = *half_h = 0;
    for (int e = 0; e < 2; e++) {
        *half_w = fmaxf(*half_w, fmaxf(tanf(-fov[e][0]), tanf(fov[e][1])));
        *half_h = fmaxf(*half_h, fmaxf(tanf(fov[e][2]), tanf(-fov[e][3])));
    }
}

void vr_view_given(VrGiven *g, const float pk[9]) {
    int k = g->n < 2 ? g->n++ : 1;
    float d[3] = {pk[3] - pk[0], pk[4] - pk[1], pk[5] - pk[2]}, l = sqrtf(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
    for (int i = 0; i < 3; i++) g->eye[k][i] = pk[i], g->look[k][i] = l > 0 ? d[i] / l : 0;
}

static float apart(const float a[3], const float b[3]) {
    float s = 0;
    for (int i = 0; i < 3; i++) s += (a[i] - b[i]) * (a[i] - b[i]);
    return sqrtf(s);
}

int vr_view_drawn(const VrGiven *g, int n, const float eye[3], const float look[3], float *off) {
    int best = -1;
    *off = INFINITY;
    for (int i = 0; i < n; i++) {
        if (!g[i].at) continue;
        for (int k = 0; k < g[i].n; k++) {
            float d = apart(eye, g[i].eye[k]) + apart(look, g[i].look[k]);
            if (d < *off || (d == *off && g[i].at > g[best].at)) *off = d, best = i;
        }
    }
    return *off <= VR_GIVEN_OFF ? best : -1;
}

int vr_view_shows(VrDark *d, int kind, uint64_t now_ns) {
    if (!kind) return 1;
    if (d->kind && d->kind != kind) d->since = now_ns;
    d->kind = kind;
    return !d->since || now_ns - d->since >= VR_DARK_NS;
}

int vr_view_lines(uint32_t want) {
    static const uint32_t lines[] = {2880, 2160, 1440, 1080, 900, 720};
    if (!want) return 0;
    for (int i = 0; i < (int)(sizeof lines / sizeof *lines); i++)
        if (lines[i] <= want) return (int)lines[i];
    return 720;
}
