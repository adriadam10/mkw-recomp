"""How the game's program ends on Linux (plat_exit of runtime/platform/linux_sys.c) and how it becomes another one
(plat_exec_fresh of linux.c: Close game and Restart game), cut from the source with what they call scripted.

- both stop a wheel's forces, wait for the GPU and write the counts of a build that is being trained: Close game and
  Restart game replaced the program with the GPU still at work, and an AMD one kept the clocks asked for the game.
- after a fatal error (70) or a crash (71) the GPU is not waited for: it may be what failed.

Usage: uv run pytest tests/runtime/platform/test_linux_exit.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import srccut

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc and weak symbols")
PLATFORM = Path(__file__).resolve().parents[3] / "runtime/platform"

HARNESS = r"""
#define _GNU_SOURCE
#include <dirent.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#define BORN_FDS 1024
static unsigned char born_fd[BORN_FDS / 8];
static pthread_mutex_t bg_lock = PTHREAD_MUTEX_INITIALIZER;
static cpu_set_t bg_set;
static int bg_set_known;
static void wheel_ffb_shutdown(void) { printf("wheel "); }
void vk_exit_idle(void) { printf("gpu "); }
int __llvm_profile_write_file(void) { return printf("counts "); }
void rt_gamelib_exit(void) { printf("game counts "); }
#include "ends.inc"
int main(int argc, char **argv) {
    (void)argc;
    if (!strcmp(argv[1], "become")) {
        int fd = open("/dev/null", O_RDONLY);
        plat_exec_fresh();
        printf("closes %d", fcntl(fd, F_GETFD) & FD_CLOEXEC);
        fflush(stdout);
        _exit(0);
    }
    plat_exit(atoi(argv[1]));
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = (
        srccut.function(PLATFORM / "linux_sys.c", "void linux_game_ends(int clean) {")
        + srccut.function(PLATFORM / "linux_sys.c", "void plat_exit(int code) {")
        + srccut.function(PLATFORM / "linux.c", "void plat_exec_fresh(void) {")
    )
    return srccut.build(tmp_path_factory.mktemp("exit"), HARNESS, {"ends.inc": cut})


@pytest.mark.parametrize(
    ("how", "said"),
    [
        ("0", "wheel gpu counts game counts "),
        ("70", "wheel counts game counts "),
        ("71", "wheel counts game counts "),
        ("become", "wheel gpu counts game counts closes 1"),
    ],
)
def test_what_is_done_before_the_end(exe: Path, how: str, said: str) -> None:
    r = srccut.run(exe, how)
    assert (r.stdout, r.returncode) == (said, 0 if how == "become" else int(how)), r.stderr
