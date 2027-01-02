"""Where runtime/gfx/vk/device/vk_place.c puts the frame's threads (vk_replay_place), cut from the real source and run
on model CPUs (cores, L3 groups, fast and slow processors) that print each affinity call:

- MKW_REPLAY_CORE, on by default with 6 cores or more and SMT: the replay thread alone on one processor of the last
  fastest core and the process off that whole core, its sibling found by core and not by number (AMD numbers siblings
  0 and 16 on Linux). On a hybrid CPU a fast core only with 8 fast processors left besides it, else the last physical
  core (16/11/2026: the last core alone was an E-core, +4.0 ms a frame; #497). Off by default on Windows with a
  hybrid CPU (#1125: 13.7 frames over 100 ms a minute on a P-core, 88 on an E-core, 0.21 without the placement).
- MKW_FAST_CORES (Linux, a hybrid CPU with 8 fast processors to spare): the frame's threads on the fast cores.
- MKW_SUBMIT_APART: "vk submit" and "vk present" with the frame's threads, not on the replay's processor (aff2).
- MKW_HELPERS_APART: a thread that works beside the replay thread moves itself to the frame's processors before its first
  job, once, and to the replay's processor with 0 (as it inherited it, 27/12/2026); nowhere while nothing is pinned.
- MKW_REPLAY_L3 (an L3 of 4 cores or more and 4 or more outside it): one recording chunk thread on each core of the
  replay's L3 from the last down, one on the replay core's sibling, the rest of the chunks and the process outside it.
- MKW_CHAIN_FAST (off by default, #1081): the frame's chain on the fast cores, the rest off the low-power E-cores.
- MKW_FRAME_PRIO (default 1 on Windows, 0 elsewhere): every thread a picture passes through at PLAT_PRIO_HIGHEST on any
  CPU, placed or not. Each asks for it itself before its next job (vk_frame_thread), once. A helper's placement asks
  for none: "pipe lib", which builds in the driver, gets the same one.
- MKW_PROC_PRIO (default 1 on Windows, 0 elsewhere): the process above other programs while its window is in front,
  asked for at the present after each change only; a window that opens behind (ikb_foreground 0) asks for nothing.
- the placement is redone only when something changed; a replay thread that cannot be pinned puts everything back.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_place.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_place.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#if defined(_WIN32)
#include <windows.h>
static DWORD WINAPI start(LPVOID fn) { ((void (*)(void))fn)(); return 0; }
static void on_a_thread(void (*fn)(void)) {
    HANDLE h = CreateThread(NULL, 0, start, (LPVOID)fn, 0, NULL);
    WaitForSingleObject(h, INFINITE), CloseHandle(h);
}
#else
#include <pthread.h>
static void *start(void *fn) { ((void (*)(void))fn)(); return NULL; }
static void on_a_thread(void (*fn)(void)) {
    pthread_t t;
    pthread_create(&t, NULL, start, (void *)fn), pthread_join(t, NULL);
}
#endif

typedef struct PlatThread { const char *name; } PlatThread;
static PlatThread t_submit = {"submit"}, t_present = {"present"}, t_rec = {"recorder"}, t_comp = {"completion"},
                  t_main = {"guest"};
static const char *have = "";   // which helper threads exist: s p r c g
static PlatThread *if_have(char k, PlatThread *t) { return strchr(have, k) ? t : NULL; }
static PlatThread *vk_sync_submit_thread(void) { return if_have('s', &t_submit); }
static PlatThread *vk_present_thread(void) { return if_have('p', &t_present); }
static PlatThread *vk_rec_thread(void) { return if_have('r', &t_rec); }
static PlatThread *vk_sync_completion_thread(void) { return if_have('c', &t_comp); }
static PlatThread *kern_guest_main_thread(void) { return if_have('g', &t_main); }

static int ncores, nl3;
static uint64_t cores[64], l3s[64], fast_m, slow_m, all_m;
static int nt_chunks, self_fails;
static int plat_cpu_cores(uint64_t *all, uint64_t *first) {
    *all = all_m, *first = 0;
    for (int i = 0; i < ncores; i++) *first |= cores[i] & -cores[i];
    return ncores;
}
static uint64_t plat_cpu_core_of(int cpu) {
    for (int i = 0; i < ncores; i++)
        if (cores[i] >> cpu & 1) return cores[i];
    return 1ull << cpu;
}
static uint64_t plat_cpu_l3_of(int cpu) {
    for (int i = 0; i < nl3; i++)
        if (l3s[i] >> cpu & 1) return l3s[i];
    return all_m;
}
static uint64_t plat_cpu_fast(void) { return fast_m; }
static uint64_t plat_cpu_slow(void) { return slow_m; }
static int plat_process_affinity(uint64_t mask) { printf("process %llx\n", (unsigned long long)mask); return 1; }
static uint64_t plat_thread_affinity(PlatThread *t, uint64_t mask) {
    printf("%s %llx\n", t ? t->name : "replay", (unsigned long long)mask);
    return t || !self_fails-- ? all_m : 0;
}
static const char *in_front;   // the window at each present: 1 in front, 0 behind
static int ikb_foreground(void) { return *in_front == '1'; }
static void plat_process_above(int on) { printf("above %d\n", on); }
enum { PLAT_PRIO_NORMAL = 0, PLAT_PRIO_HIGHEST = 2 };
static void plat_thread_priority(int prio) { printf("priority %d\n", prio); }
static int vk_exec_par_threads(void) { return nt_chunks; }
static void vk_exec_par_place(const uint64_t *masks, int n, int active) {
    if (!n) return;   // before the first submission: no chunk thread to place
    printf("chunks %d active %d:", n, active);
    for (int i = 1; i <= n; i++) printf(" %llx", (unsigned long long)masks[i]);
    printf("\n");
}
static int rt_knob(const char *name, const char *def) {
    char key[64];
    snprintf(key, sizeof key, "MKW_%s", name);
    const char *v = getenv(key);
    if (!v) v = def;
    return !strcmp(v, "ab") ? 2 : atoi(v);
}
static int ab;   // 1 in a B block
#define RT_KNOB_ON(mode) ((mode) == 2 ? ab : (mode) == 3 ? !ab : (mode))
static void rt_log(const char *fmt, ...) { (void)fmt; }
void vk_frame_thread(void);

#include "place.inc"

static int masks(const char *s, uint64_t *out) {
    int n = 0;
    for (char *e; *s; s = *e ? e + 1 : e) out[n++] = strtoull(s, &e, 16);
    return n;
}

static void two_jobs(void) { vk_frame_thread(), vk_frame_thread(); }

int main(int argc, char **argv) {
    (void)argc;
    ncores = masks(argv[1], cores);
    nl3 = masks(argv[2], l3s);
    for (int i = 0; i < ncores; i++) all_m |= cores[i];
    fast_m = strtoull(argv[3], NULL, 16);
    if (!fast_m) fast_m = all_m;
    slow_m = strtoull(argv[4], NULL, 16);
    nt_chunks = atoi(argv[5]);
    have = argv[6];
    self_fails = atoi(argv[7]);
    in_front = argv[8];
    vk_replay_place();
    printf("--\n");
    in_front++;
    vk_replay_place();   // nothing changed: nothing to do
    printf("--\n");
    char more[16];
    snprintf(more, sizeof more, "sp%s", have);
    have = more;         // the submit and present threads start
    in_front++;
    vk_replay_place();
    printf("--\n");
    vk_place_helper(), vk_place_helper();   // two jobs of a helper (this thread, "replay" to the stub)
    printf("--\n");
    on_a_thread(vk_place_helper);   // a helper that asked for no priority: none
    on_a_thread(two_jobs);   // of another thread of the picture's
    ab = 1, two_jobs();      // a B block
    ab = 0, two_jobs();
    return 0;
}
"""


