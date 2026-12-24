// Where MKW's shaders read the camera, for stereoscopic 3D (vk_stereo.c). The game writes the camera's numbers into many
// uniform blocks (a race frame: 0x980 bytes for the draws, and blocks of their own for the depth downsample, the light
// clusters, the fog volume, the clouds, the ambient occlusion, the screen-space shadows, the decals and the depth of
// field), and a second eye needs all of them changed. They hold the same few rows everywhere (a race frame of 1.9.0,
// every block of its camera-dependent passes compared, 21/12/2026), so the rows are looked for by their content rather
// than by a table of shaders: the view, projection and view-projection matrices, their inverses, the camera's position,
// the offsets screen-space passes rebuild positions with, the shadow cascades' matrices from view space. One storage buffer
// holds the camera as well, multiplied into each record's own matrix (st_boxes).
#include "vk_stereo_cam.h"

#include <math.h>
#include <string.h>

// ---- 4x4 matrices by rows

static void mat_mul(float o[4][4], const float a[4][4], const float b[4][4]) {
    float r[4][4];
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++) {
            double s = 0;
            for (int k = 0; k < 4; k++) s += (double)a[i][k] * b[k][j];
            r[i][j] = (float)s;
        }
    memcpy(o, r, sizeof r);
}

static int feq(float a, float b, float tol) { return fabsf(a - b) <= tol; }

static int camera_ok(const float v[4][4], const float p[4][4], const float iv[4][4]) {
    for (int i = 0; i < 3; i++) {
        float n = v[i][0] * v[i][0] + v[i][1] * v[i][1] + v[i][2] * v[i][2];
        if (!(n > .99f && n < 1.01f)) return 0;
        for (int j = 0; j < 3; j++)
            if (!feq(v[i][j], iv[j][i], 1e-3f)) return 0;
    }
    if (v[0][0] == 1 && v[1][1] == 1 && v[0][3] == 0 && v[1][3] == 0 && v[2][3] == 0) return 0;   // nobody set it: its rows
                                                                                               // are in every other block
    return p[0][0] > 1e-3f && p[1][1] > 1e-3f && p[0][1] == 0 && p[0][3] == 0 && p[1][0] == 0 && p[1][3] == 0 &&
           p[3][0] == 0 && p[3][1] == 0 && p[3][2] == -1 && p[3][3] == 0;
}

int st_cam_read(const float *f, StCam *c) {
    static const int at[2][4] = {{0, 3, 7, 11}, {21, 24, 28, 32}};   // rows of view, view-projection, projection, inverse
    memset(c, 0, sizeof *c);
    for (int k = 0; k < 2; k++) {
        memcpy(c->m[k].v, f + 4 * at[k][0], 48), c->m[k].v[3][3] = 1;
        memcpy(c->m[k].vp, f + 4 * at[k][1], 64);
        memcpy(c->m[k].p, f + 4 * at[k][2], 64);
        memcpy(c->m[k].iv, f + 4 * at[k][3], 48), c->m[k].iv[3][3] = 1;
    }
    if (!camera_ok(c->m[0].v, c->m[0].p, c->m[0].iv)) return 0;
    if (!camera_ok(c->m[1].v, c->m[1].p, c->m[1].iv)) c->m[1] = c->m[0];   // a camera's first frame
    memcpy(c->shadow[0], f + 4 * 45, 16), memcpy(c->shadow[1], f + 4 * 49, 16);
    memcpy(c->shadow[2], f + 4 * 53, 16), memcpy(c->shadow[3], f + 4 * 57, 16);
    c->near_ = f[4 * 14], c->far_ = f[4 * 14 + 1];
    return 1;
}

StEye st_eye(const StCam *c, int eye, float parallax, float conv) {
    float k = eye == 1 ? -parallax : eye == 2 ? parallax : 0;
    return (StEye){k * conv / c->m[0].p[0][0], k};
}

// ---- the patterns

enum {
    K_ROW,         // the row alone
    K_POS,         // the camera's position
    K_PROJ,        // a projection's first row; its second follows
    K_INVPROJ,     // an inverse projection's first row: by rows, or by columns (its fourth column three rows on)
    K_PROJ_HALF,   // a projection stored two floats off the rows: p00 in z, and p02 in the next row's x
    K_CASCADE,     // the fourth row of a shadow matrix from view space: its four rows change
    K_FARRAY,      // the far plane's corner and size; the next row may hold twice its offset
    K_HALFOFF,     // half the projection's offset, a half and nothing: what the water finds its bed with
};

