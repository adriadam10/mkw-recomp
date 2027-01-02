"""The shadow race checks of runtime/gfx/vk/mem/vk_mem_race.c (race_level, race_note, race_check, race_log,
watch_init, watch_copy), cut from the real source over a model shadow pool, guest memory and fence counters:

- MKW_SHADOW_RACE=1 logs a copy that changes bytes a submission not done yet reads (not the one being synced) with
  how many differ and where; MKW_FENCE_EARLY with its precise guard (MKW_FENCE_EARLY_GUARD unset or 2) returns the
  newest such submission's fence for the copy to wait on; MKW_SHADOW_RACE=frame counts by the reader's frame age.
- A cut waits for overlapping GPU reads before changing the shadow by a copy, submit capture or merge.
- notes are kept per pool, a range already noted for the same fence is not noted again, and finished ones go.
- MKW_SHADOW_WATCH=<lo>-<hi>[,...] logs every change a copy makes inside its ranges, and how much of it is to zero.

Usage: uv run pytest tests/runtime/gfx/vk/mem/test_vk_mem_race.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/mem/vk_mem_race.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
typedef struct { uint8_t *smap; uint64_t import_lo, import_hi; } PoolRec;
static const char *knobs[3];   // MKW_SHADOW_RACE, MKW_FENCE_EARLY, MKW_FENCE_EARLY_GUARD, MKW_SHADOW_WATCH
static const char *watch_knob;
static const char *cfg_get(const char *name) {
    if (!strcmp(name, "MKW_SHADOW_RACE")) return knobs[0];
    if (!strcmp(name, "MKW_FENCE_EARLY")) return knobs[1];
    if (!strcmp(name, "MKW_FENCE_EARLY_GUARD")) return knobs[2];
    if (!strcmp(name, "MKW_SHADOW_WATCH")) return watch_knob;
    return NULL;
}
static const char *cut_knob = "0";
static int rt_knob(const char *name, const char *def) { return atoi(!strcmp(name, "FENCE_CUT") ? cut_knob : def); }
static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    printf("log ");
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
}
static void rt_fatal(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    exit(3);
}
static void vk_crumbs_report_hang(void) { puts("hang report"); }
static uint64_t cur_fence, done_fence, vk_exec_presented;
static uint64_t vk_exec_recording_fence(void) { return cur_fence; }
static uint64_t vk_sync_fence_done(void) { return done_fence; }
static int vk_exec_tail;
typedef int VkResult;
enum { VK_SUCCESS = 0, VK_TIMEOUT = 2, VK_STRUCTURE_TYPE_SEMAPHORE_WAIT_INFO };
typedef struct { int sType, semaphoreCount; const uint64_t *pSemaphores, *pValues; } VkSemaphoreWaitInfo;
typedef struct { int device; uint64_t timeline; } VkCtx;
static VkCtx ctx;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint64_t kern_now_ns(void) { return 0; }
static int wait_error;
static uint8_t shadow[0x1000];
static void vk_hold_all(const char *who) { (void)who; }   // MKW_CAP_LATE, off
static VkResult vkWaitSemaphores(int device, const VkSemaphoreWaitInfo *wi, uint64_t timeout) {
    (void)device;
    if (wi->pSemaphores != &ctx.timeline || timeout != 2000000000ull) abort();
    printf("waiting %llu before %d\n", (unsigned long long)*wi->pValues, shadow[0x100]);
    return wait_error;
}
static uint8_t guest[0x3000];
static void mem_copy_out(uint8_t *dst, uint64_t addr, uint64_t len) { memcpy(dst, guest + addr, len); }
static void vk_mem_grow(void **arr, int *cap, size_t elem) {
    *cap = *cap ? *cap * 2 : 4;
    *arr = realloc(*arr, (size_t)*cap * elem);
}

typedef struct { PoolRec *pool; } VkMemSpan;
#include "race.inc"

typedef struct { uint64_t lo, hi, fence; int merge, part; uint8_t *mbase, *lazy; } SRange;
static uint8_t base[16];
static SRange spend[] = {{0x1100, 0x1110, 5, 1, 1, base, NULL}};
static int nspend, n_early_base, lost_on, s_part = 2;
static uint64_t s_merged, merge_over, s_copied, sync_fence = 9;
#define lazy_materialize(...) abort()
#define lazy_check(...) NULL
#define merge_base(...) (abort(), NULL)
#define shadow_inval(...) ((void)0)
#define shadow_flush(...) ((void)0)
#define lost_skip(...) abort()
#define watch_event(...) abort()
#define base_follow(...) abort()
#define mem_trapped(x) 0
static uint64_t merge_in(PoolRec *r, uint64_t a, uint64_t b, uint8_t **bases, uint64_t *blo, int n, const uint8_t *src) {
    if (n != 1 || *bases != base || *blo != a) abort();
    memcpy(r->smap + (a - r->import_lo), src, b - a);
    return b - a;
}
// The only pending range in this fixture exactly covers the copy.
#define spend_next(i, lo, hi) (i)
#include "shadow.inc"

static PoolRec pool = {shadow, 0x1000, 0x2000}, other = {shadow, 0x1000, 0x2000};

static void sync_shadow(void) { memcpy(shadow, guest + 0x1000, 0x1000); }
static void poke(uint64_t lo, uint64_t n, uint8_t v) { memset(guest + lo, v, n); }

int main(int argc, char **argv) {
    for (int i = 0; i < 3 && i + 2 < argc; i++) knobs[i] = argv[i + 2][0] == '-' ? NULL : argv[i + 2];
    if ((!strcmp(argv[1], "level") || !strcmp(argv[1], "tail") || !strncmp(argv[1], "copy", 4)) && argc > 5) cut_knob = argv[5];
    printf("level %d\n", race_level());
    const char *w = argv[1];
    if (!strcmp(w, "level")) return 0;
    if (!strcmp(w, "log")) {   // MKW_SHADOW_RACE=1
        cur_fence = 5, race_note(&pool, 0x1100, 0x1200);
        race_note(&pool, 0x1110, 0x1180);   // inside one already noted for fence 5: not again
        cur_fence = 6, race_note(&other, 0x1100, 0x1200);   // another pool, the same range
        race_log(1);
        done_fence = 3;
        poke(0x1150, 16, 0xAA);
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 7, NULL, 0));
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 5, NULL, 0));   // its own sync
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1200, 0x1300, 7, NULL, 0));   // outside the range
        done_fence = 5;
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 7, NULL, 0));   // done by now
        race_log(2);
    } else if (!strcmp(w, "guard")) {   // MKW_FENCE_EARLY: the newest fence whose range changes
        cur_fence = 5, race_note(&pool, 0x1100, 0x1200);
        cur_fence = 6, race_note(&pool, 0x1180, 0x1280);
        cur_fence = 7, race_note(&pool, 0x1400, 0x1500);   // unchanged bytes
        done_fence = 4;
        poke(0x1190, 4, 0x11);
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 9, NULL, 0));
        printf("whole wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 9, NULL, 1));
        race_log(3);
    } else if (!strcmp(w, "copyrange")) {
        done_fence = 4, cur_fence = 5, vk_exec_tail = 1;
        VkMemSpan sp = {&pool};
        race_note(&pool, 0x1100, 0x1101);   // lookup before the length was known
        vk_mem_tail_read(&sp, 0x1100, 0x100);
        printf("last %llu past %llu\n", (unsigned long long)race_check(&pool, 0x11ff, 0x1200, 9, NULL, 0),
               (unsigned long long)race_check(&pool, 0x1200, 0x1210, 9, NULL, 0));
    } else if (!strncmp(w, "copy", 4)) {
        uint8_t captured[16] = {42};
        done_fence = 4, cur_fence = 5, vk_exec_tail = 1;
        race_note(&pool, 0x1100, 0x1110);
        nspend = !strcmp(w, "copymerge");
        wait_error = !strcmp(w, "copyfail") ? -4 : !strcmp(w, "copytimeout") ? VK_TIMEOUT : VK_SUCCESS;
        const uint8_t *src = !strcmp(w, "copyguest") ? NULL : captured;
        if (!strcmp(w, "copylog")) poke(0x1100, 1, 7), src = NULL;
        shadow_copy(&pool, 0x1100, 0x1110, 0, src);
        printf("after %d\n", shadow[0x100]);
    } else if (!strcmp(w, "tail")) {   // MKW_FENCE_CUT alone: only what is read after the cut
        done_fence = 4, cur_fence = 5, race_note(&pool, 0x1100, 0x1200);
        poke(0x1100, 0x80, 0x11);
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 9, NULL, 0));
        vk_exec_tail = 1, race_note(&pool, 0x1140, 0x1150);
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 9, NULL, 0));
    } else if (!strcmp(w, "leak")) {   // notes of a pool that no copy asks about: the finished ones go as it grows
        int most = 0;
        for (int f = 1; f <= 5000; f++) {
            cur_fence = (uint64_t)f, done_fence = f > 3 ? (uint64_t)f - 3 : 0;
            for (int k = 0; k < 4; k++) race_note(&pool, 0x1100 + (uint64_t)k * 0x40, 0x1120 + (uint64_t)k * 0x40);
            if (live_notes() > most) most = live_notes();
        }
        printf("most %s, room %s\n", most <= 128 ? "bounded" : "grown", bucket[bucket_of(&pool)].c <= 256 ? "bounded" : "grown");
        poke(0x1100, 8, 0x66);   // the last fence still runs and reads it
        printf("wait %llu\n", (unsigned long long)race_check(&pool, 0x1000, 0x2000, 5001, NULL, 0));
    } else if (!strcmp(w, "frame")) {   // MKW_SHADOW_RACE=frame
        vk_exec_presented = 10, cur_fence = 5, race_note(&pool, 0x1100, 0x1200);   // frame 10 read it
        vk_exec_presented = 11, cur_fence = 6, race_note(&pool, 0x1300, 0x1400);   // frame 11 read it
        race_note(&other, 0x1100, 0x1200);   // another pool's range: not this copy's
        done_fence = 6;   // done: frame mode keeps them anyway
        poke(0x1100, 8, 0x22), poke(0x1300, 3, 0x33);
        race_check(&pool, 0x1000, 0x2000, 7, NULL, 0);   // at frame 11: 8 bytes under the frame before, 3 under this one
        vk_exec_presented = 14;
        sync_shadow();
        poke(0x1100, 8, 0x44);
        race_check(&pool, 0x1000, 0x2000, 8, NULL, 0);   // frame 10's note is 4 frames old: gone
        vk_exec_presented = 130;
        race_check(&pool, 0x1000, 0x1001, 9, NULL, 0);   // 120 frames on: the summary line
    } else if (!strcmp(w, "watch")) {
        watch_knob = argv[5];
        watch_init();
        printf("hi %#llx in %d %d %d\n", (unsigned long long)watch_hi, watched_range(0x1000, 0x1001),
               watched_range(0x2000, 0x2100), watched_range(0x2fff, 0x3000));
        poke(0x1010, 4, 0), poke(0x1014, 2, 0x55);
        memset(shadow, 0x77, 0x40);
        watch_copy(&pool, 0x1000, 0x1100, 4);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "#define RACE_LINES", "uint64_t watch_hi;")
    cut += srccut.between(SOURCE, "uint64_t watch_hi;", "void watch_event(")
    src = SOURCE.with_name("vk_mem_shadow.c")
    shadow = "".join(srccut.function(src, head) for head in ("static int spend_blocks(", "static int shadow_merge(", "static void shadow_copy("))
    return srccut.build(tmp_path_factory.mktemp("race"), HARNESS, {"race.inc": cut, "shadow.inc": shadow})


def run(exe: Path, *args: str) -> list[str]:
    return [line for line in srccut.output(exe, *args).splitlines() if not line.startswith("log mem: shadow copies over")]


@pytest.mark.parametrize(
    ("knobs", "level"),
    [
        (("-", "-", "-"), 0),
        (("1", "-", "-"), 1),
        (("0", "-", "-"), 0),
        (("frame", "-", "-"), 3),
        (("-", "1", "-"), 2),  # MKW_FENCE_EARLY with its precise guard by default
        (("-", "1", "2"), 2),
        (("-", "1", "1"), 0),  # the coarse guard: no notes
        (("-", "0", "-"), 0),
        (("-", "-", "-", "1"), 2),  # MKW_FENCE_CUT: the game goes on while the upscaler's part still runs
        (("-", "-", "1", "1"), 2),  # the early-fence coarse wait alone cannot guard a cut
        (("-", "-", "0", "1"), 2),
        (("1", "-", "-", "1"), 1),
    ],
)
def test_level(exe: Path, knobs: tuple[str, ...], level: int) -> None:
    assert run(exe, "level", *knobs)[0] == f"level {level}"


def test_the_notes_of_a_pool_never_written_again_go(exe: Path) -> None:
    # MKW_FENCE_CUT: 3,000 to 20,800 notes in 72 s of a race
    assert run(exe, "leak", "-", "1", "-")[-2:] == ["most bounded, room bounded", "wait 5000"]


def test_log_mode(exe: Path) -> None:
    assert run(exe, "log", "1", "-", "-")[1:] == [
        "log mem: shadow race at frame 1: 0 copies over ranges a running submission reads, 0 bytes changed; "
        "2 ranges noted; 0 copies waited for it, 0.0 ms",  # one per pool: the range inside one already noted is not
        "log srace: f0 copy sync 7 (done 3) over [0x1100, 0x1200) read by 5: 16 bytes differ in [0x1150, 0x115f]",
        "wait 5",
        "wait 0",  # the submission being synced reads its own bytes
        "wait 0",
        "wait 0",
        "log mem: shadow race at frame 2: 1 copies over ranges a running submission reads, 16 bytes changed; "
        "1 ranges noted; 0 copies waited for it, 0.0 ms",  # the finished note of this pool went; the other pool's stays
    ]


def test_guard_waits_for_the_newest_reader(exe: Path) -> None:
    out = run(exe, "guard", "-", "1", "-")
    assert out[1:3] == ["wait 6", "whole wait 7"]
    # two changed ranges, then all three ranges for a merge or capture
    assert "5 copies over ranges a running submission reads, 0 bytes" in out[3] and "srace:" not in "".join(out)


@pytest.mark.parametrize(("op", "after"), [("copyguest", 0), ("copycapture", 42), ("copymerge", 42)])
def test_cut_waits_before_modifying_the_shadow(exe: Path, op: str, after: int) -> None:
    assert run(exe, op, "-", "-", "-", "1")[1:] == ["waiting 5 before 0", f"after {after}"]


@pytest.mark.parametrize("op", ["copyfail", "copytimeout"])
def test_a_failed_timeline_wait_stops_the_copy(exe: Path, op: str) -> None:
    r = srccut.run(exe, op, "-", "-", "-", "1")
    assert r.returncode == 3 and "waiting 5 before 0" in r.stdout and "after" not in r.stdout
    assert "fence 5" in r.stderr
    if op == "copytimeout":
        assert "hang report" in r.stdout and "timed out" in r.stderr
    else:
        assert "hang report" not in r.stdout and "(-4)" in r.stderr


def test_logging_an_overlap_does_not_wait(exe: Path) -> None:
    out = run(exe, "copylog", "1", "-", "-")
    assert any("srace:" in line for line in out)
    assert not any("waiting" in line for line in out)
    assert out[-1] == "after 7"


def test_tail_protects_the_rest_of_the_binding_after_a_one_byte_lookup(exe: Path) -> None:
    assert run(exe, "copyrange", "-", "-", "-", "1")[1:] == ["last 5 past 0"]


def test_a_cut_only_guards_what_is_read_after_it(exe: Path) -> None:
    assert run(exe, "tail", "-", "-", "-", "1")[1:] == ["wait 0", "wait 5"]
    assert run(exe, "tail", "-", "1", "-", "1")[1:] == ["wait 5", "wait 5"]  # with MKW_FENCE_EARLY: all of it


def test_frame_mode_counts_by_age(exe: Path) -> None:
    out = run(exe, "frame", "frame", "-", "-")
    assert out[1:] == [
        "log srace-frame: f11 copy for submission 7 changes 8 bytes in [0x1100, 0x1107] that frame f10 read "
        "(pool [0x1000, 0x2000))",
        "log mem: shadow race by frame at frame 130: 8.0 KiB copied in, 0.8 KiB noted as read; changed under an "
        "earlier submission of the same frame 3 bytes (1 copies), under the frame before 8 bytes (1), under the one "
        "before that 0 bytes (0); 0 ranges noted",
        "log srace-top: f130 page 0x1000 of pool [0x1000, 0x2000) (4 KiB): 8 bytes in 1 copies under the frame before",
        "log srace-top: f130 1 pages in all, 0 bytes in pages past the first 256",
    ]


def test_watch(exe: Path) -> None:
    out = run(exe, "watch", "-", "-", "-", "1000-1020,2f00-3000")
    assert out[1:] == [
        "log mem: shadow changes over [0x1000, 0x1020) logged (MKW_SHADOW_WATCH)",
        "log mem: shadow changes over [0x2f00, 0x3000) logged (MKW_SHADOW_WATCH)",
        "hi 0x3000 in 1 0 1",
        "log swatch: f0 sync 4 (done 0) copy [0x1000, 0x1020): 32 bytes change from 0x1000, 30 of them to zero",
    ]
