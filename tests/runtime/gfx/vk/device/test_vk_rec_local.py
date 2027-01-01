"""A chunk thread's own command buffer in packets (MKW_REC_LOCAL), cut from runtime/gfx/vk/device/vk_rec.c with the driver's
calls printing themselves:

- every command of the chunk's command buffer is made once and in order: when the buffer is full, before a call without a
  packet (rec_local_sync, a fallback, rec_suspend) and at the chunk's end; a packet larger than the buffer goes too.
- a command for the recorder thread's command buffer still goes into the ring, on the same thread, and one for any other
  is the caller's; after the end nothing is taken any more.
- a suspended part takes no packets, so calls made directly stay behind the ones before them; resume goes on.
- with the switch off no buffer is taken, and off is the default.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_rec_local.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_rec.c"
HEADER = ROOT / "runtime/gfx/vk/device/vk_rec_int.h"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct Cb *VkCommandBuffer;
struct Cb { char name; };
static struct Cb chunk = {'c'}, ringcb = {'r'}, other = {'o'};
#define RING_WORDS (1u << 12)
#define RT_KNOB_ON(m) (m)
#define rt_fatal(...) (printf(__VA_ARGS__), exit(3))
static int warnings, initializations;
#define rt_log(...) ((void)warnings++)
typedef struct { int called; } PlatOnce;
#define PLAT_ONCE_INIT {0}
static void plat_once(PlatOnce *o, void (*fn)(void *), void *arg) {
    if (!o->called) initializations++, fn(arg), o->called = 1;
}
static const char *knob, *kb_;
static const char *cfg_get(const char *n) { return !strcmp(n, "MKW_REC_LOCAL_KB") ? kb_ : NULL; }
static int rt_knob(const char *n, const char *def) { (void)n; return atoi(knob ? knob : def); }
static VkCommandBuffer rec_cb = &ringcb;
static int rec_live = 1;
#include "local_type.inc"
static void make_call(VkCommandBuffer cb, uint32_t op, void *p) { printf("%c%u:%llu ", cb->name, op, (unsigned long long)*(uint64_t *)p); }
static struct { int mem; } vk_lean;   // vk_lean.h: what the barriers keep count of
#include "local.inc"
static void ring_put(uint32_t op, uint64_t v) { printf("ring%u:%llu ", op, (unsigned long long)v); }

// A command as the wrappers of vk_rec.c and vk_rec_cmds.c make it.
static void cmd(VkCommandBuffer cb, uint32_t op, uint64_t v, size_t bytes) {
    if (!OWNED(cb)) { printf("direct%u:%llu ", op, (unsigned long long)v); return; }
    if (!rec_l.on) { ring_put(op, v); return; }
    uint64_t *a = rec_local_put(op, bytes);
    memset(a, 0xAB, bytes);
    a[0] = v, a[bytes / 8 - 1] = v;
}

int main(int argc, char **argv) {
    const char *t = argv[1];
    (void)argc;
    knob = strcmp(t, "default") ? "1" : NULL, kb_ = "4";   // 512 words
    if (!strcmp(t, "size")) {
        kb_ = argc > 2 ? argv[2] : NULL;
        for (int i = 0; i < 2; i++) {
            rec_local_begin(&chunk);
            rec_local_end();
        }
        printf("%u %d %d", rec_l.cap / 128, warnings, initializations);
        return 0;
    }
    rec_local_begin(&chunk);
    if (!strcmp(t, "order") || !strcmp(t, "default")) {
        for (uint64_t i = 0; i < 3; i++) cmd(&chunk, 1, i, 8);
        printf("| ");
        rec_local_end();
        cmd(&chunk, 1, 9, 8);
    } else if (!strcmp(t, "full")) {   // 101 words each: the sixth does not fit
        for (uint64_t i = 0; i < 6; i++) printf("<%llu> ", (unsigned long long)i), cmd(&chunk, 2, i, 800);
        rec_local_end();
    } else if (!strcmp(t, "large")) {
        cmd(&chunk, 1, 1, 8), cmd(&chunk, 3, 2, 8000), cmd(&chunk, 1, 3, 8);
        printf("| ");
        rec_local_end();
    } else if (!strcmp(t, "others")) {
        cmd(&chunk, 1, 1, 8), cmd(&ringcb, 1, 2, 8), cmd(&other, 1, 3, 8), cmd(&chunk, 1, 4, 8);
        printf("| ");
        rec_local_end();
    } else if (!strcmp(t, "sync")) {
        cmd(&chunk, 1, 1, 8);
        rec_local_sync();
        printf("execute ");
        cmd(&chunk, 1, 2, 8);
        rec_local_end();
    } else if (!strcmp(t, "suspend")) {
        cmd(&chunk, 1, 1, 8);
        int saved = rec_suspend();
        cmd(&chunk, 1, 2, 8), cmd(&ringcb, 1, 3, 8);
        rec_resume(saved);
        cmd(&chunk, 1, 4, 8), cmd(&ringcb, 1, 5, 8);
        printf("| ");
        rec_local_end();
    }
    printf("\n");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "local_type.inc": srccut.between(HEADER, "typedef struct {\n    VkCommandBuffer cb, held;", "#define A8("),
        "local.inc": srccut.between(SOURCE, "_Thread_local RecLocal rec_l;", "PlatThread *vk_rec_thread(")
        + "static void rec_drain(void) {}\n"
        + srccut.function(SOURCE, "int rec_suspend(")
        + srccut.function(SOURCE, "void rec_resume("),
    }
    return srccut.build(tmp_path_factory.mktemp("rec_local"), HARNESS, cuts)


@pytest.mark.parametrize("kb", [None, "", "4", "4096", "128", "3", "4097", "-1", "4x", "+5abc", "9" * 100])
def test_size_is_checked_once(exe: Path, kb: str | None) -> None:
    result = srccut.run(exe, "size", *([kb] if kb is not None else []))
    valid = kb in ("4", "4096", "128")
    assert result.returncode == 0
    assert result.stdout == f"{kb if valid else 32} {int(bool(kb) and not valid)} 1"


@pytest.mark.parametrize(
    ("what", "calls"),
    [
        ("order", "| c1:0 c1:1 c1:2 direct1:9"),
        ("default", "direct1:0 direct1:1 direct1:2 | direct1:9"),
        ("full", "<0> <1> <2> <3> <4> <5> c2:0 c2:1 c2:2 c2:3 c2:4 c2:5"),
        ("large", "c1:1 c3:2 | c1:3"),  # the buffer is then as large as that packet
        ("others", "ring1:2 direct1:3 | c1:1 c1:4"),
        ("sync", "c1:1 execute c1:2"),
        ("suspend", "c1:1 direct1:2 direct1:3 ring1:5 | c1:4"),
    ],
)
def test_calls(exe: Path, what: str, calls: str) -> None:
    r = srccut.run(exe, what)
    assert r.returncode == 0, r.stdout + r.stderr
    assert r.stdout.split() == calls.split()
