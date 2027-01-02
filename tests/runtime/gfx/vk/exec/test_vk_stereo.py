"""The arithmetic of stereoscopic 3D, both files whole: runtime/gfx/vk/exec/vk_stereo_cam.c and vk_stereo_auto.c.

- a camera block is read and turned down as it should be (an orthographic or unset one is no camera)
- the rows found in a uniform block, with what each eye adds, are the matrices of a camera moved sideways: a point at the
  convergence distance stays where it is, a far one moves by the parallax, a near one the other way, and nothing moves up
  or down; the inverses still undo the matrices
- a block without the camera's rows is left alone
- the boxes of the soft shadows (a race's own numbers: planes at 1 and 10000, not the camera block's): each eye's matrix is
  a camera moved sideways and its inverse still undoes it; a record whose two matrices are not each other's inverse, or
  without a perspective, is left alone
- automatic convergence: near things bring it nearer; a cut takes depth away until the new view was measured and then
  jumps; without a cut it moves slowly; small changes are left out
- strength and depth: at a depth of 1 the screen's plane is the near one and the far distance has the strength's parallax;
  the strength scales the parallax of all distances alike; twice the depth is twice the parallax between any two of them,
  most of it into the screen; at 0 all distances have the same; a closed place is shown deeper, up to twice, an open one not
- water: half the projection's offset, which it finds its bed with, is each eye's; where the projection has none, only in a
  block with the camera's inverse projection and the picture's two sizes. The eyes that look into it stand no further apart
  than the limit, on the line between them, and nothing else of the block changes
- a mirrored race is told by its vertex program alone, asked once per program (turns_round of vk_stereo.c), water by its
  fragment program (vk_st_mirrors)
- the near distance cuts no solid draw of an eye, nor one that shades by equal depth; blended ones, those without a depth
  test, those with a depth offset (a road's painted lines, which came to lie over the kart) and everything while it is off
  are cut as in 2D (vk_st_keeps_near of vk_stereo.c)

- with a headset a submission without a scene leaves the eyes' pictures as they are, and a scene that the head's camera did
  not draw takes them off the screen without giving up their images (two_eyes of vk_stereo.c)
- without memory for a texture's two pictures those of the oldest other one in the same shape serve (borrow of vk_stereo_pic.c)

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_stereo.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

EXEC = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/exec"

HARNESS = r"""
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "stereo.inc"

static float f[ST_CAM_BYTES / 4];   // a camera block

static void mul(float o[16], const float a[16], const float b[16]) {
    for (int i = 0; i < 4; i++)
        for (int j = 0; j < 4; j++) {
            double s = 0;
            for (int k = 0; k < 4; k++) s += (double)a[4 * i + k] * b[4 * k + j];
            o[4 * i + j] = (float)s;
        }
}

// this and the last frame's matrices for a camera at pos looking along yaw/pitch
static void camera(float yaw, float pitch, const float pos[3], float fov_y) {
    float cy = cosf(yaw), sy = sinf(yaw), cp = cosf(pitch), sp = sinf(pitch);
    float r[3][3] = {{cy, 0, -sy}, {sy * sp, cp, cy * sp}, {sy * cp, -sp, cy * cp}};
    float v[16] = {0}, iv[16] = {0}, p[16] = {0}, vp[16], n = 0.1f, fa = 5000, t = 1 / tanf(fov_y / 2);
    for (int i = 0; i < 3; i++) {
        for (int j = 0; j < 3; j++) v[4 * i + j] = r[i][j], iv[4 * j + i] = r[i][j], v[4 * i + 3] -= r[i][j] * pos[j];
        iv[4 * i + 3] = pos[i];
    }
    v[15] = iv[15] = 1;
    p[0] = t * 9 / 16, p[5] = t, p[10] = -(fa + n) / (fa - n), p[11] = -2 * fa * n / (fa - n), p[14] = -1;
    mul(vp, p, v);
    static const int at[2][4] = {{0, 3, 7, 11}, {21, 24, 28, 32}};
    for (int k = 0; k < 2; k++) {
        memcpy(f + 4 * at[k][0], v, 48), memcpy(f + 4 * at[k][1], vp, 64);
        memcpy(f + 4 * at[k][2], p, 64), memcpy(f + 4 * at[k][3], iv, 48);
    }
    f[56] = n, f[57] = fa;
}

