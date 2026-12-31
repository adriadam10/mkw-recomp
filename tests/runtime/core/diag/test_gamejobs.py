"""runtime/core/diag/gamejobs.c, the times of the engine's jobs (MKW_GAME_JOBS), over a small engine of its own: a worker
thread, a graph with the states of who works on it, owners of jobs, functions called through the dispatcher.

- a worker that wakes gives every state of its graph the runtime's hook, the starting thread's too, and nothing else;
- each job is a record of its thread, what ran inside it before it, and the game's functions run as they would have;
- a job is told from another at the same address by the functions its owner holds, by the name of the object that its own
  name in the list shows, and described by its words, an object by its class and the name it holds; one of an "apart" class,
  by the class of what it is given to do, whichever owner it has, or by the number there and nothing of what is beside it; a
  table of kinds that is full says so, once;
- a table whose first bytes look like a text is a table; a text may end where the memory does;
- "by" tells the calls of one function apart; a line whose address starts no function is left out, and a list for another
  version of the game, or for none, whole;
- the profiler is told what a thread is in, the innermost, and nothing of a thread that is in none;
- with MKW_JOB_TIMES=ab the A blocks record nothing; a full ring loses records and says how many;
- the lock is held neither while memory is read nor while the file is written, and still every kind and every thread has
  its line before the first record that names it, one made while the writer works too.

Usage: uv run pytest tests/runtime/core/diag/test_gamejobs.py
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests"))
from _lib import srccut  # noqa: E402

SOURCE = ROOT / "runtime/core/diag/gamejobs.c"
SPEC = importlib.util.spec_from_file_location("gamejobs", ROOT / "tools/run/gamejobs.py")
assert SPEC and SPEC.loader
gamejobs = importlib.util.module_from_spec(SPEC)
sys.modules["gamejobs"] = gamejobs
SPEC.loader.exec_module(gamejobs)

HARNESS = r"""
#include <inttypes.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { uint64_t x[31], pc; } Cpu;
typedef void (*GuestFn)(Cpu *);
#define MAIN 0x7000000000ull
static _Alignas(4096) uint8_t image[0x560000];   // main: functions below 0x1000
static _Alignas(4096) uint8_t pages[2 * 4096];   // the second is not there
static void *host(uint64_t a) { return a - MAIN < sizeof image ? image + (a - MAIN) : (uint8_t *)(uintptr_t)a; }
#define LD8(a) (*(const uint8_t *)host(a))
#define LD32(a) (*(const uint32_t *)host(a))
#define LD64(a) (*(const uint64_t *)host(a))
#define ST64(a, v) (*(uint64_t *)host(a) = (v))
#define AT(p) ((uint64_t)(uintptr_t)(p))

typedef struct { const char *name; uint64_t base, size, text_end, data_off; } RtLoaded;
static RtLoaded mainmod;
static const RtLoaded *ldr_module(int i) { (void)i; return &mainmod; }
typedef struct { const uint64_t *addrs, *count; } RtGameModule;
typedef struct { const RtGameModule *modules; int version; } RtGame;
static uint64_t starts[] = {0x100, 0x200, 0x300, 0x400, 0x500}, nstarts = 5;
static RtGameModule mod = {starts, &nstarts};
static RtGame rtgame = {&mod, 190};
static const RtGame *rt_game(void) { return &rtgame; }

static const char *list_path;
static const char *cfg_get(const char *n) { return strcmp(n, "MKW_GAME_JOBS") ? NULL : list_path; }
static int knob, ab;
static int rt_knob(const char *n, const char *def) { (void)def; return strcmp(n, "JOB_TIMES") ? -9 : knob; }
#define RT_KNOB_ON(mode) ((mode) == 2 ? ab : (mode))
static void rt_log(const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    vprintf(f, ap);
    va_end(ap);
    putchar('\n');
}