void st_pats_reset(StPats *t) {
    t->n = t->ncam = 0;
    memset(t->key, 0, sizeof t->key);
}

static uint32_t bits_of(float f) {
    uint32_t u;
    memcpy(&u, &f, 4);
    return u >> 16;
}

// a pattern of row v (the numbers of mask), matched within `loose` times the usual tolerance; add[e]: what eye e adds
static StPat *pat_tol(StPats *t, int cam, int prev, int kind, int mask, const float v[4], float loose) {
    if (t->n == ST_PATS) return NULL;
    float top = 0;
    int first = -1;
    for (int i = 0; i < 4; i++) {
        if (!(mask >> i & 1)) continue;
        if (!isfinite(v[i])) return NULL;
        if (i < 3 && fabsf(v[i]) > top) top = fabsf(v[i]);
    }
    StPat *p = &t->p[t->n];
    memset(p, 0, sizeof *p);
    for (int i = 0; i < 4; i++) p->v[i] = v[i], p->tol[i] = loose * (3e-5f * fabsf(v[i]) + 1e-5f * (top < 1 ? top : 1));
    for (int i = 0; i < 4 && first < 0; i++)   // the number a row is first asked for: not 0, which most rows hold
        if (mask >> i & 1 && fabsf(v[i]) > 1e-6f) first = i;
    if (first < 0) return NULL;
    uint32_t a = bits_of(v[first] - p->tol[first]), b = bits_of(v[first] + p->tol[first]);
    if (a > b) { uint32_t x = a; a = b, b = x; }
    if (b - a > 1024) return NULL;
    for (; a <= b; a++) t->key[a] |= (uint8_t)(1 << first);
    p->mask = (uint8_t)mask, p->kind = (uint8_t)kind, p->cam = (uint8_t)cam, p->prev = (uint8_t)prev;
    t->n++;
    return p;
}
static StPat *pat(StPats *t, int cam, int prev, int kind, int mask, const float v[4]) {
    return pat_tol(t, cam, prev, kind, mask, v, 1);
}

// Rows the eyes do not change go (a level camera's up row): others hold the same numbers, a height or a plain axis, and a
// block with one would count as one that differs between the eyes.
static void drop_idle(StPats *t, int from, const StEye e[2]) {
    float s = fmaxf(fmaxf(fabsf(e[0].d), fabsf(e[1].d)), fmaxf(fabsf(e[0].k), fabsf(e[1].k)));
    int n = from;
    for (int i = from; i < t->n; i++) {
        const StPat *p = &t->p[i];
        float top = 0;
        for (int k = 0; k < 2; k++)
            for (int j = 0; j < 4; j++) top = fmaxf(top, fabsf(p->add[k][j]));
        if (p->kind == K_ROW && s > 0 && top <= 2e-5f * s) continue;
        if (n != i) t->p[n] = *p;
        n++;
    }
    t->n = n;
}

