"""In 3D the game's view volume reaches as far as either eye sees (runtime/core/boot/stereo_cull.c, whole, with a view made
as the game makes it):

- at no distance between the eyes the volume is the game's own, by the numbers of a camera in a race (1.9.0)
- every point an eye sees is inside, near and far, on both sides, with an off-centre projection too; nothing much else is
- the world's planes, their copies, the corners and the box say the same; doing it twice changes nothing
- the hook runs the game's method first with its arguments, and leaves the volume in 2D, at another stage, for another class
- in 2D nothing is touched and nothing logged: the slot changes with the first picture in 3D, once,
  in a page opened for that write alone
- the slot is left alone when it holds another function, on a version without the addresses and with MKW_STEREO_CULL=0

Usage: uv run pytest tests/runtime/core/boot/test_stereo_cull.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/core/boot/stereo_cull.c"

HARNESS = r"""
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint64_t x[31]; } Cpu;
typedef struct { const char *display; uint64_t cull_view_slot, cull_view_fn, view_volume_class; } RtVersion;
#define LD32(a) (*(const uint32_t *)(uintptr_t)(a))
#define LD64(a) (*(const uint64_t *)(uintptr_t)(a))
enum { METHOD = 0x40, CLASS = 0x80, PAGE = 0x7000 };
static uint64_t mem[64];
static RtVersion version = {"1.9.0", 8, METHOD, CLASS};
static void (*host)(Cpu *);
static float apart, conv_now = 8;
static int called;
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t off) { return off ? (uint64_t)(uintptr_t)mem + off : 0; }
static int rt_knob(const char *n, const char *def) {
    const char *e = getenv("CULL");
    return !strcmp(n, "STEREO_CULL") && atoi(e ? e : def);
}
#define RT_KNOB_ON(mode) (mode)
enum { PLAT_PROT_NONE, PLAT_PROT_READ, PLAT_PROT_RW };
static int prot = PLAT_PROT_READ, opened;
static uint64_t open_was, shut_was;   // what the slot held as its page was opened and shut
static int plat_mem_state(uint64_t a, uint64_t limit, uint64_t *end) { return (void)a, *end = limit, prot; }
static int plat_mem_protect(uint64_t a, uint64_t n, int to) {
    if (a & 0xfff || n != 0x1000 || (uint64_t)(uintptr_t)&mem[1] - a >= n) return 0;
    if (to == PLAT_PROT_RW) open_was = mem[1], opened++;
    else shut_was = mem[1];
    return prot = to, 1;
}
static int logged;
static void rt_log(const char *f, ...) { (void)f, logged++; }
static float vk_st_apart(float *conv) { *conv = conv_now; return apart; }
static void rt_register_host(uint64_t a, void (*fn)(Cpu *)) { host = a - PAGE < 0x1000 ? fn : NULL; }
static void rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list a;
    va_start(a, n);
    uint64_t x0 = va_arg(a, uint64_t), x1 = va_arg(a, uint64_t), x2 = va_arg(a, uint64_t), x3 = va_arg(a, uint64_t);
    va_end(a);
    called = fn == rt_main_addr(METHOD) && n == 4 && x0 == 11 && x1 == c->x[1] && x2 == 33 && x3 == c->x[3];
    memset(c, 0xff, sizeof *c);
}

#include "stereo_cull.inc"