def core_masks(*groups: tuple[int, ...]) -> str:
    return ",".join(f"{sum(1 << p for p in g):x}" for g in groups)


def bits(*ps: int | range) -> str:
    m = 0
    for p in ps:
        for q in p if isinstance(p, range) else (p,):
            m |= 1 << q
    return f"{m:x}"


# 6 cores with SMT, siblings k and k+6 (as AMD's are on Linux), one L3
SMT6 = core_masks(*((k, k + 6) for k in range(6)))
# 4 and 5 cores without SMT, 2 with it
PLAIN4, PLAIN5 = (core_masks(*((k,) for k in range(n))) for n in (4, 5))
SMT2 = core_masks((0, 2), (1, 3))
# 6 cores without SMT
PLAIN6 = core_masks(*((k,) for k in range(6)))
# i7-14700F: 8 P-cores with SMT (2k, 2k+1), 12 E-cores 16-27
I7 = core_masks(*((2 * k, 2 * k + 1) for k in range(8)), *((p,) for p in range(16, 28)))
# i5-1235U: 2 P-cores with SMT (0-3), 8 E-cores 4-11
I5 = core_masks((0, 1), (2, 3), *((p,) for p in range(4, 12)))
# Ryzen 7 3700X: 8 cores with SMT (k, k+8), two L3s of 4 cores
R3700 = core_masks(*((k, k + 8) for k in range(8)))
R3700_L3 = ",".join([bits(range(0, 4), range(8, 12)), bits(range(4, 8), range(12, 16))])
# Panther Lake: 4 P-cores 0-3, 8 E-cores 4-11, 4 LP E-cores 12-15, no SMT
PTL = core_masks(*((p,) for p in range(16)))


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cut = text[text.index("// MKW_REPLAY_CORE") :]  # the whole file after its includes
    return srccut.build(tmp_path_factory.mktemp("place"), HARNESS, {"place.inc": cut})


