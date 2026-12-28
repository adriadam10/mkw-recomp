"""Which textures are made ahead of the replay, and when (runtime/gfx/vk/tex/vk_tex_ahead.c), the whole file with its
thread run to the first wait over a script:

- a texture is made once when a bind names it, in the order named, and again only once its slot holds another one.
- the copies recorded go first; what was recorded for the texture queue is sent before the thread sleeps.
- storage the CPU cannot read any more (its pool unmapped) is not touched, and what is read is held until it is done.
- a copy counts only into a sparse texture, its box the one the replay will ask for (vk_exec_xfer.c astc_into_sparse).
- it stays off without a compute queue to spare, and has one thread on a CPU of four logical cores.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_ahead.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_ahead.c"

HARNESS = r"""
#include <setjmp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int PlatMutex, PlatCond, PlatThread;
typedef void (*PlatThreadFn)(void *);
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
enum { NVN_TEXTURE_FLAGS_SPARSE = 4, NVN_TEXTURE_TARGET_2D = 1, NVN_TEXTURE_TARGET_3D = 2 };
typedef struct { struct { int format, flags, target, samples; uint32_t width, height, levels; } d; void *mem; struct { uint64_t size; } L; } tex_t;
typedef struct { uint8_t set_levels, set_layers; uint32_t base_level, min_layer; } view_t;
typedef struct { int32_t xoffset, yoffset, zoffset, width, height, depth; } NVNcopyRegion;
typedef struct { uint8_t astc_bw, astc_bh; } TexVkFormat;
typedef struct { tex_t src; uint32_t level, layer, n, x, y, w, h; } TexCopyAsk;

static _Thread_local int tex_pf_thread;
static int queue = 1, cpus = 24, threads, joined, pins, copies, lost_mem;
static jmp_buf asleep;
static uint32_t mip(uint32_t v, unsigned l) { return v >> l ? v >> l : 1; }
static void plat_thread_background(void) {}
static void tex_par_solo_here(void) {}
static void plat_mutex_lock(PlatMutex *m) { if ((*m)++) printf("locked twice "); }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static void plat_cond_signal(PlatCond *c) { ++*c; }
static void plat_cond_broadcast(PlatCond *c) { ++*c; }
static void plat_cond_wait_ms(PlatCond *c, PlatMutex *m, int ms) { (void)c, (void)ms; --*m; longjmp(asleep, 1); }
static uint32_t plat_cpu_count(void) { return (uint32_t)cpus; }
static PlatThread *plat_thread_new(PlatThreadFn fn, void *arg, const char *name) { static PlatThread t[8]; (void)fn, (void)arg, (void)name; return &t[threads++]; }
static void plat_thread_join(PlatThread *t) { (void)t; joined++; }
static void rt_log(const char *f, ...) { (void)f; }
static int vk_upq_on(void) { return queue; }
static void vk_upq_flush(int over) { printf(over ? "large? " : "send "); }
static void tex_copy_expire(void) {}
static void tex_copy_stop(void) { printf("let go after%d ", joined); }
static int tex_copy_next(void) { return copies ? printf("copy "), copies-- : 0; }
static int tex_copy_asked(const TexCopyAsk *c) {
    printf("%u.%u+%u@%u,%u:%ux%u ", c->level, c->layer, c->n, c->x, c->y, c->w, c->h);
    copies++;
    return 1;
}
static int tex_vk_format(int f, TexVkFormat *o) { *o = (TexVkFormat){0}; if (f == 1) o->astc_bw = o->astc_bh = 8; return f > 0; }
static int tex_slot_copy(int id, tex_t *t) { *t = (tex_t){.mem = (void *)(uintptr_t)(id * 16), .L = {id == 9 ? 64u << 20 : 100}}; return id != 8; }   // 8: no texture
static int tex_pf_eligible(const tex_t *t, uint64_t max) { return t->mem && t->L.size <= max; }
static int mem_pin_read(uint64_t a, uint64_t n) { (void)a, (void)n; return lost_mem ? 0 : ++pins; }
static void mem_unpin_read(int p) { (void)p; pins--; }
static int tex_pf_make(const tex_t *t, int whole) { printf("make%d%s ", (int)((uintptr_t)t->mem / 16), whole || !pins || !tex_pf_thread ? "?" : ""); return 1; }

#include "ahead.inc"