enum { CAMS = 28 };   // as many as 1.9.0 has
static float buf[CAMS][ENTRY / 4];
static float p02;
// a camera turned about two axes, as the game leaves it (the sides' values are wrong on purpose where the code makes them)
static void camera(float *e, float junk) {
    for (int i = 0; i < ENTRY / 4; i++) e[i] = junk;
    float a = .7f, b = -.3f, ca = cosf(a), sa = sinf(a), cb = cosf(b), sb = sinf(b);
    float iv[12] = {ca, sa * sb, sa * cb, -2586, 0, cb, -sb, 254, -sa, ca * sb, ca * cb, 5133};
    memcpy(e + E_EYE, iv, sizeof iv);
    uint64_t cls = rt_main_addr(CLASS);
    memcpy((char *)e + E_CLASS, &cls, 8);
    float p[16] = {.883f, 0, p02, 0, 0, 1.57f, -.18f, 0, 0, 0, -1.0002f, -2.0002f, 0, 0, -1, 0};
    memcpy(e + E_PROJ, p, sizeof p);
    e[E_ZNEAR] = 1, e[E_ZFAR] = 10000;
    for (int f = 0; f < 2; f++)
        for (int k = 0; k < 4; k++) {
            float z = f ? 10000 : 1, *q = e + (f ? E_FAR : E_NEAR) + 3 * k;
            q[0] = z * ((k < 2 ? -1 : 1) + p02) / .883f, q[1] = z * ((k == 0 || k == 3 ? -1 : 1) - .18f) / 1.57f, q[2] = -z;
        }
}
// how far outside the volume a point of view space is, by the view's planes; the world's must agree
static float outside(const float *e, const float v[3]) {
    float most = -1e9f, w[3];
    for (int i = 0; i < 3; i++) w[i] = e[E_EYE + 4 * i] * v[0] + e[E_EYE + 4 * i + 1] * v[1] + e[E_EYE + 4 * i + 2] * v[2] + e[E_EYE + 4 * i + 3];
    for (int s = 0; s < 2; s++) {
        const float *a = e + E_SIDE + 4 * s, *b = e + E_WORLD + 4 * s, *c = e + E_WORLD2 + 8 * s;
        float x = a[0] * v[0] + a[1] * v[1] + a[2] * v[2] - a[3], y = b[0] * w[0] + b[1] * w[1] + b[2] * w[2] + b[3];
        if (fabsf(x - y) > 2e-6f * (10000 + fabsf(v[2])) * 2 || memcmp(b, c, 12) || b[3] != c[4]) printf("world %g %g ", x, y);
        most = fmaxf(most, x);
    }
    for (int i = 0; i < 3; i++)
        if (w[i] < e[E_BOX + i] - .01f || w[i] > e[E_BOX + 3 + i] + .01f || e[E_BOX2 + i] != e[E_BOX + i] || e[E_BOX2 + 4 + i] != e[E_BOX + 3 + i])
            most = 1e9f;
    return most;
}