helper: list[list[str]] = []  # what the helper thread did in each run
others: list[list[str]] = []  # another thread, then the first one in a B block and in an A block


def run(exe: Path, cores: str, l3: str = "", fast: str = "0", slow: str = "0", nt: int = 0, have: str = "",
        self_fails: int = 0, in_front: str = "111", **knobs: str) -> list[list[str]]:
    """The affinity calls of the first placement, of a second with nothing changed, of a third once "vk submit" and
    "vk present" exist, and (helper) of a helper's two jobs. MKW_FRAME_PRIO and MKW_PROC_PRIO are off unless asked
    for ("default": left unset). in_front: the window at each of the three."""
    env = srccut.clean_env()
    knobs = {"FRAME_PRIO": "0", "PROC_PRIO": "0"} | knobs
    env.update({f"MKW_{k}": v for k, v in knobs.items() if v != "default"})
    r = subprocess.run(
        [str(exe), cores, l3, fast, slow, str(nt), have, str(self_fails), in_front],
        capture_output=True, text=True, timeout=30, env=env,
    )
    assert r.returncode == 0, r.stderr
    parts = [part.strip().splitlines() for part in r.stdout.split("--\n")]
    others.append(parts.pop())
    helper.append(parts.pop())
    return parts


def test_replay_core_alone_and_its_sibling_found_by_core(exe: Path) -> None:
    first, again, helpers = run(exe, SMT6, REPLAY_CORE="1")
    others = bits(range(0, 5), range(6, 11))  # every processor but core 5's: 5 and 11
    assert first == [f"process {others}", "replay 20"]
    assert again == []
    assert helpers == [f"submit {others}", f"present {others}"]  # MKW_SUBMIT_APART: with the frame's threads


def test_six_core_smt_replay_core_by_default_on_linux_only(exe: Path) -> None:
    first = run(exe, SMT6)[0]
    if os.name == "nt":  # 6C/12T Windows: taking 1 of 6 cores starves 6 guest cores + 6 chunk workers (+2.79 ms median)
        assert first == []
    else:
        others = bits(range(0, 5), range(6, 11))
        assert first == [f"process {others}", "replay 20"]


def test_submit_apart_off_keeps_them_on_the_replay_processor(exe: Path) -> None:
    assert run(exe, SMT6, REPLAY_CORE="1", SUBMIT_APART="0")[2] == ["submit 20", "present 20"]


def test_a_helper_moves_itself_once_off_the_replay_processor(exe: Path) -> None:
    run(exe, SMT6, REPLAY_CORE="1")
    assert helper[-1] == [f"replay {bits(range(0, 5), range(6, 11))}"]
    run(exe, SMT6, REPLAY_CORE="1", HELPERS_APART="0")
    assert helper[-1] == ["replay 20"]


