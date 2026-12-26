"""How the process ends on Windows (plat_exit and plat_exit_now of runtime/platform/win32_sys.c), cut from the source and
built on any host with Win32's two calls scripted: a quit goes through ExitProcess, a fatal error (70) or a crash (71)
through TerminateProcess alone, and both after the output is flushed.

Why: ExitProcess runs the DLLs' detach code with the other threads already stopped; one stopped inside a GPU driver
that has lost the device leaves the process alive for ever, holding the profile's lock (#925).

Usage: uv run pytest tests/runtime/platform/test_win32_exit.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

SOURCE = Path(__file__).resolve().parents[3] / "runtime/platform/win32_sys.c"

HARNESS = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned UINT;
static int flushes;
static int count_flush(FILE *f) { flushes++; return (fflush)(f); }
#define fflush(f) count_flush(f)
static void *GetCurrentProcess(void) { return NULL; }
static int end(const char *how, UINT code) { printf("%s %u flushed %d\n", how, code, flushes >= 2); exit(0); }
static int TerminateProcess(void *p, UINT code) { (void)p; return end("terminate", code); }
static _Noreturn void ExitProcess(UINT code) { end("exit", code); abort(); }
static void renhdrum_shutdown(void) { printf("rumble "); }
static void wheel_ffb_shutdown(void) { printf("wheel "); }
_Noreturn void plat_exit_now(int code);
#include "exit.inc"
int main(int argc, char **argv) {
    (void)argc;
    if (!strcmp(argv[1], "now")) plat_exit_now(atoi(argv[2]));
    plat_exit(atoi(argv[2]));
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = srccut.function(SOURCE, "void plat_exit_now(int code) {") + srccut.function(
        SOURCE, "void plat_exit(int code) {"
    )
    return srccut.build(tmp_path_factory.mktemp("exit"), HARNESS, {"exit.inc": body})


@pytest.mark.parametrize(
    ("how", "code", "said"),
    [
        ("quit", 0, "rumble wheel exit 0"),
        ("quit", 71, "rumble wheel terminate 71"),
        ("quit", 70, "rumble wheel terminate 70"),
        ("now", 70, "terminate 70"),
    ],
)
def test_ends_as_it_should(exe: Path, how: str, code: int, said: str) -> None:
    r = srccut.run(exe, how, str(code))
    assert r.stdout == f"{said} flushed 1\n", r.stderr
