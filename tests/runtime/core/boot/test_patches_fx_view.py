"""The effects' view copied to the GPU by the host (runtime/core/boot/patches.c host_fx_view), cut from the source: the
game's memcpy it stands in for marked the pages it wrote, so the host's copy marks them too, after its last write
(MKW_PAGE_MARKS): at 16:9, on a wide output and when the copy is widened for a screen effect. In the screen effects'
group a set in the world (the embers of issue #718) is drawn with the game's view and a screen effect (the rainbow of
issue #425) with the widened one, in any order and in the same group.

Usage: uv run pytest tests/runtime/core/boot/test_patches_fx_view.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[4] / "runtime/core/boot/patches.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define LD64(a) (*(uint64_t *)(uintptr_t)(a))
enum { ALLOC = 0x200, BIND = 0x300, HOOK = 0xa0, FN = 0x400 };
typedef struct { uint64_t x[31], sp; } Cpu;
typedef struct {
    uint64_t fx_group_lr, fx_screen_group, fx_view_alloc, fx_view_bind; int fx_group_frame, fx_group_word, fx_set_hook;
} RtVersion;
static RtVersion version = {0x100, 7, ALLOC, BIND, 1, 3, HOOK};
static const RtVersion *rt_version(void) { return &version; }
static uint64_t rt_main_addr(uint64_t a) { return a; }
static uint64_t frame_step_ticks(void) { return 0; }
static int seqwatch_probe(void) { return 0; }
static const char *cfg_get(const char *k) { (void)k; return NULL; }
#define rt_log(...) ((void)0)
static float aspect_scale, src[148], dst[148], second[148], at_mark[148];
static int marks, full, wrong, returned;   // returned: the last copy gave its destination back, as memcpy
static uint64_t mark_at, mark_n, bound[5];
static void mem_mark(uint64_t a, uint64_t n) {
    marks++, mark_at = a, mark_n = n;
    if (a == (uint64_t)(uintptr_t)dst) memcpy(at_mark, dst, sizeof dst);
}
// the game's allocator (context, &{address, pool}, size) and bind (command buffer, slot, stage, &{address, pool}, size)
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) {
    uint64_t a[8] = {0};
    va_list ap;
    va_start(ap, n);
    for (int i = 0; i < n; i++) a[i] = va_arg(ap, uint64_t);
    va_end(ap);
    for (int i = 0; i < 19; i++) c->x[i] = 0xdead;   // what a guest call may clobber
    if (fn == ALLOC) {
        if (a[2] != sizeof second) wrong++;
        LD64(a[1]) = (uint64_t)(uintptr_t)second, LD64(a[1] + 8) = 9;
        return c->x[0] = full ? 0 : (uint64_t)(uintptr_t)second;
    }
    if (fn != BIND || a[0] != 0xcb || a[1] != 5 || (a[2] != 0 && a[2] != 4) || a[4] != sizeof second) wrong++;
    else bound[a[2]] = LD64(a[3]);
    return c->x[0] = 0;
}
#include "fx.inc"

static uint64_t f2[4] = {0, 0x100}, f1[4], stack[8], ctx[2][0x828 / 8], sys[32];
static Cpu c;
static void view(uint64_t group, uint64_t binds) {
    // the frame records: the copy's caller, whose return address is the group draw's, with the group beside it
    f1[0] = (uint64_t)(uintptr_t)f2, f1[3] = group;
    c = (Cpu){.x = {(uint64_t)(uintptr_t)dst, (uint64_t)(uintptr_t)src, sizeof dst}, .sp = (uint64_t)(uintptr_t)(stack + 8)};
    c.x[19] = 0xcb, c.x[20] = (uint64_t)(uintptr_t)sys, c.x[21] = binds, c.x[24] = 1;
    c.x[29] = (uint64_t)(uintptr_t)f1;
    sys[0x98 / 8] = (uint64_t)(uintptr_t)ctx;
    ctx[1][0x780 / 8] = (uint64_t)(uintptr_t)dst, ctx[1][0x788 / 8] = 9;
    bound[0] = bound[4] = (uint64_t)(uintptr_t)dst;   // what the game binds after the copy
    host_fx_view(&c);
    returned = c.x[0] == (uint64_t)(uintptr_t)dst;
}
// one set's draw, as main+0x17b5920 starts it: the x scale its shaders read, over the game's
static float set(const char *name) {
    static struct { char head[16], name[64]; } res;
    static uint64_t handle[1], es[4], arg[2];
    snprintf(res.name, sizeof res.name, "%s", name);
    handle[0] = (uint64_t)(uintptr_t)&res, es[2] = (uint64_t)(uintptr_t)handle, arg[0] = (uint64_t)(uintptr_t)es;
    if (sys[HOOK / 8] == FN) {
        c.x[0] = (uint64_t)(uintptr_t)arg;
        host_fx_set(&c);
        if (c.x[0] != 1) wrong++;
    }
    if (bound[0] != bound[4] || c.sp != (uint64_t)(uintptr_t)(stack + 8) || c.x[19] != 0xcb) wrong++;
    const float *v = (const float *)(uintptr_t)bound[0];
    return v[16] / src[16];
}
int main(int argc, char **argv) {
    aspect_scale = strtof(argv[1], NULL);
    for (int i = 0; i < 148; i++) src[i] = (float)(i + 1);
    const char *how = argv[2];
    if (!strcmp(how, "copy")) {
        version.fx_view_bind = 0;   // one view
        view(strtoull(argv[3], NULL, 0), 1);
        printf("%d %d %d %g\n", marks, mark_at == (uint64_t)(uintptr_t)dst && mark_n == sizeof dst,
               !memcmp(at_mark, dst, sizeof dst), dst[16] / src[16]);
        return 0;
    }
    fx_set_fn = FN;
    if (!strcmp(how, "full")) full = 1;
    if (!strcmp(how, "taken")) sys[HOOK / 8] = 0x500;
    view(7, strcmp(how, "unbound") != 0);
    if (argc == 3) return printf("%d\n", returned), 0;
    for (int i = 3; i < argc; i++) {
        if (!strcmp(argv[i], "world")) view(2, 1);
        else if (!strcmp(argv[i], "twin")) ctx[1][0x780 / 8] = bound[0] = bound[4] = (uint64_t)(uintptr_t)src;
        else printf("%g ", set(argv[i]));
    }
    int inverse = second[64] == src[64] / aspect_scale && second[80] == src[80] / aspect_scale && second[20] == src[20];
    printf("%d %d %d %llx\n", wrong, marks, inverse, (unsigned long long)sys[HOOK / 8]);
    return 0;
}
"""
EMBERS, RAINBOW, DASH = "Drv_Env_AirshipFortress", "Drv_SurvivalScreenEffect", "Drv_DashScreen_2"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "#define FX_VIEW_BYTES", "static int has_set(")
    return srccut.build(tmp_path_factory.mktemp("fx"), HARNESS, {"fx.inc": cut})