int main(int argc, char **argv) {
    const char *s = argc > 1 ? argv[1] : "";
    if (!strcmp(s, "other")) version.cull_view_fn = METHOD + 8;
    if (!strcmp(s, "unknown")) version.cull_view_slot = 0;
    mem[1] = rt_main_addr(METHOD);
    stereo_cull_on();   // (a replayed capture: no game)
    stereo_cull_host(PAGE), stereo_cull_init(PAGE);
    if (mem[1] != rt_main_addr(METHOD) || logged) return 6;
    stereo_cull_on(), stereo_cull_on();
    if (mem[1] == rt_main_addr(METHOD)) { printf("alone %d\n", logged); return 0; }
    if (orig != rt_main_addr(METHOD) || logged) return 7;
    if (opened != 1 || open_was != orig || shut_was != mem[1] || prot != PLAT_PROT_READ) return 8;
    if (mem[1] - PAGE >= 0x1000) return 4;
    if (argc > 2) p02 = (float)atof(argv[2]);
    if (!strcmp(s, "real")) {   // read from the game: the camera, its projection and the world's planes it made of them
        float iv[12] = {.468184f, -.112968f, .87638f, -4232.19f, 0, .991794f, .127846f, 355.936f, -.883631f, -.0598554f, .464342f, 1446.7f};
        float want[2][4] = {{.346973f, .0959655f, .932952f, 84.5959f}, {.966841f, .095697f, -.23677f, 4400.33f}};
        camera(buf[0], 7);
        memcpy(buf[0] + E_EYE, iv, sizeof iv), buf[0][E_PROJ] = .882948f;
        if (!stereo_cull_widen(buf[0], 0, 0)) return 5;
        for (int i = 0; i < 2; i++) {
            const float *w = buf[0] + E_WORLD + 4 * i;
            int near = fabsf(w[3] - want[i][3]) < 1;   // its normals are rounded: half a unit at this distance
            for (int j = 0; j < 3; j++) near &= fabsf(w[j] - want[i][j]) < 3e-4f;
            puts(near ? "same" : "other");
        }
        return 0;
    }
    if (!strcmp(s, "eyes")) {
        float k = (float)atof(argv[3]), c = 8, bad = 0, room = 0;
        camera(buf[0], 7);
        if (!stereo_cull_widen(buf[0], k * c / .883f, k / .883f)) return 5;
        for (float z = 1.01f; z < 9990; z *= 1.31f)
            for (int eye = -1; eye <= 1; eye += 2)
                for (int side = -1; side <= 1; side += 2) {
                    // at the picture's edge, as st_eye (vk_stereo_cam.c) places the eye: ndc x moves by eye k (c / z - 1)
                    float x = z * ((float)side + p02 - (float)eye * k * (1 - c / z)) / .883f;
                    float in[3] = {x * (1 - 1e-4f), -.1f * z, -z};
                    bad = fmaxf(bad, outside(buf[0], in) / z);
                    if (eye == 1) {   // the wider eye there, against the volume's edge
                        float t = (1 + (float)side * p02 + k) / .883f, edge = z * t + k * c / .883f;
                        float y = fmaxf(fabsf(x), fabsf(z * ((float)side + p02 + k * (1 - c / z)) / .883f));
                        room = fmaxf(room, (edge - y) - 2 * k * c / .883f);
                    }
                }
        printf("%s %s\n", bad < 1e-4f ? "in" : "out", room < .02f ? "tight" : "loose");
        memcpy(buf[1], buf[0], sizeof buf[0]);
        stereo_cull_widen(buf[1], k * c / .883f, k / .883f);
        puts(memcmp(buf[0], buf[1], sizeof buf[0]) ? "drifts" : "same");
        float e3[3] = {3 * (1 + 1e-3f) * (1 + p02 + k) / .883f + k * c / .883f + .01f, 0, -3};
        puts(outside(buf[0], e3) > 0 ? "ends" : "open");
        return 0;
    }
    struct { char pad[VIEW_COUNT]; uint32_t n, z; uint64_t e; } view = {"", CAMS, 0, (uint64_t)(uintptr_t)buf};
    static float was[CAMS][ENTRY / 4];
    for (int i = 0; i < CAMS; i++) camera(buf[i], 7);
    memcpy(was, buf, sizeof was);
    apart = !strcmp(s, "2d") ? 0 : .12f;
    if (!strcmp(s, "class")) version.view_volume_class = 8, volume_class = 8;
    if (!strcmp(s, "flat")) buf[0][E_PROJ + 14] = was[0][E_PROJ + 14] = 0, buf[0][E_PROJ + 15] = was[0][E_PROJ + 15] = 1;
    Cpu c = {{11, !strcmp(s, "stage"), 33, (uint64_t)(uintptr_t)&view}};
    host(&c);
    printf("%s %d%d\n", called ? "called" : "lost", !!memcmp(was[0], buf[0], sizeof was[0]), !!memcmp(was[CAMS - 1], buf[CAMS - 1], sizeof was[1]));
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    lines = SOURCE.read_text(encoding="utf-8").splitlines()
    text = "\n".join(line for line in lines if not line.startswith("#include"))
    return srccut.build(tmp_path_factory.mktemp("stereo_cull"), HARNESS, {"stereo_cull.inc": text})


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


def test_the_games_own_numbers(exe: Path) -> None:
    assert out(exe, "real") == ["same", "same"]


@pytest.mark.parametrize("p02", ["0", "0.1"])
@pytest.mark.parametrize("k", ["0", "0.02", "0.12"])
def test_what_an_eye_sees_is_inside(exe: Path, p02: str, k: str) -> None:
    assert out(exe, "eyes", p02, k) == ["in", "tight", "same", "ends"]


@pytest.mark.parametrize(
    ("case", "changed"), [("3d", "11"), ("2d", "00"), ("stage", "00"), ("class", "00"), ("flat", "01")]
)
def test_the_hook(exe: Path, case: str, changed: str) -> None:
    assert out(exe, case) == ["called", changed]


@pytest.mark.parametrize("why", ["other", "unknown"])
def test_the_slot_is_left_alone(exe: Path, why: str) -> None:
    assert out(exe, why) == ["alone", "1"]


def test_switched_off(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CULL", "0")
    assert out(exe, "3d") == ["alone", "0"]
