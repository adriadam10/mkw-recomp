"""The counting and the frame window of the Windows sampling profiler, runtime/core/diag/prof_win.c (count_rip,
count_stack, the MKW_PROFILE_FRAMES parsing, prof_sampler_frame), cut from the real source and built without
windows.h, so it runs on every CI:

- each sampled Rip and each call chain is counted in its own slot, the same one again in the same slot; a chain is the
  same only with the same frames and depth, and a slot found full after 64 probes drops the sample and counts it.
- MKW_PROFILE_FRAMES=<lo>-<hi> is a range of presents, w<lo>-<hi> a range of the world clock in seconds; anything else
  is no window.
- MKW_PROFILE_SLOW asks for a dump of a present at least that late, from 20 ms before the slow interval, only inside
  that window (cb1bd7ff: the loading's slow presents used up the 64 dumps before the race) and not while one is pending;
  MKW_PROFILE_AT writes the profile at its present.

Usage: uv run pytest tests/runtime/core/diag/test_prof_win.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/prof_win.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t DWORD;
typedef void *HANDLE;
typedef int64_t LONG64;
typedef long LONG;
static void InterlockedExchange64(volatile LONG64 *p, LONG64 v) { *p = v; }
static int64_t world_us;
static int64_t frame_step_world_us(void) { return world_us; }
static int writes;
static void prof_sampler_write(void) { writes++; }
static const char *frames_knob;
static const char *cfg_get(const char *name) { return !strcmp(name, "MKW_PROFILE_FRAMES") ? frames_knob : NULL; }

#include "state.inc"
#include "count.inc"
#include "frame.inc"

static void parse(void) {
    const char *fr = cfg_get("MKW_PROFILE_FRAMES");
#include "parse.inc"
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "rips")) {
        for (int i = 2; i < argc; i++) count_rip(strtoull(argv[i], NULL, 16));
        uint64_t slots = 0, sum = 0;
        for (uint32_t i = 0; i < PROF_SLOTS; i++) slots += !!table[i].rip, sum += table[i].n;
        printf("slots %llu samples %llu dropped %llu\n", (unsigned long long)slots, (unsigned long long)sum,
               (unsigned long long)dropped);
    } else if (!strcmp(argv[1], "stacks")) {
        uint64_t a[3] = {1, 2, 3}, b[3] = {1, 2, 4}, c[2] = {1, 2};
        count_stack(a, 3), count_stack(a, 3), count_stack(b, 3), count_stack(c, 2), count_stack(a, 2);
        uint64_t slots = 0;
        for (uint32_t i = 0; i < STK_SLOTS; i++)
            if (stacks[i].hash) {
                slots++;
                printf("chain depth %u n %llu last %llu\n", stacks[i].depth, (unsigned long long)stacks[i].n,
                       (unsigned long long)stacks[i].rip[stacks[i].depth - 1]);
            }
        printf("slots %llu dropped %llu\n", (unsigned long long)slots, (unsigned long long)stacks_dropped);
    } else if (!strcmp(argv[1], "collide")) {   // two one-frame chains
        uint64_t a = strtoull(argv[2], NULL, 16), b = strtoull(argv[3], NULL, 16);
        count_stack(&a, 1), count_stack(&b, 1), count_stack(&b, 1);
        for (uint32_t i = 0; i < STK_SLOTS; i++)
            if (stacks[i].hash) printf("%llx %llu\n", (unsigned long long)stacks[i].rip[0], (unsigned long long)stacks[i].n);
    } else if (!strcmp(argv[1], "window")) {
        frames_knob = argv[2][0] ? argv[2] : NULL;
        parse();
        printf("frames %llu-%llu world %lld-%lld\n", (unsigned long long)frame_lo, (unsigned long long)frame_hi,
               (long long)world_lo, (long long)world_hi);
        slow_ns = 50000000ull;   // MKW_PROFILE_SLOW=50
        write_at = 7;
        // presents: frame, world clock in ms, interval since the previous in ms; "done" lets a pending dump go
        for (int i = 3; i < argc; i++) {
            if (!strcmp(argv[i], "done")) { dump_hi = 0; continue; }
            unsigned long long f, w, d;
            sscanf(argv[i], "%llu:%llu:%llu", &f, &w, &d);
            world_us = (int64_t)w * 1000;
            uint64_t now = 1000000000ull * f;
            prof_sampler_frame(f, now, d * 1000000ull);
            if (dump_hi)
                printf("frame %llu dump %lld from %lld ms before\n", f, (long long)dump_frame,
                       (long long)((LONG64)now - dump_lo) / 1000000);
        }
        printf("writes %d\n", writes);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    state = srccut.between(SOURCE, "#define PROF_SLOTS", "static uint8_t stk_buf[")
    state += "static uint64_t total, dropped;\nstatic volatile uint64_t cur_frame;\n"
    state += srccut.between(SOURCE, "static uint64_t frame_lo, frame_hi;", "#define SLOW_RING")
    state += srccut.between(SOURCE, "static uint64_t slow_ns;", "static void count_rip(")
    state = state.replace("typedef struct { DWORD tid; HANDLE h;", "typedef struct { DWORD tid; void *h;")
    count = srccut.between(SOURCE, "static void count_rip(", "// Whether rip is in a loaded module")
    frame = srccut.function(SOURCE, "void prof_sampler_frame(")
    parse = srccut.between(SOURCE, "    double wl, wh;", "    MODULEINFO mi;")
    cuts = {"state.inc": state, "count.inc": count, "frame.inc": frame, "parse.inc": parse}
    return srccut.build(tmp_path_factory.mktemp("prof"), HARNESS, cuts)


def run(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_rips_one_slot_each(exe: Path) -> None:
    assert run(exe, "rips", "140001000", "140001000", "140002000", "7ffd0000", "140001000") == [
        "slots 3 samples 5 dropped 0"
    ]


def test_rips_dropped_after_64_probes(exe: Path) -> None:
    # 70 Rips whose hash (count_rip's golden-ratio multiply, top 16 bits) is the same slot
    golden = 0x9E3779B97F4A7C15
    same = [r for r in range(1, 1 << 24) if ((r * golden) & (2**64 - 1)) >> 48 == 0x1234][:70]
    assert len(same) == 70
    assert run(exe, "rips", *(f"{r:x}" for r in same)) == ["slots 64 samples 64 dropped 6"]


def test_chains_same_frames_and_depth(exe: Path) -> None:
    out = run(exe, "stacks")
    assert sorted(out[:-1]) == sorted(
        ["chain depth 3 n 2 last 3", "chain depth 3 n 1 last 4", "chain depth 2 n 2 last 2"]
    )  # {1,2} twice: once alone, once as the first two frames of {1,2,3}
    assert out[-1] == "slots 3 dropped 0"


def test_chains_whose_hashes_meet_stay_apart(exe: Path) -> None:
    # count_stack sets the hash's low bit (0 marks a free slot): two chains whose FNV-1a hashes differ only there share it
    basis, prime, mask = 0xCBF29CE484222325, 0x100000001B3, 2**64 - 1
    a = 0x140001000
    b = ((((basis ^ a) * prime & mask) ^ 1) * pow(prime, -1, 2**64) & mask) ^ basis
    assert sorted(run(exe, "collide", f"{a:x}", f"{b:x}")) == sorted([f"{a:x} 1", f"{b:x} 2"])


@pytest.mark.parametrize(
    ("knob", "said"),
    [
        ("", "frames 0-0 world 0-0"),
        ("100-200", "frames 100-200 world 0-0"),
        ("w12.5-30", "frames 0-0 world 12500000-30000000"),
        ("w30-12", "frames 0-0 world 0-0"),  # an empty range
        ("100", "frames 100-0 world 0-0"),  # malformed: no window
    ],
)
def test_frames_window_parsing(exe: Path, knob: str, said: str) -> None:
    assert run(exe, "window", knob)[0] == said


def test_slow_dumps_only_inside_the_frame_window(exe: Path) -> None:
    # a slow present before the window (the loading), one inside, one inside while that dump is pending, one after
    out = run(exe, "window", "5-9", "2:0:80", "6:0:80", "7:0:90", "done", "8:0:30", "8:0:60", "done", "9:0:200")
    assert out[1:] == [
        "frame 6 dump 6 from 100 ms before",  # the interval and 20 ms before it
        "frame 7 dump 6 from 1100 ms before",  # pending: frame 7's slow present asks for none
        "frame 8 dump 8 from 80 ms before",
        "writes 1",  # MKW_PROFILE_AT=7
    ]


def test_slow_dumps_inside_the_world_clock_window(exe: Path) -> None:
    out = run(exe, "window", "w10-20", "1:5000:90", "2:10000:90", "done", "3:20000:90")
    assert out[1:] == ["frame 2 dump 2 from 110 ms before", "writes 0"]


def test_no_window_dumps_every_slow_present(exe: Path) -> None:
    out = run(exe, "window", "", "1:0:10", "2:0:60", "done", "3:0:49", "4:0:50")
    assert out[1:] == ["frame 2 dump 2 from 80 ms before", "frame 4 dump 4 from 70 ms before", "writes 0"]


PIN_HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
typedef void *HMODULE;
typedef const uint16_t *LPCWSTR;
typedef struct { void *lpBaseOfDll; uint32_t SizeOfImage; } MODULEINFO;
#define GET_MODULE_HANDLE_EX_FLAG_PIN 1
#define GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS 4
static int asked, flags_seen;
static void *GetCurrentProcess(void) { return 0; }
static int GetModuleHandleExW(uint32_t flags, LPCWSTR at, HMODULE *m) {   // one module, at 0x10000-0x14000
    asked++, flags_seen = (int)flags;
    if ((uintptr_t)at < 0x10000 || (uintptr_t)at >= 0x14000) return 0;
    *m = (void *)0x10000;
    return 1;
}
static int GetModuleInformation(void *p, HMODULE m, MODULEINFO *mi, uint32_t n) {
    (void)p, (void)n;
    mi->lpBaseOfDll = m, mi->SizeOfImage = 0x4000;
    return 1;
}
#include "pin.inc"
int main(void) {
    int first = pin_module(0x10010), again = pin_module(0x13fff);
    printf("%d %d asked %d flags %d\n", first, again, asked, flags_seen);
    int past = pin_module(0x14000), before = pin_module(0xffff);
    printf("%d %d asked %d\n", past, before, asked);
    return 0;
}
"""


def test_a_module_is_pinned_before_its_unwind_tables_are_read(tmp_path: Path) -> None:
    pin = srccut.between(SOURCE, "static struct { uintptr_t lo, hi; } pins[", "// Unwinds the stack copied")
    exe = srccut.build(tmp_path, PIN_HARNESS, {"pin.inc": pin})
    assert run(exe) == ["1 1 asked 1 flags 5", "0 0 asked 3"]
    unwind = srccut.function(SOURCE, "static uint32_t unwind_copy(")
    assert unwind.index("pin_module(c->Rip)") < unwind.index("RtlLookupFunctionEntry(")
