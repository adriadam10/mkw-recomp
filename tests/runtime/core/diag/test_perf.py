"""The A/B switches (runtime/core/diag/perf.c rt_ab, rt_knob), cut from the source with the clocks stubbed:

- the blocks follow the A/B clock (frame_ab_clock_us), which starts at the first race without MKW_SEQ_UNTIL; the
  world clock only our scripts start never ran on a release, so every frame was A (4764d50c, #590).
- MKW_AB=S gives A B B A blocks of S seconds, MKW_AB_INVERT=1 B A A B; before the clock, A; MKW_AB unset, always A.
- "ab2" and "ab3" (rt_ab_other): A A B B B B A A and A B B A B A A B. Each triple occurs once.
  The low-latency, shadow-draw and page-mark decisions follow all three schedules.
- ba is distinct from shadow auto, pane checks, pass census and early-read diff, even with the perf trace.
- rt_knob: "ab" 2, "ba" 3, "ab2" 4, "ab3" 5, "0" 0, anything else 1, empty or unset its default.
- cpu_placement (MKW_ONE_PER_CORE): off, it never sets the process's processors (it set them all at the first present,
  over a replay thread already held to its own); on, one per core once; "ab", at each change of block.
- priv_census (MKW_PRIV_LOG=N): a line every N frames with no other variable set, from perf_present before the branch
  that leaves without MKW_TRACE=perf (#1066 and #1425 were asked for it alone and their logs had none).

Usage: uv run pytest tests/runtime/core/diag/test_perf.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/perf.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) reads the other clock
#pragma GCC diagnostic ignored "-Wunused-function"

static const char *ab, *invert, *knob, *priv;
static int64_t ab_clock = -1;
static const char *cfg_get(const char *k) {
    int named = knob && !strcmp(knob, "named");
    if (!strcmp(k, "MKW_SHADOW_DRAWS")) return named ? "auto" : knob;
    if (!strcmp(k, "MKW_UI_PANE_MAP")) return named ? "check" : knob;
    if (!strcmp(k, "MKW_PASS_HAZARDS")) return named ? "census" : knob;
    if (!strcmp(k, "MKW_EARLY_READ_DRY")) return named ? "diff" : knob;
    return !strcmp(k, "MKW_AB") ? ab : !strcmp(k, "MKW_AB_INVERT") ? invert
           : !strcmp(k, "MKW_TEST") || !strcmp(k, "MKW_ONE_PER_CORE") ? knob
           : !strcmp(k, "MKW_PRIV_LOG") ? priv : NULL;
}
static int64_t frame_ab_clock_us(void) { return ab_clock; }
static int64_t frame_step_world_us(void) { return -1; }   // a release: MKW_SEQ_UNTIL unset, never started
static int logged;
static void rt_log(const char *fmt, ...) { (void)fmt, logged++; }
static size_t plat_private_census(char *out, size_t cap) { return (size_t)snprintf(out, cap, "x"); }
#define nvn_cmd_census ((size_t (*)(char *, size_t))0)

typedef int VkExec;
static int SH, sh_many, shadow_mode, auto_runs;
static int shadow_is(VkExec *ex) { return 1; }
static int vk_exec_in_chunk(void) { return 1; }
static void shadow_frame(void) {}
static void shadow_count(int *sh, VkExec *ex, int is, int add) {}
static int mode;
#define PAGE 4096
#define marks_written(...) 1
#define plat_mem_written(...) 0
#define check(a, n, os, n_os, mk, m) ((void)(os), (void)(n_os), abort())
#define mem_mark(...) ((void)0)
static struct { int diff; uint64_t addr; } wq;
#define mem_early_ev_note(...) ((void)0)
#define RT_TRACE_PERF 1
static int rt_trace;
#define mem_guest_readable(...) 1
#define plat_mem_readable(...) 0
#define plat_now_ns() 0
#define plat_inc64(p) (++*(p))
#define plat_add64(p, n) (*(p) += (n))
#define pane_report() ((void)pane_report_ns)
static int plat_cpu_cores(uint64_t *all, uint64_t *one) { return *all = 0xff, *one = 0x55, 4; }
static int plat_process_affinity(uint64_t mask) { return printf("%llx,", (unsigned long long)mask); }

static const char *cfg_value(const char *key) { return knob; }
static int cfg_bool(const char *key) { return !strcmp(knob, "1"); }
#include "ab.inc"

// argv: MKW_AB MKW_AB_INVERT: rt_ab before the clock, then every 0.5 s for 4 s of a 1 s period
int main(int argc, char **argv) {
    if (!strcmp(argv[1], "knob")) {
        const char *v[] = {"ab", "ba", "0", "1", "yes", "", "ab2", "ab3"};
        for (int i = 0; i < 8; i++) knob = v[i], printf("%d", rt_knob("TEST", "1"));
        knob = NULL;
        printf(" %d %d\n", rt_knob("TEST", "0"), rt_knob("TEST", "ab"));
        return 0;
    }
    if (!strcmp(argv[1], "other")) {   // 8 blocks of each of the three
        const char *keys[] = {"ab", "ab2", "ab3"};
        ab = "1", invert = argv[2];
        for (int m = 0; m < 3; m++, printf("\n")) {
            knob = keys[m], mode = rt_knob("TEST", "0"), shadow_mode = -1;
            for (int t = 0; t < 8; t++) {
                ab_clock = t * 1000000;
                int on = RT_KNOB_ON(mode);
                if (jit_on() != on) return 2;
                if (shadow_note(NULL) == on || mem_marks_written(0, 1, NULL, 0, 0) != (uint64_t)on) return 1;
                printf("%d", on);
            }
        }
        knob = "0";
        if (jit_on()) return 3;
        knob = "1";
        return !jit_on();
    }
    if (!strcmp(argv[1], "modes")) {
        ab = "1", knob = argv[2], shadow_mode = -1;
        int named = !strcmp(knob, "named");
        mode = rt_knob("TEST", "0");
        for (int t = 0; t < 8; t++) {
            ab_clock = t * 1000000;
            int enabled = RT_KNOB_ON(mode);
            sh_many = t >= 4;
            if (shadow_note(NULL) != (named ? sh_many : !enabled)) return 1;
            if (named != (ph_mode() == RT_KNOB_SPECIAL) || on() != (named || enabled)) return 2;
            if (dry_wait(1) != (uint64_t)(named || !enabled) || wq.diff != named) return 3;
            for (rt_trace = 0; rt_trace <= 1; rt_trace++)
                if (pane_readable(1, 1) != (!named && enabled)) return 4;
            if (!named && mem_marks_written(0, 1, NULL, 0, 0) != (uint64_t)enabled) return 5;
            printf("%d", !shadow_note(NULL));
        }
        return 0;
    }
    if (!strcmp(argv[1], "priv")) {   // MKW_PRIV_LOG: 1000 presents
        priv = *argv[2] ? argv[2] : NULL;
        for (uint64_t f = 1; f <= 1000; f++) priv_census(f);
        printf("%d\n", logged);
        return 0;
    }
    if (!strcmp(argv[1], "cores")) {   // MKW_ONE_PER_CORE: 4 s of presents with a 1 s A/B period
        knob = *argv[2] ? argv[2] : NULL, ab = "1", invert = "0";
        printf("set:");
        for (int t = 0; t < 8; t++) ab_clock = t * 500000, cpu_placement();
        printf("\n");
        return 0;
    }
    ab = *argv[1] ? argv[1] : NULL, invert = argv[2];
    printf("%d ", rt_ab());
    for (int t = 0; t < 8; t++) ab_clock = t * 500000, printf("%d", rt_ab());
    printf("\n");
    (void)argc, (void)auto_runs;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    shadow = ROOT / "runtime/gfx/vk/exec/vk_exec_draw.c"
    marks = ROOT / "runtime/core/memory/memory_marks.c"
    hazards = ROOT / "runtime/gfx/vk/exec/vk_exec_passhz.c"
    panes = ROOT / "runtime/core/boot/patches.c"
    early = ROOT / "runtime/core/memory/memory_early.c"
    cut = srccut.between(ROOT / "runtime/core/base/host.h", "#define RT_KNOB_SPECIAL", "extern volatile uint64_t nvn_timestamp_last")
    cut += srccut.between(SOURCE, "static int64_t ab_period(", "// MKW_ONE_PER_CORE=1")
    cut += srccut.function(ROOT / "runtime/core/boot/frame_jit.c", "static int jit_on(")
    cut += srccut.function(SOURCE, "static void cpu_placement(") + srccut.function(SOURCE, "static void priv_census(")
    cut += srccut.function(shadow, "static void shadow_init(") + srccut.function(shadow, "static int shadow_note(")
    cut += srccut.between(marks, "#define MODE_CHECK", "static int mode;") + srccut.function(marks, "uint64_t mem_marks_written(")
    cut += srccut.function(hazards, "int ph_mode(") + srccut.function(hazards, "static int on(")
    cut += srccut.between(panes, "enum { PANE_CHECKS", "static void pane_report(")
    cut += srccut.function(panes, "static int pane_readable(")
    cut += "static uint64_t dry_wait(uint64_t w) { uint64_t a = 1;\n"
    cut += srccut.between(early, "static int dry = -1", "return w;") + "return w; }\n"
    cuts = {"ab.inc": cut}
    return srccut.build(tmp_path_factory.mktemp("perf"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.split()


@pytest.mark.parametrize(
    ("ab", "invert", "want"),
    [("1", "0", ["0", "00111100"]), ("1", "1", ["0", "11000011"]), ("", "0", ["0", "00000000"])],
)
def test_ab_blocks_follow_the_ab_clock(exe: Path, ab: str, invert: str, want: list[str]) -> None:
    assert out(exe, ab, invert) == want  # B in the second and third seconds (#590: all A before)


def test_knob_values(exe: Path) -> None:
    assert out(exe, "knob") == ["23011145", "0", "2"]  # empty or unset: the default


@pytest.mark.parametrize("invert", ["0", "1"])
def test_three_switches_have_orthogonal_blocks(exe: Path, invert: str) -> None:
    rows = out(exe, "other", invert)
    assert rows == (["01100110", "00111100", "01101001"] if invert == "0" else ["10011001", "11000011", "10010110"])
    assert len(set(zip(*rows, strict=True))) == 8
    rows = [[1 if c == "1" else -1 for c in r] for r in rows]
    for i, a in enumerate(rows):
        assert sum(a) == 0 and sum(i * x for i, x in enumerate(a)) == 0
        assert all(sum(x * y for x, y in zip(a, b, strict=True)) == 0 for b in rows[:i])


@pytest.mark.parametrize(
    ("value", "draws"),
    [("named", "11110000"), ("ba", "10011001"), ("ab", "01100110"), ("ab2", "00111100"), ("ab3", "01101001")],
)
def test_named_modes_stay_distinct_from_all_schedules(exe: Path, value: str, draws: str) -> None:
    assert out(exe, "modes", value) == [draws]


@pytest.mark.parametrize(("knob", "want"), [("", "set:"), ("0", "set:"), ("1", "set:55,"), ("ab", "set:ff,55,ff,")])
def test_one_per_core_off_leaves_the_processors_alone(exe: Path, knob: str, want: str) -> None:
    assert out(exe, "cores", knob) == [want]


@pytest.mark.parametrize(("every", "want"), [("", "0"), ("0", "0"), ("300", "3")])
def test_private_census_needs_no_other_variable(exe: Path, every: str, want: str) -> None:
    assert out(exe, "priv", every) == [want]


def test_private_census_is_before_the_trace_branch() -> None:
    body = srccut.function(SOURCE, "void perf_present(")
    assert body.index("priv_census(frame)") < body.index("if (!(rt_trace & RT_TRACE_PERF))")