void st_pats_add(StPats *t, const StCam *c, const StEye e[2]) {
    int ci = t->ncam, from = t->n;
    if (ci == (int)(sizeof t->cam / sizeof *t->cam)) return;
    t->ncam++;
    for (int k = 0; k < 2; k++) t->cam[ci].e[k] = e[k];
    t->cam[ci].p02 = c->m[0].p[0][2], t->cam[ci].p11 = c->m[0].p[1][1];
    t->cam[ci].offy = c->m[0].p[1][2] / c->m[0].p[1][1];
    for (int prev = 0; prev < 2; prev++) {
        const float (*V)[4] = c->m[prev].v, (*VP)[4] = c->m[prev].vp, (*P)[4] = c->m[prev].p, (*IV)[4] = c->m[prev].iv;
        if (prev && !memcmp(&c->m[1], &c->m[0], sizeof c->m[0])) break;
        const float p00 = P[0][0], p11 = P[1][1], ox = P[0][2] / p00, oy = P[1][2] / p11, fr = c->far_;
        StPat *p;
#define EYES for (int k = 0; p && k < 2; k++)
#define D e[k].d
#define K e[k].k
        p = pat(t, ci, prev, K_ROW, 15, V[0]);
        EYES p->add[k][3] = -D;
        p = pat(t, ci, prev, K_ROW, 15, VP[0]);
        EYES {
            for (int j = 0; j < 4; j++) p->add[k][j] = K * VP[3][j];
            p->add[k][3] -= p00 * D;
        }
        for (int i = 0; i < 3; i++) {
            p = pat(t, ci, prev, K_ROW, 15, IV[i]);
            EYES p->add[k][3] = D * IV[i][0];
            // (screen position, 1) to the world: columns -2/p00 x, 2/p11 y, the first corner, and the camera's position
            float r[4] = {-2 / p00 * IV[i][0], 2 / p11 * IV[i][1],
                          IV[i][0] * (1 / p00 - ox) - IV[i][1] * (1 / p11 + oy) + IV[i][2], IV[i][3]};
            p = pat(t, ci, prev, K_ROW, 15, r);
            EYES p->add[k][2] = K / p00 * IV[i][0], p->add[k][3] = D * IV[i][0];
        }
        float pos[4] = {IV[0][3], IV[1][3], IV[2][3], 0};
        p = pat(t, ci, prev, K_POS, 7, pos);
        EYES for (int j = 0; j < 3; j++) p->add[k][j] = D * IV[j][0];
        p = pat(t, ci, prev, K_PROJ, 15, P[0]);
        EYES p->add[k][2] = -K;
        float half[4] = {0, 0, p00, 0};
        p = pat(t, ci, prev, K_PROJ_HALF, 12, half);
        EYES p->add[k][0] = -K;
        // the inverse projection and inverse view-projection
        float A = P[2][2], B = P[2][3];
        if (B != 0) {
            float ip[4][4] = {{1 / p00, 0, 0, ox}, {0, 1 / p11, 0, oy}, {0, 0, 0, -1}, {0, 0, 1 / B, A / B}}, ivp[4][4];
            float ip0c[4] = {1 / p00, 0, 0, 0};
            p = pat(t, ci, prev, K_INVPROJ, 7, ip0c);
            EYES p->add[k][3] = -K / p00;
            mat_mul(ivp, IV, ip);
            for (int i = 0; i < 3; i++) {
                p = pat_tol(t, ci, prev, K_ROW, 15, ivp[i], 10);   // (the game inverts it in floats)
                EYES {
                    float iv2[4][4], ip2[4][4], m[4][4];
                    memcpy(iv2, IV, sizeof iv2), memcpy(ip2, ip, sizeof ip2);
                    for (int j = 0; j < 3; j++) iv2[j][3] += D * IV[j][0];
                    ip2[0][3] -= K / p00;
                    mat_mul(m, iv2, ip2);
                    for (int j = 0; j < 4; j++) p->add[k][j] = m[i][j] - ivp[i][j];
                }
            }
        }
        // the left and right planes of the view volume in the world, unit normals either way round
        for (int s = 0; s < 4; s++) {
            float q[4], side = s & 1 ? -1.f : 1.f, sign = s & 2 ? -1.f : 1.f, n = 0;
            for (int j = 0; j < 4; j++) q[j] = VP[3][j] + side * VP[0][j];
            n = sign / sqrtf(q[0] * q[0] + q[1] * q[1] + q[2] * q[2]);
            for (int j = 0; j < 4; j++) q[j] *= n;
            p = pat_tol(t, ci, prev, K_ROW, 15, q, 20);   // (the game makes them from the volume's corners)
            EYES {
                float r[4], m;
                for (int j = 0; j < 4; j++) r[j] = VP[3][j] + side * (VP[0][j] + K * VP[3][j]);
                r[3] -= side * p00 * D;
                m = sign / sqrtf(r[0] * r[0] + r[1] * r[1] + r[2] * r[2]);
                for (int j = 0; j < 4; j++) p->add[k][j] = r[j] * m - q[j];
            }
        }
        if (prev) break;
        // what screen-space passes rebuild a position from the depth with: x = w (ndc / p00 + p02 / p00)
        p = pat(t, ci, 0, K_ROW, 15, (float[4]){2 / p00, 2 / p11, ox, oy});
        EYES p->add[k][2] = -K / p00;
        p = pat(t, ci, 0, K_ROW, 15, (float[4]){ox, oy, 1 / p00, 1 / p11});
        EYES p->add[k][0] = -K / p00;
        p = pat(t, ci, 0, K_ROW, 15, (float[4]){1 / p00, 1 / p11, P[0][2] / 2, P[1][2] / 2});
        EYES p->add[k][2] = -K / 2;
        p = pat(t, ci, 0, K_ROW, 15, (float[4]){P[0][2] / 2, P[1][2] / 2, fr - c->near_, 1 / fr});
        EYES p->add[k][0] = -K / 2;
        p = pat(t, ci, 0, K_HALFOFF, 15, (float[4]){P[0][2] / 2, P[1][2] / 2, .5f, 0});
        EYES p->add[k][0] = -K / 2;
        p = pat(t, ci, 0, K_FARRAY, 15, (float[4]){fr * (ox - 1 / p00), fr * 2 / p00, fr * (oy - 1 / p11), fr * 2 / p11});
        EYES p->add[k][0] = -K / p00 * fr;
        for (int s = 0; s < 8; s++) {   // the corners of the picture at a distance of 1 and at the far plane
            float z = s & 4 ? fr : 1;
            p = pat(t, ci, 0, K_ROW, 15, (float[4]){z * ((s & 1 ? 1 : -1) / p00 + ox), z * ((s & 2 ? 1 : -1) / p11 + oy), -z, 0});
            EYES p->add[k][0] = -K / p00 * z;
        }
        for (int s = 0; s < 4; s++) {   // the shadow cascades from view space: the game writes world ones as well
            float r[4] = {0};
            for (int j = 0; j < 4; j++)
                for (int i = 0; i < 4; i++) r[j] += c->shadow[s][i] * IV[i][j];
            if (c->shadow[s][0] * c->shadow[s][0] + c->shadow[s][1] * c->shadow[s][1] + c->shadow[s][2] * c->shadow[s][2] < .5f)
                continue;
            pat(t, ci, 0, K_CASCADE, 15, r);
        }
#undef EYES
#undef D
#undef K
    }
    drop_idle(t, from, e);
}