static float block[2][ST_CAM_BYTES / 4];   // the block as each eye reads it
static void on_row(void *ctx, uint32_t row, const float add[2][4], int pos) {
    (void)ctx, (void)pos;
    for (int e = 0; e < 2; e++)
        for (int i = 0; i < 4; i++) block[e][4 * row + i] += add[e][i];
}

static void ndc(const float *b, const float w[3], float o[2]) {   // by the view-projection rows
    const float *m = b + 12;
    float c[4];
    for (int i = 0; i < 4; i++) c[i] = m[4 * i] * w[0] + m[4 * i + 1] * w[1] + m[4 * i + 2] * w[2] + m[4 * i + 3];
    o[0] = c[0] / c[3], o[1] = c[1] / c[3];
}

static StPats pats;

static int eyes(float parallax, float conv) {
    StCam c;
    if (!st_cam_read(f, &c)) return -1;
    StEye e[2] = {st_eye(&c, 1, parallax, conv), st_eye(&c, 2, parallax, conv)};
    st_pats_reset(&pats), st_pats_add(&pats, &c, e);
    memcpy(block[0], f, sizeof f), memcpy(block[1], f, sizeof f);
    return st_scan(&pats, (const uint8_t *)f, sizeof f, on_row, NULL);
}

static uint32_t bins[ST_BINS];
static const uint32_t *near_at(float d) {   // a third of the picture at d, the rest far away
    memset(bins, 0, sizeof bins);
    bins[(int)((log2f(d) + 2) * 8)] = 1000, bins[90] = 2000;
    return bins;
}