static uint64_t now = 5000000000, cpu, tid;
static uint64_t plat_now_ns(void) { return now; }
static uint64_t plat_self_cpu_ns(void) { return cpu; }
static uint32_t plat_thread_id(void) { return (uint32_t)(100 + tid); }
static void plat_thread_set_priority_tid(uint32_t t, int p) { (void)t, (void)p; }
static void plat_sleep_ms(uint32_t ms) { (void)ms; }
static int plat_thread_spawn(void (*f)(void *), void *a, const char *n, size_t s) { return (void)f, (void)a, (void)n, (void)s, 1; }
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static int locked;
static void (*meanwhile)(void);   // another thread's work, when the writer is about to take the lock
static void plat_mutex_lock(PlatMutex *m) {
    void (*f)(void) = meanwhile;
    meanwhile = NULL;
    if (f) f();
    if (*m) printf("LOCKED TWICE\n");
    locked = *m = 1;
}
static void plat_mutex_unlock(PlatMutex *m) { locked = *m = 0; }
static int plat_mem_read(uint64_t a, void *o, size_t n) {
    if (locked) printf("READS WITH THE LOCK\n");
    if (a < 0x10000 || a >> 47 || (a + n > AT(pages) + 4096 && a < AT(pages) + 8192)) return 0;
    memcpy(o, host(a), n);
    return 1;
}
static size_t unlocked(size_t n) { return locked ? printf("WRITES WITH THE LOCK\n"), n : n; }
#define fprintf(...) unlocked((size_t)fprintf(__VA_ARGS__))
#define fwrite(...) unlocked(fwrite(__VA_ARGS__))
#define fflush(f) unlocked((size_t)fflush(f))

#define JOB_FN 0x7020000010ull
static GuestFn job_fn, over[8];
static uint64_t over_at[8];
static int novers;
static uint64_t hostfn_register(const char *n, GuestFn f) { (void)n; job_fn = f; return JOB_FN; }
static int rt_dispatch_override(uint64_t a, GuestFn f) { over_at[novers] = a, over[novers++] = f; return 1; }
static GuestFn rt_dispatch_original(uint64_t a);

#include "gamejobs.inc"

static Lane *lane_of[4];
static void on_thread(int i) { lane_of[tid] = mine, mine = lane_of[i], tid = (uint64_t)i; }
static void work(double wall_ms, double cpu_ms) { now += (uint64_t)(wall_ms * 1e6), cpu += (uint64_t)(cpu_ms * 1e6); }

// ---- the engine
static uint64_t worker[0x240 / 8], graph[0x40 / 8], caller[0x100 / 8], states[3], other[0x100 / 8];

static void hook_call(uint64_t state, int begins) {
    uint64_t h = LD64(state + 0xe0);
    if (!h) return;
    if (LD64(LD64(h)) != JOB_FN) printf("NOT OUR FUNCTION\n");
    *(uint8_t *)(uintptr_t)(state + 0xf4) = (uint8_t)begins;
    Cpu c = {.x = {h, state + 0xe8}, .pc = JOB_FN};
    job_fn(&c);
}
static void job(uint64_t state, void *owner, double wall, void (*inside)(void)) {
    ST64(state + 0xe8, AT(owner) | 1);
    *(uint32_t *)(uintptr_t)(state + 0xf0) = 0xffffffff;
    hook_call(state, 1);
    work(wall, wall / 2);
    if (inside) inside();
    ST64(state + 0xe8, AT(owner) | 1);
    hook_call(state, 0);
}
static void call(uint64_t off, uint64_t x0, uint64_t x1) {   // as the dispatcher does
    Cpu c = {.x = {x0, x1}, .pc = mainmod.base + off};
    for (int i = 0; i < novers; i++)
        if (over_at[i] == c.pc) { over[i](&c); return; }
    rt_dispatch_original(c.pc)(&c);
}