static int row_is(const StPat *p, const float *r) {
    for (int i = 0; i < 4; i++)
        if (p->mask >> i & 1 && !(fabsf(r[i] - p->v[i]) <= p->tol[i])) return 0;
    return 1;
}

static int near_rel(float a, float b) { return fabsf(a - b) <= 3e-5f * fabsf(b) + 1e-6f; }

// Whether (0, 0, 0.5, 0) is the offset of a projection without one, as any block may hold those numbers: the scene's block
// has the picture's pixel size three rows before it and that of the half-size picture nine rows before it.
static int scene_sizes(const float *r, uint32_t i) {
    if (i < 9) return 0;
    const float *full = r - 12, *half = r - 34;
    return full[0] > 0 && full[0] < .1f && full[1] > 0 && full[1] < .1f && fabsf(half[0] - 2 * full[0]) <= 1e-3f * half[0] &&
           fabsf(half[1] - 2 * full[1]) <= 1e-3f * half[1];
}

int st_scan(const StPats *t, const uint8_t *b, uint64_t n, StHit *hit, void *ctx) {
    const float *f = (const float *)(const void *)b;
    uint32_t rows = (uint32_t)(n / 16);
    int found = 0;
    uint32_t inv = 0;   // the cameras whose inverse projection was found
    for (uint32_t i = 0; i < rows; i++) {
        uint32_t u[4];
        memcpy(u, b + 16ull * i, 16);
        if (!((t->key[u[0] >> 16] & 1) | (t->key[u[1] >> 16] & 2) | (t->key[u[2] >> 16] & 4) | (t->key[u[3] >> 16] & 8))) continue;
        const float *r = f + 4ull * i, *r1 = r + 4;
        for (int k = 0; k < t->n; k++) {
            const StPat *p = &t->p[k];
            if (!row_is(p, r)) continue;
            uint32_t at = i;
            float add[2][4];
            memcpy(add, p->add, sizeof add);
            if (p->kind == K_PROJ) {
                if (i + 1 >= rows || r1[0] != 0 || !near_rel(r1[1], t->cam[p->cam].p11)) continue;
            } else if (p->kind == K_PROJ_HALF) {
                if (i + 1 >= rows || !near_rel(r1[3], t->cam[p->cam].p11) || r1[1] != 0 || !near_rel(r1[0], t->cam[p->cam].p02)) continue;
                at = i + 1;
            } else if (p->kind == K_INVPROJ) {
                if (i + 3 >= rows || r1[0] != 0 || !near_rel(r1[1], 1 / t->cam[p->cam].p11)) continue;
                if (r[8] == 0 && r[9] == 0 && near_rel(r[11], -1)) {}   // by rows: the offset is this row's fourth
                else if (near_rel(r[14], -1) && near_rel(r[13], t->cam[p->cam].offy)) {   // by columns: three rows on
                    at = i + 3;
                    for (int e = 0; e < 2; e++) add[e][0] = add[e][3], add[e][3] = 0;
                } else continue;
                inv |= 1u << p->cam;
            } else if (p->kind == K_HALFOFF && p->v[0] == 0 && p->v[1] == 0) {
                if (!(inv >> p->cam & 1) || !scene_sizes(r, i)) continue;
            } else if (p->kind == K_CASCADE) {
                if (i < 3) continue;
                for (uint32_t j = i - 3; j <= i; j++) {
                    for (int e = 0; e < 2; e++) add[e][0] = add[e][1] = add[e][2] = 0, add[e][3] = t->cam[p->cam].e[e].d * f[4ull * j];
                    hit(ctx, j, add, 0), found++;
                }
                break;
            } else if (p->kind == K_FARRAY && i + 1 < rows && fabsf(r1[0]) < 1e-3f + fabsf(2 * t->cam[p->cam].p02 * r[1]) &&
                       near_rel(r1[1], 2 * t->cam[p->cam].offy * r1[3])) {
                float a2[2][4] = {{0}};
                for (int e = 0; e < 2; e++) a2[e][0] = 2 * add[e][0];
                hit(ctx, i + 1, a2, 0), found++;
            }
            hit(ctx, at, add, p->kind == K_POS), found++;
            break;
        }
    }
    return found;
}