def test_a_helper_stays_put_when_nothing_is_pinned(exe: Path) -> None:
    run(exe, PLAIN6)
    assert helper[-1] == []
    run(exe, SMT6, REPLAY_CORE="1", self_fails=1)
    assert helper[-1] == []


def test_no_smt_no_replay_core(exe: Path) -> None:
    assert run(exe, PLAIN6) == [[], [], []]  # nothing placed: the system's choice, helpers included


def test_replay_core_off_by_knob(exe: Path) -> None:
    assert run(exe, SMT6, REPLAY_CORE="0") == [[], [], []]


def test_hybrid_with_many_fast_cores(exe: Path) -> None:
    first = run(exe, I7, fast=bits(range(16)), REPLAY_CORE="1")[0]
    # MKW_FAST_CORES: the rest on the P-cores; off on Windows until measured there
    rest = bits(range(14)) if os.name != "nt" else bits(range(14), range(16, 28))
    assert first == [f"process {rest}", f"replay {bits(14)}"]


def test_hybrid_with_few_fast_cores_keeps_them_for_the_game(exe: Path) -> None:
    first = run(exe, I5, fast=bits(range(4)), REPLAY_CORE="1")[0]  # #497: 2 fast processors would be left, 8 needed
    assert first == [f"process {bits(range(11))}", f"replay {bits(11)}"]


def test_hybrid_replay_core_by_default_on_linux_only(exe: Path) -> None:
    first = run(exe, I7, fast=bits(range(16)))[0]
    if os.name == "nt":  # #1125: Windows places a hybrid CPU's threads itself
        assert first == []
    else:
        assert first == [f"process {bits(range(14))}", f"replay {bits(14)}"]


def test_recording_chunks_on_the_replay_l3(exe: Path) -> None:
    first = run(exe, R3700, R3700_L3, nt=7)[0]
    outside = bits(range(0, 4), range(8, 12))
    # the cores 6, 5, 4 of the replay's L3 from the last down, the replay core's sibling 15, then the rest outside it
    assert first == [
        f"chunks 7 active 4: {bits(6)} {bits(5)} {bits(4)} {bits(15)} {outside} {outside} {outside}",
        f"process {outside}",
        f"replay {bits(7)}",
    ]


def test_l3_sibling_off(exe: Path) -> None:
    first = run(exe, R3700, R3700_L3, nt=4, REPLAY_L3_SIBLING="0")[0]
    outside = bits(range(0, 4), range(8, 12))
    assert first[0] == f"chunks 4 active 3: {bits(6)} {bits(5)} {bits(4)} {outside}"


def test_one_l3_keeps_the_chunks_with_the_process(exe: Path) -> None:
    others = bits(range(0, 5), range(6, 11))
    assert run(exe, SMT6, nt=2, REPLAY_CORE="1")[0] == [f"chunks 2 active 0: {others} {others}", f"process {others}", "replay 20"]


def test_chain_fast_places_the_chain_and_keeps_the_rest_off_lp_cores(exe: Path) -> None:
    first, again, helpers = run(exe, PTL, fast=bits(range(4)), slow=bits(range(12, 16)), have="rcg", CHAIN_FAST="1")
    e_cores = bits(range(4, 12))
    assert first == [f"process {e_cores}", "replay f", "recorder f", "completion f", "guest f"]
    assert again == []
    assert helpers == ["submit f", "present f", "recorder f", "completion f", "guest f"]


def test_chain_fast_with_few_middle_cores_takes_the_lp_cores_too(exe: Path) -> None:
    # 4 P-cores, 2 E-cores, 4 LP E-cores: without the LP ones the rest would have 2 processors
    first = run(exe, core_masks(*((p,) for p in range(10))), fast="f", slow=bits(range(6, 10)), CHAIN_FAST="1")[0]
    assert first == [f"process {bits(range(4, 10))}", "replay f"]


def test_chain_fast_off_by_default(exe: Path) -> None:
    assert run(exe, PTL, fast=bits(range(4)), slow=bits(range(12, 16)), have="rcg") == [[], [], []]


