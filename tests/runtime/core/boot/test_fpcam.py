"""The first-person race camera (runtime/core/boot/fpcam.c, MKW_FPCAM, #1133): the view packet made from the kart's
frame, cut from the real source, and the fpcam sites of the three patch tables against version.c, without a game.
"""

import math
import re
import pytest

import srccut

ROOT = srccut.ROOT
SOURCE = ROOT / "runtime/core/boot/fpcam.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>
/*CONSTANTS*/
typedef struct { float up, ahead, pitch; } FpcamSeat;
#include "packet.inc"
int main(int argc, char **argv) {
    float v[24];   /* rot 9, pos 3, packet 9, seat 3 */
    for (int i = 0; i < 24 && i + 1 < argc; i++) v[i] = strtof(argv[i + 1], 0);
    FpcamSeat seat = {v[21], v[22], v[23]};
    fpcam_packet(v, v + 9, &seat, v + 12);
    for (int i = 12; i < 21; i++) printf("%.6f ", v[i]);
    printf("\n");
}
"""


def constants(text: str) -> str:
    return "".join(f"#define {m[0]} {m[1]}\n" for m in re.findall(r"#define (LOOK_AHEAD) (\S+)", text))


@pytest.fixture(scope="module")
def packet(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("fpcam")
    cut = srccut.function(SOURCE, "void fpcam_packet(")
    harness = HARNESS.replace("/*CONSTANTS*/\n", constants(SOURCE.read_text()))
    exe = srccut.build(tmp, harness, {"packet.inc": cut}, flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))

    def run(rot, pos, pk, seat=(1.15, 0.3, 0.0)):
        out = srccut.run(exe, *(str(x) for x in [*rot, *pos, *pk, *seat])).stdout.split()
        return [float(x) for x in out]

    return run


def yaw(deg):
    """Column-major rotation about the up axis: columns right, up, forward."""
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [c, 0, -s, 0, 1, 0, s, 0, c]


@pytest.mark.parametrize("deg", [0, 90, 211])
def test_eye_in_the_seat_looking_ahead(packet, deg):
    rot, pos = yaw(deg), [100.0, 5.0, -40.0]
    fwd, up = rot[6:9], rot[3:6]
    # The game's chase eye, 4.15 behind and 0.8 above (VehicleCameraBase's PosLocalNormal)
    chase = [pos[i] + up[i] * 0.8 - fwd[i] * 4.15 for i in range(3)]
    out = packet(rot, pos, [*chase, *pos, *up])
    eye, at, upv = out[0:3], out[3:6], out[6:9]
    assert math.dist(eye, pos) < 2, "the eye is in the kart, not behind it"
    look = [at[i] - eye[i] for i in range(3)]
    assert sum(look[i] * fwd[i] for i in range(3)) > 0.99 * math.hypot(*look), "it looks along the kart"
    assert upv == pytest.approx(up, abs=1e-6)


def test_look_back_keeps_the_seat_and_turns_round(packet):
    rot, pos = yaw(30), [0.0, 0.0, 0.0]
    fwd, up = rot[6:9], rot[3:6]
    back_eye = [up[i] * 1.7 + fwd[i] * 4.1 for i in range(3)]   # PosLocalBack: ahead of the kart
    out = packet(rot, pos, [*back_eye, *pos, *up])
    eye, at = out[0:3], out[3:6]
    assert math.dist(eye, pos) < 2
    assert sum((at[i] - eye[i]) * fwd[i] for i in range(3)) < 0, "the look-back view looks behind the kart"


def page_of(table: str) -> int:
    """The patch page from the table's vertplus site (a bl to page + 0xf30)."""
    m = re.search(r"^site vertplus main ([0-9a-f]+) \w+ ([0-9a-f]+)", table, re.M)
    return bl_target(int(m[1], 16), int(m[2], 16)) - 0xF30


def bl_target(site: int, word: int) -> int:
    assert word >> 26 == 0b100101, f"{word:#x} is not a bl"
    imm = word & 0x3FFFFFF
    return site + ((imm - (1 << 26)) if imm & (1 << 25) else imm) * 4


@pytest.mark.parametrize("table,row", [("patches-mkw.txt", 100), ("patches-mkw-180.txt", 180), ("patches-mkw-190.txt", 190)])
def test_sites_call_the_setter_and_go_to_the_host(table, row):
    text = (ROOT / "recomp" / table).read_text()
    version = (ROOT / "runtime/core/boot/version.c").read_text()
    blocks = re.split(r"\n        \.number = ", version)
    block = next(b for b in blocks if b.startswith(f"{row},"))
    field = lambda name: int(re.search(rf"\.{name} = (0x[0-9a-f]+)", block)[1], 16)  # noqa: E731
    setter, shake = field("fpcam_set_view"), field("fpcam_shake_fn")
    assert field("fpcam_kart_pos") and field("fpcam_shake_clear")
    sites = re.findall(r"^site fpcam main ([0-9a-f]+) ([0-9a-f]+) ([0-9a-f]+)", text, re.M)
    assert len(sites) == 3, "the chase camera's two setView calls and the blender's shakes"
    assert re.search(r"^set fpcam MKW_FPCAM_PATCH 1", text, re.M)
    src = SOURCE.read_text()
    host = {k: int(re.search(rf"#define {k} (0x[0-9a-f]+)", src)[1], 16) for k in ("FPCAM_HOST", "FPCAM_SHAKE_HOST")}
    calls = {}
    for at, orig, repl in sites:
        at = int(at, 16)
        calls[bl_target(at, int(orig, 16))] = bl_target(at, int(repl, 16)) - page_of(text)
    assert calls == {setter: host["FPCAM_HOST"], shake: host["FPCAM_SHAKE_HOST"]}