void st_mirror_eye(const StCam *c, StEye e, float most, float *eye) {
    float back = fabsf(e.k) > most ? 1 - most / fabsf(e.k) : 0;
    for (int i = 0; i < 3; i++) eye[4 * (11 + i) + 3] -= back * e.d * c->m[0].iv[i][0];   // the rows st_cam_read has it from
}

// ---- the boxes

// The game multiplies these with the camera itself, so none of the camera's rows is in them. A record is one when its two
// matrices undo each other and the first ends in a projection: its third row plus p22 times its fourth is (0, 0, 0, p23),
// whatever the box's own place. The planes are read from there, as they are not those of the block drawn with before (1 and
// 10000 against 1 and 300, a race of 1.9.0). An eye's clip x' = x - p00 d + k w is then a change of clip space
// (1 = (z + p22 w) / p23), which goes in front of the first matrix and, undone, behind the second.
static int box_planes(const float *a, float *p22, float *p23) {
    const float *b = a + 16, *z = a + 8, *w = a + 12;
    double zw = 0, ww = 0, zz = 0;
    for (int j = 0; j < 3; j++) zw += (double)z[j] * w[j], ww += (double)w[j] * w[j], zz += (double)z[j] * z[j];
    if (!(ww > 1e-12) || !(zw > 0)) return 0;
    double k = -zw / ww;
    for (int j = 0; j < 3; j++)
        if (!(fabs(z[j] + k * w[j]) <= 1e-5 * sqrt(zz))) return 0;
    *p22 = (float)k, *p23 = (float)(z[3] + k * w[3]);
    if (!(k > -1.5 && k < -.5) || !(*p23 < -1e-3f)) return 0;
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++) {
            double s = 0, m = 1;
            for (int n = 0; n < 4; n++) {
                double t = (double)a[4 * i + n] * b[4 * n + j];
                s += t, m += fabs(t);
            }
            if (!(fabs(s - (i == j)) <= 1e-3 * m)) return 0;
        }
    return 1;
}

int st_boxes(const StCam *c, const StEye e[2], const uint8_t *b, uint64_t n, StHit *hit, void *ctx) {
    const float p00 = c->m[0].p[0][0];
    int found = 0;
    for (uint64_t o = 0; o + ST_BOX_BYTES <= n; o += ST_BOX_BYTES) {
        const float *a = (const float *)(const void *)(b + o);
        float p22, p23;
        if (!box_planes(a, &p22, &p23)) continue;
        uint32_t row = (uint32_t)(o / 16);
        float add[2][4];
        for (int k = 0; k < 2; k++) {
            for (int j = 0; j < 4; j++) add[k][j] = e[k].k * a[12 + j];
            add[k][3] -= p00 * e[k].d;
        }
        hit(ctx, row, add, 0);
        for (uint32_t i = 4; i < 8; i++) {
            for (int k = 0; k < 2; k++) {
                float g = p00 * e[k].d / p23, x = a[4 * i];
                add[k][0] = add[k][1] = 0, add[k][2] = x * g, add[k][3] = x * (g * p22 - e[k].k);
            }
            hit(ctx, row + i, add, 0);
        }
        found++;
    }
    return found;
}
