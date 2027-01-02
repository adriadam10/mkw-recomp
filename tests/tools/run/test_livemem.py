"""tools/run/livemem.py over a small C program that plays the game: a field reached through two pointers, which one
function writes ten times a second, with real-time signals arriving all the time (the runtime lives on them).

- peek follows `->` and reads each type; nothing mapped is said, not a traceback.
- who names the writer, its old and new values, and leaves the process running when it ends, by hits or by time.
- the run's version comes from its log's copy of the game.

Usage: uv run pytest tests/tools/run/test_livemem.py
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path
import shutil
import subprocess
import sys
import time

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
static void *noise(void *main_thread) { for (;;) { pthread_kill(*(pthread_t *)main_thread, SIGRTMIN + 4); usleep(3000); } }
int main(void) {
    prctl(PR_SET_PTRACER, PR_SET_PTRACER_ANY, 0, 0, 0);
    signal(SIGRTMIN + 4, nothing);
    pthread_t me = pthread_self(), t;
    pthread_create(&t, 0, noise, &me);
    printf("%p %d\n", (void *)&root, getpid()); fflush(stdout);
    for (int i = 0;; i++) { f_7000526e20(i); for (int k = 0; k < 20; k++) usleep(5000); }
}
"""


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory):  # noqa: ANN201
    if not shutil.which("cc") or sys.platform != "linux":
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("livemem")
    (d / "a.c").write_text(PROGRAM)
    subprocess.run(["cc", "-g", "-O1", "-pthread", "-o", str(d / "mkw"), str(d / "a.c")], check=True)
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


def test_the_version_is_the_copys() -> None:
    assert livemem.game_of("[host] NUP /x/mkw-1.9.0.nup: title") == 190
    assert livemem.game_of("scene order: not known for game version 1.0.0") == 100
