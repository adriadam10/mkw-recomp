"""Pages the GPU is taking (runtime/core/memory/memory_settle.c, cut from the source), whose protection must not change: with
it changed the driver on Windows lost the device (a GTX 1050 Ti, hostprot and za1-3, 02/01/2027):

- every page a range touches settles from begin to end, its neighbours do not, and ranges over one page add up;
- hard (an import on Windows), its write-watch regions are held from being frozen meanwhile and its pages take no texture's
  trap either; not hard (a pool's storage being made), only the early-read watches stay off: with the traps refused too the
  ground under the camera was read stale about once a race (jset1-jset3);
- the watches still due are set again once it ends, with nothing of it settling any more.

And the back end (import_settled, runtime/gfx/vk/mem/vk_mem_back.c): an import settles once the GPU is done with the
submission being recorded and with the next, a refused one at once.

Usage: uv run pytest tests/runtime/core/memory/test_memory_settle.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = srccut.ROOT / "runtime/core/memory/memory_settle.c"
BACK = srccut.ROOT / "runtime/gfx/vk/mem/vk_mem_back.c"
FLAGS = ("-std=gnu11", "-Wall", "-Werror")

PAGES = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define RT_ADDRESS_LIMIT 0x10000ull
#define rt_fatal(...) abort()
static int frz_lock, in;
#define plat_mutex_lock(m) (in++ ? abort() : (void)(m))
#define plat_mutex_unlock(m) (in--)
static void *plat_mem_alloc_lazy(uint64_t n) { return calloc(1, n); }
int mem_settling_locked(uint64_t p, int hard);
static void show(void) { for (uint64_t p = 0; p < 6; p++) printf("%d", mem_settling_locked(p << 12, 0) + mem_settling_locked(p << 12, 1)); printf(" "); }
static void mem_freeze_hold(uint64_t a, uint64_t n, int on) { if (in) abort(); printf("hold%d:%llx+%llx ", on, (unsigned long long)a, (unsigned long long)n); }
static void mem_early_rearm(uint64_t a, uint64_t n) { if (in) abort(); (void)n, printf("rearm:%llx ", (unsigned long long)a), show(); }
#include "settle.inc"
int main(void) {
    show();
    mem_settle_begin(0x1800, 0x1000, 1), show();
    mem_settle_begin(0x2000, 0x2000, 0), show();
    mem_settle_end(0x1800, 0x1000, 1);
    mem_settle_end(0x2000, 0x2000, 0);
    mem_settle_begin(0xf000, 0x4000, 1), mem_settle_begin(RT_ADDRESS_LIMIT, 0x1000, 1), mem_settle_begin(0x1000, 0, 1);
    printf("%d", mem_settling_locked(0xf000, 1));
    return 0;
}
"""

IMPORT = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define rt_fatal(...) abort()
static uint64_t issued = 10, at;
static void (*fn)(void *), *arg;
static uint64_t vk_sync_issued(void) { return issued; }
static void vk_completion_add(uint64_t f, void (*g)(void *), void *a) { at = f, fn = g, arg = a; }
static void mem_settle_end(uint64_t a, uint64_t n, int hard) { if (!hard) abort(); printf("end:%llx+%llx ", (unsigned long long)a, (unsigned long long)n); }
#include "import.inc"
int main(void) {
    import_settle(0x5000, 0x1000, 0);
    printf("%d ", (int)at);
    import_settle(0x8000, 0x2000, 1);
    printf("%d ", (int)at);
    issued = 11, fn(arg);
    printf("%d ", (int)at);
    fn(arg);
    return 0;
}
"""


def test_pages_settle_from_begin_to_end(tmp_path: Path) -> None:
    text = SOURCE.read_text(encoding="utf-8")
    exe = srccut.build(tmp_path, PAGES, {"settle.inc": text[text.index("#define PAGE") :]}, flags=FLAGS)
    assert srccut.output(exe) == (
        "000000 hold1:1800+1000 022000 022100 hold0:1800+1000 rearm:1800 001100 rearm:2000 000000 hold1:f000+4000 1"
    )


def test_an_import_settles_behind_the_next_submission(tmp_path: Path) -> None:
    cut = (
        "typedef struct { uint64_t lo, n; int seen; } Settling;\n"
        + srccut.function(BACK, "static void import_settled(")
        + srccut.function(BACK, "static void import_settle(")
    )
    exe = srccut.build(tmp_path, IMPORT, {"import.inc": cut}, flags=FLAGS)
    assert srccut.output(exe) == "end:5000+1000 0 11 12 end:8000+2000 "