def test_replay_thread_not_pinned_puts_everything_back(exe: Path) -> None:
    first, again, _ = run(exe, SMT6, self_fails=1, REPLAY_CORE="1")
    others = bits(range(0, 5), range(6, 11))
    assert first == [f"process {others}", "replay 20", "process fff", "replay fff"]
    assert again == []  # and not a second time


def test_frame_priority_by_default_on_windows_on_any_cpu(exe: Path) -> None:
    raised = ["priority 2"] if os.name == "nt" else []
    for cores in (SMT2, PLAIN4, PLAIN6, SMT6, R3700, I7, "0"):  # "0": over 64 processors Windows gives no mask
        parts = run(exe, cores, FRAME_PRIO="default", REPLAY_CORE="0")
        assert parts == [raised, [], []]  # raised once, no thread placed
        assert helper[-1] == []  # the same thread to the harness
        assert others[-1] == raised


def test_frame_priority_beside_the_placement(exe: Path) -> None:
    first, again, helpers = run(exe, SMT6, REPLAY_CORE="1", FRAME_PRIO="1")
    rest = bits(range(0, 5), range(6, 11))
    assert first == ["priority 2", f"process {rest}", "replay 20"]
    assert again == []
    assert helpers == [f"submit {rest}", f"present {rest}"]


@pytest.mark.parametrize(("in_front", "want"), [
    ("111", [["above 1"], [], []]),
    ("101", [["above 1"], ["above 0"], ["above 1"]]),
    ("001", [[], [], ["above 1"]]),
])  # fmt: skip
def test_the_process_above_others_while_its_window_is_in_front(exe: Path, in_front: str, want: list[list[str]]) -> None:
    assert run(exe, PLAIN6, in_front=in_front, PROC_PRIO="1") == want
    assert run(exe, PLAIN6, in_front=in_front) == [[], [], []]


def test_the_process_above_others_by_default_on_windows_only(exe: Path) -> None:
    assert run(exe, PLAIN6, PROC_PRIO="default")[0] == (["above 1"] if os.name == "nt" else [])



def test_frame_priority_stays_when_the_pin_fails(exe: Path) -> None:
    first = run(exe, SMT6, self_fails=1, REPLAY_CORE="1", FRAME_PRIO="1")[0]
    assert [line for line in first if "priority" in line] == ["priority 2"]


def test_frame_priority_off_and_in_the_b_blocks_only(exe: Path) -> None:
    assert run(exe, PLAIN4, FRAME_PRIO="0") == [[], [], []] and others[-1] == []
    assert run(exe, PLAIN4, FRAME_PRIO="ab") == [[], [], []]
    assert others[-1] == ["priority 2", "priority 0"]  # the other thread ran in an A block


@pytest.mark.parametrize(
    ("source", "loop", "call"),
    [
        ("device/vk_place.c", "void vk_replay_place(", "vk_frame_thread();"),
        ("exec/vk_exec_par.c", "static void worker_main(", "vk_frame_thread();"),
        ("device/vk_rec.c", "static void rec_main(", "vk_frame_thread();"),
        ("device/vk_sync.c", "static void submit_main(", "vk_frame_thread();"),
        ("device/vk_sync.c", "static void completion_main(", "vk_frame_thread();"),
        ("device/vk_backend.c", "static void present_main(", "vk_frame_thread();"),
        ("device/vk_backend.c", "static void flip_main(", "vk_frame_thread();"),
        ("exec/vk_exec_par.c", "static void early_walk(", "vk_frame_thread();"),
        ("mem/vk_usnap.c", "static void p2_main(", "vk_frame_thread();"),
        ("../../vr/vr_session.c", "static void vr_main(", "vk_frame_thread();"),
        ("exec/vk_exec_par.c", "static void early_walk(", "vk_place_helper();"),
        ("mem/vk_usnap.c", "static void p2_main(", "vk_place_helper();"),
        ("mem/vk_wb_early.c", "static void we_main(", "vk_place_helper();"),
        ("pipe/vk_pipe_keys.c", "static void lib_helper(", "vk_place_helper();"),
    ],
)
def test_every_thread_a_picture_passes_through_asks_for_it(source: str, loop: str, call: str) -> None:
    assert srccut.function(SOURCE.parents[1] / source, loop).count(call) == 1