@pytest.mark.parametrize(("scale", "group", "widened"), [("1", "7", "1"), ("1.5", "2", "1"), ("1.5", "7", "1.5")])
def test_the_copy_marks_its_pages_after_its_last_write(exe: Path, scale: str, group: str, widened: str) -> None:
    r = srccut.run(exe, scale, "copy", group)
    assert r.stdout.split() == ["1", "1", "1", widened], r.stderr


def test_the_embers_keep_the_games_view_and_the_rainbow_the_widened_one(exe: Path) -> None:
    r = srccut.run(exe, "2", "both", EMBERS, RAINBOW, EMBERS, DASH, RAINBOW)
    assert r.stdout.split() == ["1", "2", "1", "2", "2", "0", "2", "1", "400"], r.stderr


def test_the_next_group_keeps_its_own_view(exe: Path) -> None:
    """After another group's view copy, by this function or by a twin that takes its own buffer, nothing is rebound."""
    for over in ("world", "twin"):
        r = srccut.run(exe, "2", "both", RAINBOW, over, RAINBOW)
        assert r.stdout.split()[:3] == ["2", "1", "0"], (over, r.stdout, r.stderr)


@pytest.mark.parametrize("how", ["full", "taken", "unbound"])
def test_without_a_second_view_the_group_is_widened_as_one(exe: Path, how: str) -> None:
    """No memory left for it, the callback's slot used by the game, or a copy that binds nothing: the rainbow first."""
    r = srccut.run(exe, "2", how, RAINBOW, EMBERS)
    assert r.stdout.split()[:3] == ["2", "2", "0"], r.stderr


@pytest.mark.parametrize("scale", ["1", "2"])
@pytest.mark.parametrize("how", ["both", "full", "taken", "unbound"])
def test_the_copy_returns_its_destination_as_memcpy(exe: Path, scale: str, how: str) -> None:
    """The second view's allocation left its buffer in x0, or null when there was no memory for it."""
    r = srccut.run(exe, scale, how)
    assert r.stdout.split() == ["1"], r.stderr


def test_nothing_changes_at_16_9(exe: Path) -> None:
    r = srccut.run(exe, "1", "both", EMBERS, RAINBOW)
    assert r.stdout.split()[:4] == ["1", "1", "0", "1"], r.stderr