static uint64_t cls[2][4];   // two classes of jobs: their third slot is what they run
static uint64_t module_[8], wrap[8], held[4], step[2][4], task[2][8], work_[2][2], phase[8], many[50000][8];
static uint64_t seat[8], actor[4], odd[8], table_[2];
static void new_job(void) { on_thread(1), job(AT(other), odd, 1, NULL), on_thread(0); }
static int ran, deeper;
static void inside(void) { printf("inside %u, elsewhere %u\n", gamejobs_running(plat_thread_id()), gamejobs_running(7)); }
static void nested(void) { inside(), job(AT(other), wrap, 1, inside), inside(); }
static void g_worker(Cpu *c) {
    if (c->x[0] != AT(worker)) printf("BAD ARGUMENT\n");
    ran++, job(AT(worker) + 0xd8, module_, 3, NULL);
}
static void g_frame(Cpu *c) { (void)c; ran++; work(1, 1); job(AT(caller), wrap, 2, nested); call(0x300, AT(step[0]), 0); call(0x300, AT(step[1]), 0); }
static void g_step(Cpu *c) {
    ran++, work(0.5, 0.25);
    if (deeper-- > 0) call(0x300, c->x[0], 0), work(0.1, 0.1);
}
static GuestFn rt_dispatch_original(uint64_t a) {
    uint64_t off = a - mainmod.base;
    return off == 0x100 ? g_worker : off == 0x200 ? g_frame : off == 0x300 ? g_step : NULL;
}

