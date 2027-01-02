"""tools/run/livemem.py over a small C program that plays the game: a field reached through two pointers, which one
function writes ten times a second, with real-time signals arriving all the time (the runtime lives on them).

- peek follows `->` and reads each type; nothing mapped is said, not a traceback.
- who names the writer, its old and new values, and leaves the process running when it ends, by hits or by time.
- hit counts the calls of a function by call chain, with the guest registers asked for, and names one that is not there.

Usage: uv run pytest tests/tools/run/test_livemem.py
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
import shutil
import subprocess
import sys
import time

import buildcache
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/run"))
pytest.importorskip("fcntl")
import livemem  # noqa: E402

PROGRAM = r"""
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <sys/prctl.h>
#include <unistd.h>
static struct { float pad[4], fade; unsigned after; } obj = {.after = 7};
static void *holder[2] = {0, &obj}, *root = holder;
static void nothing(int s) { (void)s; }
__attribute__((noinline)) void f_7000526e20(int i) { obj.fade = 0.5f + i % 2; __asm__ volatile("" ::: "memory"); }
__attribute__((noinline)) void f_7000111110(unsigned long *x) { __asm__ volatile("" :: "r"(x) : "memory"); }
__attribute__((noinline)) void f_7000222220(unsigned long *x) { f_7000111110(x); __asm__ volatile("" ::: "memory"); }
__attribute__((noinline)) void f_7000333330(unsigned long *x) { f_7000111110(x); __asm__ volatile("" ::: "memory"); }
static void *noise(void *main_thread) { for (;;) { pthread_kill(*(pthread_t *)main_thread, SIGRTMIN + 4); usleep(3000); } }
int main(void) {
    prctl(PR_SET_PTRACER, PR_SET_PTRACER_ANY, 0, 0, 0);
    signal(SIGRTMIN + 4, nothing);
    pthread_t me = pthread_self(), t;
    pthread_create(&t, 0, noise, &me);
    f_7000526e20(0);   // before the address is known, or a reader finds the 0 it starts with
    printf("%p %d\n", (void *)&root, getpid()); fflush(stdout);
    for (int i = 1;; i++) { f_7000526e20(i);
        unsigned long x[31] = {1, 2, 0x10 + i % 2}; (i % 3 ? f_7000222220 : f_7000333330)(x); for (int k = 0; k < 20; k++) usleep(5000); }
}
"""


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory):  # noqa: ANN201
    if not shutil.which("cc") or sys.platform != "linux":
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("livemem")
    (d / "a.c").write_text(PROGRAM)
    buildcache.build(["cc", "-g", "-O1", "-pthread", str(d / "a.c")], d / "mkw")
    p = subprocess.Popen([str(d / "mkw")], stdout=subprocess.PIPE, text=True)
    root, _ = p.stdout.readline().split()
    yield p, int(root, 16)
    p.kill()


def test_peek_follows_the_pointers(game) -> None:  # noqa: ANN001
    p, root = game
    mem = livemem.Memory(p.pid)
    at = livemem.resolve(f"{root:#x}->0x8->0x10", mem, 0)
    assert mem.read(at, "f")[0] in (0.5, 1.5) and mem.read(at, "fI")[1] == 7
    assert livemem.resolve("main+0x10", mem, root) == root + 0x10
    with pytest.raises(SystemExit, match="nothing mapped"):
        mem.read(0x10, "I")


def test_who_names_the_writer_and_lets_go(game, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: ANN001
    if not shutil.which("gdb"):
        pytest.skip("no gdb")
    p, root = game
    mem = livemem.Memory(p.pid)
    at = livemem.resolve(f"{root:#x}->0x8->0x10", mem, 0)
    assert livemem.who(p.pid, at, Namespace(size=4, hits=2, secs=20, depth=4), lambda a: f"main+{a - 0x7000000000:#x}") == 0
    out = capsys.readouterr().out
    assert out.count("main+0x526e20") == 2 and " -> " in out
    assert livemem.who(p.pid, at + 4, Namespace(size=4, hits=2, secs=2, depth=4), str) == 1  # nobody writes that one
    assert "no write changed" in capsys.readouterr().out
    seen = {mem.read(at, "I")[0] for _ in range(40) if not time.sleep(0.01)}
    assert p.poll() is None and len(seen) == 2  # it goes on by itself


def test_hit_counts_the_calls_by_their_chain(game, capsys: pytest.CaptureFixture[str]) -> None:  # noqa: ANN001
    if not shutil.which("gdb"):
        pytest.skip("no gdb")
    p, _ = game
    ask = Namespace(args="x1,x2", hits=6, secs=20, depth=2)
    assert livemem.hit(p.pid, [0x7000111110], ask, lambda a: f"main+{a - 0x7000000000:#x}") == 0
    out = capsys.readouterr().out
    assert out.startswith("4 calls; x1 0x2 (4); x2 0x10 (2) 0x11 (2)\n    main+0x111110\n    main+0x222220\n2 calls; ")
    assert livemem.hit(p.pid, [0x7000111110], Namespace(args="", hits=1, secs=20, depth=1), str) == 0
    with pytest.raises(SystemExit, match="not a function of this game: f_7000999990"):
        livemem.hit(p.pid, [0x7000999990], ask, str)
    time.sleep(0.05)
    assert p.poll() is None