int main(int argc, char **argv) {
    queue = atoi(argv[1]), cpus = atoi(argv[2]);
    int on = tex_ahead_start();
    if (argc == 3) return printf("%d %d\n", on, threads), 0;
    for (int i = 3; i < argc; i++) {
        char *a = argv[i] + 1;
        uint64_t h[4] = {0};
        switch (argv[i][0]) {
        case 'b':   // a bind: slots, comma apart, each with a sampler in the handle's upper bits
            for (int n = 0; n < 4 && *a; n++) h[n] = strtoull(a, &a, 10), h[n] |= h[n] ? 5ull << 20 : 0, a += *a == ',';
            vk_tex_named(h, 4);
            break;
        case 'r': vk_tex_named_reset(atoi(a)); break;   // the slot is registered again
        case 'u': lost_mem = 1; break;
        case 'g': if (!setjmp(asleep)) ahead_main(NULL); break;
        case 'q': vk_tex_ahead_stop(), printf("joined%d ", joined), ahead_main(NULL); break;
        case 'm': for (int k = 0; k < atoi(a); k++) h[0] = (uint64_t)k + 1, vk_tex_named(h, 1); printf("queued%u ", A.n); break;
        case 'c': {   // FORMAT.DSTFLAGS.TARGET.SAMPLES.VIEW:x.y.z.w.h.d over a 256x128 texture of 5 levels
            int f, fl, tg, sm, v;
            NVNcopyRegion r;
            sscanf(a, "%d.%d.%d.%d.%d:%d.%d.%d.%d.%d.%d", &f, &fl, &tg, &sm, &v, &r.xoffset, &r.yoffset, &r.zoffset, &r.width, &r.height, &r.depth);
            tex_t s = {{f, 0, tg, sm, 256, 128, 5}, (void *)16, {100}}, d = {{f, fl, 1, 1, 8192, 8192, 1}, (void *)32, {0}};
            view_t view = {1, 1, (uint32_t)v, 7};
            vk_tex_copy_named(&s, &d, &view, v >= 0, &r);
            break;
        }
        }
    }
    if (pins || A.lock) printf("left open ");
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").partition('#include "platform/platform.h"\n')[2]
    return srccut.build(tmp_path_factory.mktemp("ahead"), HARNESS, {"ahead.inc": body})


def run(exe: Path, *args: str, queue: int = 1, cpus: int = 24) -> str:
    r = srccut.run(exe, str(queue), str(cpus), *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_threads(exe: Path) -> None:
    assert run(exe) == "1 3"
    assert run(exe, cpus=4) == "1 1"
    assert run(exe, queue=0) == "0 0"


def test_a_texture_is_made_once_when_a_bind_names_it(exe: Path) -> None:
    assert run(exe, "b3,0,1", "b1,3,2", "g", "b1,2,3", "g") == "make3 make1 make2 send send"


def test_a_slot_with_another_texture_is_named_again(exe: Path) -> None:
    assert run(exe, "b3", "g", "r3", "b3", "g") == "make3 send make3 send"


def test_copies_go_first(exe: Path) -> None:
    assert run(exe, "b1,2", "c1.4.1.1.-1:0.0.0.0.0.0", "g") == "0.0+1@0,0:256x128 copy send make1 make2 send"


def test_what_cannot_be_read_or_is_no_texture_is_left(exe: Path) -> None:
    assert run(exe, "b8,9,1", "g") == "make1 send"  # an empty slot, 64 MiB of storage
    assert run(exe, "b1,2", "u", "g") == "send"


def test_a_full_queue_leaves_the_rest_to_the_replay(exe: Path) -> None:
    assert run(exe, "m65540").startswith("queued65536")


def test_nothing_is_named_with_it_off(exe: Path) -> None:
    assert run(exe, "b1", "r1", "c1.4.1.1.-1:0.0.0.0.0.0", queue=0) == ""


def test_it_stops_with_work_left(exe: Path) -> None:
    assert run(exe, "b1,2", "q", "b3") == "let go after3 joined3"  # its threads gone first


@pytest.mark.parametrize(
    ("copy", "asked"),
    [
        ("1.4.1.1.-1:8.16.2.32.24.3", "0.2+3@8,16:32x24"),
        ("1.4.1.1.2:0.0.1.0.0.0", "2.8+1@0,0:64x32"),  # the view's level and layer, the whole level
        ("2.4.1.1.2:8.8.0.8.8.1", "0.0+0@0,0:0x0"),  # not ASTC: the whole source, whatever the box
        ("1.0.1.1.-1:0.0.0.0.0.0", ""),  # not into a sparse texture
        ("1.4.2.1.-1:0.0.0.0.0.0", ""),  # 3D
        ("1.4.1.4.-1:0.0.0.0.0.0", ""),  # multisampled
        ("0.4.1.1.-1:0.0.0.0.0.0", ""),  # no such format
        ("1.4.1.1.5:0.0.0.0.0.0", ""),  # a level it lacks
        ("1.4.1.1.-1:200.0.0.64.8.1", ""),  # past its edge
    ],
)
def test_the_copy_asked_for(exe: Path, copy: str, asked: str) -> None:
    assert run(exe, f"c{copy}") == asked


def test_it_stops_before_what_its_threads_ask_goes() -> None:
    down = srccut.function(ROOT / "runtime/gfx/vk/device/vk_backend.c", "void vk_backend_shutdown(")
    assert down.index("vk_tex_ahead_stop();") < down.index("vk_present_drain();") < down.index("vk_sync_shutdown();")