int main(int argc, char **argv) {
    list_path = argv[1];
    knob = argc > 2 && !strcmp(argv[2], "ab") ? 2 : 1;
    if (argc > 3) rtgame.version = atoi(argv[3]);
    mainmod = (RtLoaded){"main", MAIN, sizeof image, 0x1000, 0x1000};
    for (int i = 0; i < 5; i++) starts[i] += MAIN;
    strcpy((char *)image + 0x1a00, "Actor");
    memcpy(image + 0x1100, (uint64_t[]){0, 0, MAIN + 0x400}, 24);
    memcpy(image + 0x1200, (uint64_t[]){0, 0, MAIN + 0x500}, 24);
    module_[0] = MAIN + 0x1100, module_[1] = MAIN + 0x1a00, module_[2] = 7;
    held[0] = MAIN + 0x300, held[2] = AT("Kart");
    memcpy(image + 0x1400, (uint64_t[]){0, 0, MAIN + 0x200}, 24);
    memcpy(image + 0x1500, (uint64_t[]){0, 0, MAIN + 0x480}, 24);
    memcpy(image + 0x1600, (uint64_t[]){0, 0, MAIN + 0x600}, 24);
    memcpy(image + 0x1700, (uint64_t[]){MAIN + 0x557c60}, 8);   // a table, whose first bytes are "`|U"
    task[0][0] = task[1][0] = MAIN + 0x1400, task[0][1] = task[1][1] = 5, phase[0] = MAIN + 0x1500;
    work_[0][0] = MAIN + 0x400, work_[1][0] = MAIN + 0x500;
    wrap[0] = MAIN + 0x1200, wrap[3] = AT(held);
    step[0][2] = MAIN + 0x400, step[1][2] = MAIN + 0x500;
    worker[0x20 / 8] = AT("Worker1"), worker[0xd8 / 8] = caller[0] = other[0] = MAIN + 0x1300;
    worker[0x218 / 8] = AT(graph), graph[0x30 / 8] = 3, graph[0x38 / 8] = AT(states);
    states[0] = AT(caller), states[1] = AT(worker) + 0xd8, states[2] = AT(other);
    static uint64_t stranger[0x100 / 8];
    gamejobs_init();

    if (argc > 3) {
        printf("%d functions replaced\n", novers);
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "actors")) {   // who sits at one place, in turn
        char name[] = "Driver_DaisyRacing_00";
        call(0x100, AT(worker), 1);
        seat[0] = MAIN + 0x1600, seat[4] = AT(actor);
        actor[0] = MAIN + 0x1680, actor[1] = 5, actor[2] = AT(name);
        for (int i = 0; i < 6; i++) strcpy(name, i / 2 == 1 ? "Driver_Cow_00" : "Driver_DaisyRacing_00"), job(AT(caller), seat, 1, NULL);
        actor[2] = 0, job(AT(caller), seat, 1, NULL);
        seat[4] = 0, job(AT(caller), seat, 1, NULL);
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "texts")) {
        call(0x100, AT(worker), 1);
        table_[0] = MAIN + 0x557c60;   // the same on the heap
        strcpy((char *)pages + 4091, "Kart");
        held[1] = AT(table_), held[2] = AT(pages) + 4091;
        odd[0] = MAIN + 0x1200, odd[1] = MAIN + 0x1700, odd[2] = AT(table_), odd[3] = AT(held), odd[4] = AT(pages) + 4091;
        odd[5] = AT(pages) + 4096;
        job(AT(caller), odd, 1, NULL);
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "deep")) {
        deeper = 29, call(0x300, AT(step[0]), 0);
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "meanwhile")) {
        call(0x100, AT(worker), 1);
        odd[0] = MAIN + 0x1200;
        new_job();   // its thread is known
        odd[4] = MAIN + 0x200, meanwhile = new_job;   // this work is not
        write_all();
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "full")) {
        call(0x100, AT(worker), 1);   // hooks the states: the worker's job and the wake
        for (int i = 0; i < RING + 3; i++) job(AT(caller), wrap, 0.01, NULL);
        write_all();
        job(AT(caller), wrap, 0.01, NULL);
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "again")) {   // two owners, used again for other work and for none; one, for phases
        call(0x100, AT(worker), 1);
        uint64_t given[] = {AT(work_[0]), AT(work_[1]), AT(work_[0]), 0};
        for (int i = 0; i < 8; i++) task[i % 2][2] = given[i / 2], job(AT(caller), task[i % 2], 1, NULL);
        for (int i = 0; i < 4; i++) phase[2] = (0x5a5a00ull + i) << 32 | (4 + i / 2), job(AT(caller), phase, 1, NULL);
        write_all();
        return 0;
    }
    if (argc > 2 && !strcmp(argv[2], "kinds")) {   // more kinds of work than the table takes
        call(0x100, AT(worker), 1);
        for (int i = 0; i < 50000; i++) {
            many[i][0] = MAIN + 0x1200, job(AT(caller), many[i], 0.01, NULL);
            if (i % 5000 == 0) write_all();
        }
        write_all();
        return 0;
    }
    call(0x200, 1, 2);   // before any worker woke: the frame is followed, its jobs are not yet
    on_thread(1);
    call(0x100, AT(worker), 1);
    on_thread(0);
    if (knob == 2) ab = 0;
    call(0x200, 1, 2);
    ab = 1;
    call(0x200, 1, 2);
    wrap[4] = MAIN + 0x1a00;   // another object at the same place
    call(0x200, 1, 2);
    write_all();
    inside();
    printf("ran %d, stranger %d, hooks %d\n", ran, stranger[0xe0 / 8] != 0,
           (caller[0xe0 / 8] == AT(hook)) + (worker[0x1b8 / 8] == AT(hook)) + (other[0xe0 / 8] == AT(hook)));
    return 0;
}
"""

LIST = """# the engine
jobs main+0x100 awake
version 190
span main+0x200 frame
span main+0x300 step by x0+0x10
span main+0x340 of another build
apart main+0x1400 0x10
apart main+0x1400 0x13
apart main+0x1500 0x10 number
apart main+0x1500 0x10 letter
name main+0x480 phase {2}
name main+0x400 module {1}
name main+0x500 {3}
name main+0x600 the actor {4"}
name main+0x300 the actors
name main+0x200 {3"}: {2}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    src = SOURCE.read_text(encoding="utf-8")
    return srccut.build(
        tmp_path_factory.mktemp("gamejobs"), HARNESS, {"gamejobs.inc": src[src.index("enum {\n    RING") :]}
    )


def play(exe: Path, tmp_path: Path, *how: str) -> tuple[str, list[str], gamejobs.File]:
    lst = tmp_path / "jobs.txt"
    lst.write_text(LIST, encoding="utf-8")
    r = srccut.run(exe, str(lst), *how)
    assert r.returncode == 0, r.stderr
    assert not [x for x in r.stdout.splitlines() if x.isupper()]
    out = tmp_path / "jobs.txt.out"
    lines = out.read_text(encoding="utf-8").splitlines()
    known = {"K": {"0"}, "T": set()}
    for what, number, *cells in (x.split("\t") for x in lines):
        if what == "R":
            assert number in known["T"] and {x.split(",")[0] for x in cells[1:]} <= known["K"], "named before it was said"
        elif what != "D":
            known[what].add(number)
    return r.stdout, lines, gamejobs.read(out, gamejobs.read_list(lst))


def records(f: gamejobs.File, name: str) -> list[tuple[str, float, float, float]]:
    """(what, its length, its own wall, its own cpu), in ms, in the order they ended."""
    lane = next(x for x in f.lanes.values() if x.name == name)
    ms = gamejobs.MS
    return [
        (f.kinds[lane.kind[i]], (lane.end[i] - lane.start[i]) / ms, lane.wall[i] / ms, lane.cpu[i] / ms)
        for i in range(len(lane.end))
    ]


def test_jobs_and_functions(exe: Path, tmp_path: Path) -> None:
    said, lines, f = play(exe, tmp_path)
    assert "left out, no such function here or a bad line: span main+0x340 of another build" in said
    bad = [x.split("bad line: ")[1] for x in said.splitlines() if "bad line: apart" in x]
    assert bad == ["apart main+0x1400 0x13", "apart main+0x1500 0x10 letter"]
    assert said.splitlines()[-1] == "ran 13, stranger 0, hooks 3"
    assert records(f, "Worker1") == [("module Actor", 3, 3, 1.5), ("awake", 3, 0, 0)]
    steps = [("step module {1}", 0.5, 0.5, 0.25), ("step {3}", 0.5, 0.5, 0.25)]
    jobs = [("the actors", 1, 1, 0.5), ("the actors", 3, 2, 1)]  # the one inside, then its own
    main = records(f, "thread 100")
    assert main[:3] == [*steps, ("frame", 5, 4, 2.5)], "the first frame's jobs ran before the hook was there"
    assert main[3:8] == [*jobs, *steps, ("frame", 5, 1, 1)]
    assert main[8:13] == main[3:8]
    assert [x[0] for x in main[13:]] == ["the actors", "the actors", "step module {1}", "step {3}", "frame"]
    told = [x.split() for x in said.splitlines() if x.startswith("inside")]
    assert {x[3] for x in told} == {"0"} and told[-1][1] == "0,"
    # the first frame's jobs were not followed yet, then three frames: outer job, inner, outer
    assert [f.kinds[int(x[1][:-1])] for x in told[:-1]] == ["frame"] * 3 + ["the actors"] * 9
    jobs_said = [x.split("\t") for x in lines if x.startswith("K") and x.split("\t")[2] == "job"]
    assert len(jobs_said) == 3, "the owner that changed is another job"
    assert jobs_said[0][3] == "ffffffff" and jobs_said[0][5:9] == ["main+0x400", "main+0x1100", '"Actor"', "7"]
    assert jobs_said[1][5:7] == ["main+0x500", "main+0x1200"] and jobs_said[1][9].endswith('>main+0x300="Kart"')
    assert jobs_said[2][4] == jobs_said[1][4] and jobs_said[2][10] == '"Actor"'


def test_an_owner_used_again_for_other_work(exe: Path, tmp_path: Path) -> None:
    _, lines, f = play(exe, tmp_path, "again")
    did = [x[0] for x in records(f, "Worker1")][2:]
    assert did[:8:2] == ["?: module {1}", "?: {3}", "?: module {1}", "?: 0"] and did[1:8:2] == did[:8:2]
    assert did[8:] == ["phase 4", "phase 4", "phase 5", "phase 5"]
    kinds = [x.split("\t")[5] for x in lines if x.startswith("K") and x.split("\t")[2] == "job"]
    assert kinds.count("main+0x200") == 4, "one for each work whichever owner has it, and one for each owner without work"
    assert kinds.count("main+0x480") == 2


def test_actors_in_turn_at_one_place(exe: Path, tmp_path: Path) -> None:
    # 30/12/2026: the times of who came later went to the first one's name, 11 of 627 actors of a race
    _, lines, f = play(exe, tmp_path, "actors")
    did = [x[0] for x in records(f, "Worker1")][2:]
    daisy, cow = "the actor Driver_DaisyRacing_00", "the actor Driver_Cow_00"
    assert did == [daisy, daisy, cow, cow, daisy, daisy, "the actor ?", "the actor ?"]
    assert sum(x.startswith("K") and "main+0x600" in x for x in lines) == 4, "the first one back is the same job"


def test_what_looks_like_a_text(exe: Path, tmp_path: Path) -> None:
    _, lines, _ = play(exe, tmp_path, "texts")
    words = [x for x in lines if x.startswith("K")][-1].split("\t")[6:]
    assert words[1] == "main+0x1700>main+0x557c60", "not the text `|U"
    assert words[2].endswith(">main+0x557c60") and words[3].endswith('>main+0x300="Kart"')
    assert words[4] == '"Kart"' and words[5].isalnum(), "a text that ends with the memory, and what is past it"


def test_a_job_made_while_the_writer_works(exe: Path, tmp_path: Path) -> None:
    _, lines, f = play(exe, tmp_path, "meanwhile")
    assert [x[0] for x in records(f, "thread 101")] == ["0", "0"]
    assert [x.split("\t")[1] for x in lines if x[0] == "R"] == ["2", "1", "2"], "its record comes with the next pass"


@pytest.mark.parametrize(
    ("line", "game", "said"),
    [
        ("version 190", "190", ""),
        ("version 180", "180", ""),
        ("version 180", "190", 'game jobs: off: no line "version 190", the game\'s, in '),
        ("# version 190", "190", 'game jobs: off: no line "version 190", the game\'s, in '),
        ("version 100", "100", "game jobs: off: the engine of the game's version 100 is not known here"),
    ],
)
def test_a_list_for_another_version_of_the_game(exe: Path, tmp_path: Path, line: str, game: str, said: str) -> None:
    # about one address in 14 starts a function in any version: a few lines would have passed, and x0 read as a worker
    lst = tmp_path / "jobs.txt"
    lst.write_text(LIST.replace("version 190", line), encoding="utf-8")
    out = srccut.run(exe, str(lst), "version", game).stdout.splitlines()
    assert out[-1] == ("0 functions replaced" if said else "3 functions replaced")
    assert not said or (len(out) == 2 and out[0].startswith(said)), out
    assert (tmp_path / "jobs.txt.out").exists() is not bool(said)


def test_deeper_than_what_is_followed(exe: Path, tmp_path: Path) -> None:
    # 30 calls inside one another, 24 followed: those that were not must not close the ones around them
    _, _, f = play(exe, tmp_path, "deep")
    own = [x[2] for x in records(f, "thread 100")]
    assert own == pytest.approx([4.1] + [0.6] * 23)


def test_more_kinds_than_the_table_takes(exe: Path, tmp_path: Path) -> None:
    said, lines, f = play(exe, tmp_path, "kinds")
    assert said.count("no room for more") == 1
    assert sum(x.startswith("K") for x in lines) == 65536 // 4 * 3
    assert len(records(f, "Worker1")) == 50002, "a job without a kind is a record all the same"


def test_only_the_b_blocks(exe: Path, tmp_path: Path) -> None:
    said, _, f = play(exe, tmp_path, "ab")
    assert said.splitlines()[-1] == "ran 13, stranger 0, hooks 3", "the game's functions run in the A blocks too"
    assert [x[0] for x in records(f, "thread 100")].count("frame") == 2


def test_a_full_ring_loses_records_and_says_so(exe: Path, tmp_path: Path) -> None:
    _, lines, f = play(exe, tmp_path, "full")
    ring = 8192
    assert f.lost == {"Worker1": 5}, "the ring took the worker's job and its wake too"
    assert lines[-1].startswith("R\t") and lines[-2] == "D\t1\t5"
    assert sum(len(x.end) for x in f.lanes.values()) == ring + 1