int main(int argc, char **argv) {
    (void)argc;
    const char *s = argv[1];
    const float pos[3] = {120.5f, 14.25f, -300.75f};
    camera(0.7f, 0.2f, pos, 0.9f);
    if (!strcmp(s, "read")) {
        StCam c;
        printf("%d", st_cam_read(f, &c));
        float keep = f[4 * 10 + 2];
        f[4 * 10 + 2] = 0, printf(" %d", st_cam_read(f, &c)), f[4 * 10 + 2] = keep;   // no perspective
        f[0] *= 2, printf(" %d\n", st_cam_read(f, &c));                               // no rotation
    }
    if (!strcmp(s, "points")) {   // points PARALLAX CONV: how far each eye moves a point, in shares of the width
        float par = (float)atof(argv[2]), conv = (float)atof(argv[3]);
        printf("%d", eyes(par, conv) > 0);
        const float *v = f, dist[3] = {conv, 4000, conv / 2};
        for (int k = 0; k < 3; k++) {
            float w[3], at[2], l[2], r[2];
            for (int i = 0; i < 3; i++) w[i] = pos[i] - v[8 + i] * dist[k] + v[i] * dist[k] * 0.2f;   // ahead, a bit right
            ndc(f, w, at), ndc(block[0], w, l), ndc(block[1], w, r);
            printf(" %.4f %.4f %.4f", l[0] - at[0], r[0] - at[0], fabsf(l[1] - at[1]) + fabsf(r[1] - at[1]));
        }
        printf("\n");
    }
    if (!strcmp(s, "inverse")) {   // each eye's view times its inverse view
        eyes(0.02f, 8);
        float worst = 0;
        for (int e = 0; e < 2; e++) {
            float v[16] = {0}, iv[16] = {0}, o[16];
            memcpy(v, block[e], 48), memcpy(iv, block[e] + 44, 48), v[15] = iv[15] = 1;
            mul(o, v, iv);
            for (int i = 0; i < 16; i++) worst = fmaxf(worst, fabsf(o[i] - (i % 5 == 0)));
        }
        printf("%d\n", worst < 2e-3f);
    }
    if (!strcmp(s, "other")) {   // a block of other numbers
        eyes(0.02f, 8);
        static float g[1024];
        for (int i = 0; i < 1024; i++) g[i] = (float)(i % 37) * 0.31f - 4;
        printf("%d\n", st_scan(&pats, (const uint8_t *)g, sizeof g, on_row, NULL));
    }
    if (!strcmp(s, "bed")) {   // the row (p02 / 2, p12 / 2, 0.5, 0): with an offset; without one, all there, no inverse, other sizes
        for (int i = 0; i < 4; i++) {
            static float g[ST_CAM_BYTES / 4];
            float *inv = g + 4 * 3, *half = g + 4 * 11, *full = g + 4 * 17, *bed = g + 4 * 20;
            memset(g, 0, sizeof g);
            f[4 * 8 + 2] = f[4 * 29 + 2] = i ? 0 : -0.18f;
            eyes(0.02f, 8);
            if (i != 2 && i) inv[0] = 1 / f[4 * 7], inv[5] = 1 / f[4 * 8 + 1], inv[11] = -1;
            half[2] = 1.f / 1280, half[3] = 1.f / 720, full[0] = 1.f / (i == 3 ? 1920 : 2560), full[1] = 1.f / 1440;
            bed[1] = f[4 * 8 + 2] / 2, bed[2] = 0.5f;
            memcpy(block[0], g, sizeof g), memcpy(block[1], g, sizeof g);
            st_scan(&pats, (const uint8_t *)g, sizeof g, on_row, NULL);
            printf("%.3f %.3f ", block[0][4 * 20], block[1][4 * 20]);
        }
        printf("\n");
    }
    if (!strcmp(s, "mirror")) {   // mirror MOST: of the way from the camera to the eye, how much is left; other rows changed
        eyes(0.02f, 8);
        StCam c;
        st_cam_read(f, &c);
        for (int k = 0; k < 2; k++) {
            StEye e = st_eye(&c, k + 1, 0.02f, 8);
            float was[ST_CAM_BYTES / 4], left = 0, off = 0;
            int other = 0;
            memcpy(was, block[k], sizeof was);
            st_mirror_eye(&c, e, (float)atof(argv[2]), block[k]);
            for (int i = 0; i < 3; i++) left += (block[k][4 * (11 + i) + 3] - pos[i]) * c.m[0].iv[i][0];
            for (int i = 0; i < 3; i++) off += fabsf(block[k][4 * (11 + i) + 3] - pos[i] - left * c.m[0].iv[i][0]);
            for (int i = 0; i < ST_CAM_BYTES / 4; i++) other += was[i] != block[k][i] && !(i / 4 >= 11 && i / 4 < 14 && i % 4 == 3);
            printf("%.2f %d %d ", left / e.d, off < 1e-3f, other);
        }
        printf("\n");
    }
    if (!strcmp(s, "boxes")) {   // records: a race's, a changed inverse, an orthographic one, a race's
        static const float real[32] = {
            5.55739f, 0.00626294f, -18.6336f, 32.7993f, -4.03361f, 0.460179f, -4.19578f, 35.718f,
            -9.99825f, -0.037905f, -13.1243f, 103.585f, -9.99625f, -0.0378975f, -13.1217f, 105.564f,
            0.0503543f, -0.00640547f, -2.95422f, 2.88535f, 0.0892605f, 2.10595f, -3.15919f, 2.35967f,
            -0.0386182f, -0.00120258f, -1.76209f, 1.74146f, 2.52092e-08f, -3.16425e-09f, -0.499909f, 0.500009f};
        static float g[4][ST_BOX_BYTES / 4];
        for (int i = 0; i < 4; i++) memcpy(g[i], real, sizeof real);
        g[1][16] += 1;
        memset(g[2] + 12, 0, 12), g[2][15] = 1;
        StCam c = {0};
        c.m[0].p[0][0] = 0.882948f;
        const float conv = 20;
        StEye e[2] = {{-0.4f, 0.882948f * -0.4f / conv}, {0.4f, 0.882948f * 0.4f / conv}};
        memcpy(block[0], g, sizeof g), memcpy(block[1], g, sizeof g);
        printf("%d", st_boxes(&c, e, (const uint8_t *)g, sizeof g, on_row, NULL));
        printf(" %d", !memcmp(block[0] + 40, g[1], 2 * ST_BOX_BYTES) && !memcmp(block[1] + 40, g[1], 2 * ST_BOX_BYTES));
        for (int k = 0; k < 2; k++) {
            const float *a = block[k] + 3 * ST_BOX_BYTES / 4;
            float o[16], worst = 0;
            mul(o, a, a + 16);
            for (int i = 0; i < 16; i++) worst = fmaxf(worst, fabsf(o[i] - (i % 5 == 0)));
            // a point of the box, whose w is how far from the camera it is
            const float at[4] = {0.3f, -0.2f, 0.4f, 1};
            float was[4] = {0}, now[4] = {0};
            for (int i = 0; i < 4; i++)
                for (int j = 0; j < 4; j++) was[i] += real[4 * i + j] * at[j], now[i] += a[4 * i + j] * at[j];
            float want = e[k].k - 0.882948f * e[k].d / was[3];
            printf(" %d %d", worst < 5e-3f, fabsf(now[0] / now[3] - was[0] / was[3] - want) < 1e-5f && now[1] == was[1]);
        }
        printf("\n");
    }
    if (!strcmp(s, "rig")) {   // rig STRENGTH DEPTH PLANE FILL MOST: the parallax at 3, 4.5, 10, 50 and far away
        StRig r = st_rig((float)atof(argv[2]), (float)atof(argv[3]), (float)atof(argv[4]), (float)atof(argv[5]), (float)atof(argv[6]));
        static const float at[5] = {3, 4.5f, 10, 50, 1e9f};
        for (int i = 0; i < 5; i++) printf("%.5f ", r.far_ * (1 - r.conv / at[i]));
        printf("\n");
    }
    if (!strcmp(s, "fill")) {   // the furthest at 9, at 40, at 5 and with a fifth of sky, the plane at 4.5
        static const float back[4] = {9.5f, 40, 5, 40};
        for (int i = 0; i < 4; i++) {
            memset(bins, 0, sizeof bins);
            bins[(int)((log2f(4) + 2) * 8)] = 300, bins[(int)((log2f(back[i]) + 2) * 8)] = 700, bins[ST_BINS - 1] = i == 3 ? 250 : 0;
            printf("%.2f ", st_auto_fill(bins, 4.5f));
        }
        printf("\n");
    }
    if (!strcmp(s, "auto")) {
        StAuto a = {0};
        StCam c;
        uint64_t n = 1;
        st_cam_read(f, &c);
        printf("%.2f", st_auto_step(&a, &c, n, 0.016f, NULL, 0, 8));   // nothing measured: the one set by hand
        printf(" %.2f", a.ease);
        for (; n < 40; n++) st_auto_step(&a, &c, n, 0.016f, near_at(4), n - 1 ? n - 1 : 1, 8);
        float four = exp2f(a.conv);
        printf(" %d %.2f", four > 3.5f && four < 5.2f, a.ease);
        float one = st_auto_step(&a, &c, n, 0.016f, near_at(2), n - 1, 8);   // something nearer: on its way
        printf(" %d", one < four && one > four * 0.9f);
        for (int i = 0; i < 120; i++) n++, st_auto_step(&a, &c, n, 0.016f, near_at(2), n - 1, 8);
        printf(" %d", fabsf(exp2f(a.conv) / four - 0.5f) < 0.03f);
        float was = a.goal;
        st_auto_step(&a, &c, ++n, 0.016f, near_at(2.05f), n - 1, 8);
        printf(" %d", a.goal == was);
        const float there[3] = {900, 20, 40};
        camera(2.5f, 0, there, 0.9f), st_cam_read(f, &c);
        n++;
        st_auto_step(&a, &c, n, 0.016f, near_at(2), n - 1, 8);   // a cut, with the old view's counts
        printf(" %.2f %d", a.ease, a.waiting);
        n++;
        float cut = st_auto_step(&a, &c, n, 0.016f, near_at(16), n - 1, 8);
        printf(" %d %d\n", cut > 14 && cut < 21, a.waiting);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    parts = [(EXEC / n).read_text(encoding="utf-8") for n in
             ("vk_stereo_cam.h", "vk_stereo_auto.h", "vk_stereo_cam.c", "vk_stereo_auto.c")]  # fmt: skip
    text = "\n".join(parts).replace("#pragma once", "")
    for h in ("vk_stereo_cam.h", "vk_stereo_auto.h"):
        text = text.replace(f'#include "{h}"', "")
    return srccut.build(tmp_path_factory.mktemp("stereo"), HARNESS, {"stereo.inc": text})


def out(exe: Path, *args: object) -> list[str]:
    r = srccut.run(exe, *[str(a) for a in args])
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_only_a_perspective_camera_is_one(exe: Path) -> None:
    assert out(exe, "read") == ["1", "0", "0"]


@pytest.mark.parametrize(("parallax", "conv"), [(0.02, 8), (0.04, 2), (0.012, 25)])
def test_where_the_eyes_see_a_point(exe: Path, parallax: float, conv: float) -> None:
    v = [float(x) for x in out(exe, "points", parallax, conv)]
    assert v[0] == 1
    at_screen, far, near = v[1:4], v[4:7], v[7:10]
    tol = 4e-4
    assert at_screen == pytest.approx([0, 0, 0], abs=tol)
    assert far == pytest.approx([-parallax * (1 - conv / 4000), parallax * (1 - conv / 4000), 0], abs=tol)
    assert near == pytest.approx([parallax, -parallax, 0], abs=tol)  # crossed: out of the screen


def test_no_parallax_changes_nothing(exe: Path) -> None:
    assert [abs(float(x)) for x in out(exe, "points", 0, 8)[1:]] == [0] * 9


def test_the_inverses_follow(exe: Path) -> None:
    assert out(exe, "inverse") == ["1"]


def test_other_blocks_are_left_alone(exe: Path) -> None:
    assert out(exe, "other") == ["0"]


def test_the_soft_shadows_boxes(exe: Path) -> None:
    # the two real records found, the other two as they were; for each eye: the inverse undoes the matrix, the point moves
    assert out(exe, "boxes") == ["2", "1", "1", "1", "1", "1"]


def test_the_bed_under_the_water(exe: Path) -> None:
    v = [float(x) for x in out(exe, "bed")]
    assert v == pytest.approx([0.01, -0.01, 0.01, -0.01, 0, 0, 0, 0])


@pytest.mark.parametrize(("most", "left"), [(0.02, 1), (0.03, 1), (0.005, 0.25), (0, 0)])
def test_the_eyes_that_look_into_water(exe: Path, most: float, left: float) -> None:
    v = [float(x) for x in out(exe, "mirror", most)]
    assert v == pytest.approx([left, 1, 0] * 2, abs=0.006)


def rig(exe: Path, *args: float) -> list[float]:
    return [float(x) for x in out(exe, "rig", *args)]


def test_strength_scales_and_depth_spreads(exe: Path) -> None:
    one = rig(exe, 0.04, 1, 4.5, 1, 1)
    assert one[1] == pytest.approx(0, abs=1e-5)  # the plane at the screen
    assert one[4] == pytest.approx(0.04, abs=1e-5)
    assert rig(exe, 0.08, 1, 4.5, 1, 1) == pytest.approx([2 * x for x in one], abs=3e-5)
    two = rig(exe, 0.04, 2, 4.5, 1, 1)
    for i in range(4):  # between every two distances
        assert two[i + 1] - two[i] == pytest.approx(2 * (one[i + 1] - one[i]), abs=3e-5)
    assert two[1] == pytest.approx(-0.01, abs=1e-5) and two[4] == pytest.approx(0.07, abs=1e-5)
    flat = rig(exe, 0.04, 0, 4.5, 1, 1)
    assert flat == pytest.approx([0.01] * 5, abs=1e-5)


def test_the_parallax_has_a_limit(exe: Path) -> None:
    most, free = rig(exe, 0.12, 6, 4.5, 2, 0.15), rig(exe, 0.12, 6, 4.5, 2, 9)
    assert most[4] == pytest.approx(0.15, abs=1e-5)
    assert most[0] / most[4] == pytest.approx(free[0] / free[4], rel=1e-3)  # the same picture, weaker


def test_a_closed_place_is_deeper(exe: Path) -> None:
    room, wide, tight, sky = [float(x) for x in out(exe, "fill")]
    assert 1.6 < room < 2 and 1.05 < wide < 1.2 and tight == 2 and sky == 1


TURN = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum { NVN_STAGE_VS = 0, NVN_STAGE_FS = 1 };
typedef struct { uint64_t serial; uint8_t code; } prog_t;
static int hashed;
static int find_stage(const prog_t *p, int st, const uint8_t **ctl, const uint8_t **code) {
    (void)st;
    *ctl = *code = &p->code;
    return p->code != 0;   // 0: a program without that stage
}
static void nvn2_program_key(const uint8_t *ctl, const uint8_t *code, uint8_t key[32]) {
    static const uint8_t turn[8] = {0x3d, 0x5a, 0xff, 0xd6, 0xf4, 0xac, 0x5a, 0xbc};
    static const uint8_t water[8] = {0x52, 0xbf, 0xdb, 0x19, 0xd2, 0x52, 0xa3, 0xa4};
    (void)ctl;
    hashed++;
    memset(key, 0, 32);
    if (*code == 7) memcpy(key, turn, sizeof turn);
    if (*code == 9) memcpy(key, water, sizeof water);
}
typedef struct { uint64_t serial; int yes; } Known;
enum { KNOWN = 256 };
#include "turn.inc"
int main(void) {
    static const prog_t p[] = {{1, 7}, {2, 5}, {3, 0}, {257, 5}, {0, 7}};
    printf("%d ", turns_round(NULL));
    for (int i = 0; i < 5; i++) printf("%d ", turns_round(&p[i]));   // 257 takes 1's place
    int n = hashed;
    // one value a printf: the compiler picks the order a call's arguments run in (Windows: the last one first)
    printf("%d ", turns_round(&p[0]));
    printf("%d ", turns_round(&p[0]));
    printf("%d ", hashed - n);
    static const prog_t water = {4, 9};
    printf("%d %d %d %d", vk_st_mirrors(&water), vk_st_mirrors(&water), vk_st_mirrors(&p[0]), turns_round(&water));
    return 0;
}
"""


def test_a_mirrored_race_and_water_are_told_by_their_programs(tmp_path: Path) -> None:
    names = ("static int prog_is(", "static int turns_round(", "int vk_st_mirrors(")
    cut = "\n".join(srccut.function(EXEC / "vk_stereo.c", n) for n in names)
    assert out(srccut.build(tmp_path, TURN, {"turn.inc": cut})) == list("0100001111100")


NEAR = r"""
#include <stdint.h>
#include <stdio.h>
enum { NVN_DEPTH_FUNC_LESS = 2, NVN_DEPTH_FUNC_EQUAL = 3 };
typedef struct { int depth_fmt; struct { unsigned dt : 1, dw : 1, df : 4; } ds; struct { unsigned offset_en : 3; } poly; } VkPipeState;
static struct { int near_on; } S;
#include "near.inc"
int main(void) {
    static const VkPipeState s[] = {{1, {1, 1, 2}}, {1, {1, 0, 3}}, {1, {1, 0, 2}}, {1, {0, 1, 2}}, {0, {1, 1, 2}},
                                    {1, {1, 1, 2}, {4}}};
    for (S.near_on = 1; S.near_on >= 0; S.near_on--)
        for (int i = 0; i < 6; i++) printf("%d ", vk_st_keeps_near(&s[i]));
    return 0;
}
"""


def test_solid_draws_are_not_cut_near(tmp_path: Path) -> None:
    cut = srccut.function(EXEC / "vk_stereo.c", "int vk_st_keeps_near(")
    assert out(srccut.build(tmp_path, NEAR, {"near.inc": cut})) == list("110000000000")


TWO_EYES = r"""
#include <stdint.h>
#include <stdio.h>
typedef struct { int id; } tex_t;
enum { VK_ST_OFF, VK_ST_SBS, VK_ST_VR = 5 };
static struct { int nbox, nview, on; float head; } S;
static float head;   /* what the headset knows of the scene's camera */
static int drops, gone;
static float head_eyes(const tex_t *t) { (void)t; return head; }
static void vk_st_hud_plan_begin(void) {}
static void vk_st_pics_drop(void) { drops++; }
static void vk_st_hud_drop(void) {}
static void vk_tmp_one_eye(void) {}
static void vk_st_pic_gone(const tex_t *t) { gone += t->id; }
#include "two.inc"
static void step(int mode, int scene, const tex_t *last) {
    int two = two_eyes(mode, scene, last);
    printf("%d%d%d ", two, drops, gone);
}
int main(void) {
    static const tex_t canvas = {1};
    head = 0.03f;
    step(VK_ST_VR, 1, &canvas);    /* a race's frame */
    step(VK_ST_VR, 0, NULL);       /* the simulations after it */
    step(VK_ST_VR, 0, &canvas);    /* a picture without a scene: a menu */
    head = 0;
    step(VK_ST_VR, 1, &canvas);    /* the flyover: a camera of the game's */
    step(VK_ST_SBS, 1, &canvas);   /* without a headset, any scene */
    one_eye(NULL);                 /* 3D turned off */
    printf("%d", drops);
    return 0;
}
"""


def test_two_eyes_until_another_camera(tmp_path: Path) -> None:
    """1.8.0, 26/12/2026: the submissions after the scene's dropped the eyes' pictures, and the headset went dark in the race."""
    cut = "\n".join(srccut.function(EXEC / "vk_stereo.c", n) for n in ("static void one_eye(", "static int two_eyes("))
    assert out(srccut.build(tmp_path, TWO_EYES, {"two.inc": cut})) == ["100", "000", "001", "002", "102", "1"]


BEGINS = r"""
#include <stdint.h>
#include <stdio.h>
#include "begins.inc"
int main(void) {
    static const struct { int w, h, of_w, of_h, nview; } c[] = {
        {640, 360, 320, 360, 2}, {640, 360, 316, 356, 2},     /* an item's effects over two players' views, 1.9.0 */
        {640, 360, 320, 180, 4}, {640, 360, 316, 176, 3},     /* over four, and three */
        {640, 360, 0, 0, 0}, {640, 360, 320, 360, 1},         /* the scene: the first, and after a menu's model */
        {1920, 1080, 512, 512, 2},                            /* after two of them */
        {320, 360, 320, 360, 1}, {128, 128, 0, 0, 0}};        /* the second player's view; a probe */
    for (unsigned i = 0; i < sizeof c / sizeof *c; i++)
        printf("%d ", scene_begins((uint64_t)c[i].w * (uint64_t)c[i].h, (uint64_t)c[i].of_w * (uint64_t)c[i].of_h, c[i].nview));
    return 0;
}
"""


def test_a_split_screens_scene_begins_at_the_first_view(tmp_path: Path) -> None:
    """#1564: with an item in use the right eye began at the pass over both players' views, and was black but for it."""
    cut = srccut.function(EXEC / "vk_stereo.c", "static int scene_begins(")
    assert out(srccut.build(tmp_path, BEGINS, {"begins.inc": cut})) == list("000011100")


BORROW = r"""
#include <stdint.h>
#include <stdio.h>
typedef struct { int image, format; } VkTexImage;
enum { PICS = 4 };
static struct Pic { int canvas, img, fmt; uint32_t w, h; int eyes; uint64_t used; } pic[PICS] = {
    {1, 11, 7, 1280, 720, 3, 5}, {2, 12, 7, 1280, 720, 3, 4}, {3, 13, 7, 640, 720, 3, 1}, {4, 0, 7, 1280, 720, 0, 0}};
#include "borrow.inc"
int main(void) {
    const VkTexImage t = {9, 7}, other = {9, 8};
    struct Pic *p = borrow(&t, 1280, 720);
    printf("%d %d %d ", p->img, p->canvas, p->eyes);
    printf("%d %d", borrow(&other, 1280, 720) != NULL, borrow(&t, 1920, 1080) != NULL);
    return 0;
}
"""


def test_pictures_borrowed_without_memory(tmp_path: Path) -> None:
    cut = srccut.function(EXEC / "vk_stereo_pic.c", "static struct Pic *borrow(")
    assert out(srccut.build(tmp_path, BORROW, {"borrow.inc": cut})) == ["12", "9", "0", "0", "0"]


def test_automatic_convergence(exe: Path) -> None:
    assert out(exe, "auto") == ["8.00", "0.25", "1", "1.00", "1", "1", "1", "0.25", "1", "1", "0"]
