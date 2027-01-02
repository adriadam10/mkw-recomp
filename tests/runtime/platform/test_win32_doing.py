"""What the system has this process's threads doing (runtime/platform/win32_doing.c), cut from the real source and run with
Win32's own calls: on Windows; Wine does not fill a thread's state, so there it only has to come back.

- win32_thread_doing: a thread in a loop runs or is ready, one asleep waits with its reason, and one that is gone is not found.
- plat_threads_doing: the thread in the loop by its name; not the one asleep, nor the caller.

Usage: uv run pytest tests/runtime/platform/test_win32_doing.py
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

import srccut
import winenv

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/platform/win32_doing.c"
MINGW = ROOT / "build/win/llvm-mingw/bin/x86_64-w64-mingw32-clang"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

#include "doing.inc"

static volatile LONG started, leave;
static DWORD WINAPI loops(void *p) {
    SetThreadDescription(GetCurrentThread(), L"vk replay");
    for (InterlockedIncrement(&started); !leave;) {}
    return (void)p, 0;
}
static DWORD WINAPI sleeps(void *p) {
    SetThreadDescription(GetCurrentThread(), L"asleep");
    for (InterlockedIncrement(&started); !leave;) Sleep(300);
    return (void)p, 0;
}

int main(void) {
    DWORD a, b;
    SetThreadDescription(GetCurrentThread(), L"the caller");
    HANDLE ha = CreateThread(NULL, 0, loops, NULL, 0, &a), hb = CreateThread(NULL, 0, sleeps, NULL, 0, &b);
    while (started < 2) Sleep(1);
    Sleep(50);
    char s[640] = "";
    win32_thread_doing(a, s, sizeof s), printf("loops %s\n", s);
    win32_thread_doing(b, s, sizeof s), printf("sleeps %s\n", s);
    printf("gone %d\n", win32_thread_doing(3, s, sizeof s));
    plat_threads_doing(s, sizeof s), printf("all %s\n", s);
    leave = 1;
    WaitForSingleObject(ha, INFINITE), WaitForSingleObject(hb, INFINITE);
    return 0;
}
"""


def test_what_the_system_says_of_each_thread(tmp_path: Path) -> None:
    wine = shutil.which("wine")
    if os.name != "nt" and not (MINGW.exists() and wine):
        pytest.skip("Win32 calls: Windows, or llvm-mingw (tools/build/windeps.py) and Wine")
    text = SOURCE.read_text(encoding="utf-8")
    cut = srccut.function(ROOT / "runtime/platform/win32_load.c", "void win32_name_of(")
    cut += text[text.index("// SystemProcessInformation") :]
    exe = srccut.build(tmp_path, HARNESS, {"doing.inc": cut}, cc=None if os.name == "nt" else str(MINGW))
    env = dict(os.environ) if os.name == "nt" else {**os.environ, **winenv.wine_env()}
    cmd = [str(exe)] if os.name == "nt" else [str(wine), str(exe)]
    with tempfile.TemporaryFile() as f:  # Wine's first process can start services that inherit a capture pipe
        p = subprocess.run(cmd, env=env, stdout=f, stderr=subprocess.DEVNULL, timeout=120)
        f.seek(0)
        out = dict(line.split(" ", 1) for line in f.read().decode().replace("\r\n", "\n").splitlines())
    assert p.returncode == 0
    assert out["gone"] == "0"
    if os.name != "nt":
        return
    assert out["loops"].startswith(("running, priority", "ready, no processor for it", "about to run"))
    assert out["sleeps"].startswith("waiting, reason ")
    assert "vk replay runs" in out["all"] or "vk replay has no processor" in out["all"]
    assert "asleep" not in out["all"]
    assert "the caller" not in out["all"]