OWNER_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef struct { uint64_t x[32]; } Cpu;
static uint8_t heap[0x400];
static int mem_guest_readable(uint64_t a, uint64_t n) {
    return a >= (uint64_t)(uintptr_t)heap && a + n <= (uint64_t)(uintptr_t)heap + sizeof heap;
}
#include "owner.inc"
int main(void) {
    uint64_t owner = (uint64_t)(uintptr_t)(heap + 0x100);
    *(uint32_t *)(heap + 0x118) = 1;   /* the owner's player */
    Cpu c = {0};
    c.x[8] = owner;                    /* the first call: x8 holds it */
    printf("%d ", owner_of(&c, 1) == owner);
    c.x[8] = 0x1234;                   /* the second call on 1.8.0: x8 is something else */
    printf("%d ", owner_of(&c, 1) == owner);
    printf("%d\n", owner_of(&c, 2) == 0);   /* another player: none known */
}
"""


def test_owner_from_x8_then_kept_per_player(tmp_path):
    """x19 (the camera) is a C local of the lifted caller, not in Cpu: fpcam1 (07/12/2026) read a stale x19 and kept
    the chase view. The owner comes from x8 at the first call and is kept for the second."""
    cut = srccut.between(SOURCE, "#define PLAYERS", "// The VR headset's immersive view")
    exe = srccut.build(tmp_path, OWNER_HARNESS, {"owner.inc": cut}, flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))
    assert srccut.run(exe).stdout.split() == ["1", "1", "1"]


VR_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static uint64_t now = 5000000000ull;
static float pk[9];
#define rt_log(...) ((void)0)
/* as the real one: 1 for the heap and the alias region only, and the packet is on the caller's stack (26/12/2026: a
   test of it here kept the headset from ever turning the camera) */
__attribute__((unused)) static int mem_guest_readable(uint64_t a, uint64_t n) { (void)a, (void)n; return 0; }
static int vr_immersive(void) { return 1; }
static uint64_t kern_now_ns(void) { return now; }
static uint64_t gfx_frame_next(void) { return 7; }
static int vr_head_view(uint64_t frame, float p[9]) { p[0] = (float)frame; return 1; }
#include "vr.inc"
static float call(uint32_t player) {
    pk[0] = 1;
    vr_view(player, (uint64_t)(uintptr_t)pk);
    return pk[0];
}
int main(void) {
    float a = call(0), b = call(1), c = call(0);
    now += 2000000000ull;
    float d = call(0);
    printf("%g %g %g %g\n", a, b, c, d);
}
"""


def test_head_turns_the_only_players_view(tmp_path):
    """In split screen no view follows the head (several pictures around one player): from the second player's first
    camera until a second without one."""
    cut = srccut.function(SOURCE, "static void vr_view(")
    exe = srccut.build(tmp_path, VR_HARNESS, {"vr.inc": cut}, flags=("-std=gnu11", "-Wall", "-Wextra", "-Werror"))
    assert srccut.run(exe).stdout.split() == ["7", "1", "1", "7"]


def test_seat_ahead_and_tilted_down(packet):
    """Adrià 07/12/2026: the head in view; the seat goes ahead of it and looks down at the wheel."""
    rot, pos = yaw(0), [0.0, 0.0, 0.0]
    fwd, up = rot[6:9], rot[3:6]
    chase = [up[i] * 0.8 - fwd[i] * 4.15 for i in range(3)]
    out = packet(rot, pos, [*chase, *pos, *up], seat=(1.15, 0.3, -12.0))
    eye, at, upv = out[0:3], out[3:6], out[6:9]
    assert sum(eye[i] * up[i] for i in range(3)) == pytest.approx(1.15, abs=1e-5)
    assert sum(eye[i] * fwd[i] for i in range(3)) == pytest.approx(0.3, abs=1e-5)
    look = [at[i] - eye[i] for i in range(3)]
    pitch = math.degrees(math.asin(sum(look[i] * up[i] for i in range(3)) / math.hypot(*look)))
    assert pitch == pytest.approx(-12, abs=0.01)
    assert sum(look[i] * upv[i] for i in range(3)) == pytest.approx(0, abs=1e-4), "up stays square to the look"
