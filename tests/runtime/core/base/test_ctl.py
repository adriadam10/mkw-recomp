"""MKW_CTL's command parser (runtime/core/base/ctl.c ctl_run), cut from the source with every command's target
stubbed to print what it was given:

- `drawstacks [N]` asks nvn_dstk for N frames (1 by default) (7cee2258, #430's diagnosis).
- `mem ADDR SIZE PATH` commits the range before fwrite hands it to the kernel (ea2c227a, #198: Windows' lazy commit
  left the pages reserved and the write failed), and the file holds the bytes.
- `focus 0|1` reaches the window as a focus change; anything else is an unknown command (c85d03c7, #83).
- `threads` ends with an answer: tools/runner/ctl.py waited 10 s for one while the slow load it looked at went on.
- the line ending is cut, `set` splits its key from the value, `dump` reads ubo, lut and log N.

Usage: uv run pytest tests/runtime/core/base/test_ctl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/base/ctl.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

// a fix undone (tools/tests/undo_fix.py) leaves its stub unused
#pragma GCC diagnostic ignored "-Wunused-function"

struct { uint64_t frames; } gfx_counters = {42};
int flight_on = 1;
static unsigned char guest[64];

__attribute__((format(printf, 1, 2))) static void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vprintf(fmt, ap);
    va_end(ap);
    printf("\n");
}
static void rt_shot_request(const char *p, int whole) { (void)whole; printf("shot(%s)\n", p); }
static void cfg_set(const char *k, const char *v) { printf("cfg_set(%s,%s)\n", k, v); }
static void vk_present_screen_shot(const char *p) { printf("screen(%s)\n", p); }
static int vk_dump_rearm(const char *d, int ubo, int luts, int logn) {
    printf("dump(%s,%d,%d,%d)\n", d, ubo, luts, logn);
    return 1;
}
static void kern_dump_threads(void) { printf("threads\n"); }
static void flight_request(void) { printf("flight\n"); }
static int input_script_inject(const char *a) { return *a != 0; }
static void vk_texture_report(uint64_t a) { printf("tex(%llx)\n", (unsigned long long)a); }
static void mem_io_read(uint64_t a, uint64_t n) {
    printf("commit(%s,%llu)\n", a == (uintptr_t)guest ? "guest" : "other", (unsigned long long)n);
}
static int cap_request(const char *d, int n) { printf("capture(%s,%d)\n", d, n); return 1; }
static void nvn_dstk_request(int n) { printf("dstk(%d)\n", n); }
static void seqwatch_log_active(void) { printf("seq\n"); }
static void freeze_set(int on, long long n) { printf("freeze(%d,%lld)\n", on, n); }
static void race_finish(void) { printf("finish\n"); }
static void hide_hud(int want) { printf("hud(%d)\n", want); }
static void vram_log_now(void) { printf("vram\n"); }
static int vk_vram_full(void) { return 0; }
static void menu_test_now(void) { printf("menu\n"); }
static void vk_mem_relieve(uint64_t b, const char *why) { printf("relieve(%llu,%s)\n", (unsigned long long)b, why); }
static uint64_t plat_now_ns(void) { return 0; }
static void plat_heap_trim(void) {}
static void plat_heap_stats(uint64_t *a, uint64_t *b, uint64_t *c) { *a = *b = *c = 0; }
static void plat_process_memory(uint64_t *a, uint64_t *b) { *a = *b = 0; }
static void seqwatch_exit(void) { printf("exit\n"); }
static void gfx_window_request_restart(void) { printf("restart\n"); }
static void gfx_window_focus_changed(int on) { printf("focus_changed(%d)\n", on); }

#include "ctl_run.inc"

// each argument is a command line; "@mem PATH" is mem over the guest buffer (its address known only here)
int main(int argc, char **argv) {
    for (int i = 0; i < 64; i++) guest[i] = (unsigned char)(i * 3);
    for (int i = 1; i < argc; i++) {
        char line[512];
        if (!strncmp(argv[i], "@mem ", 5))
            snprintf(line, sizeof line, "mem %llx 40 %s\n", (unsigned long long)(uintptr_t)guest, argv[i] + 5);
        else
            snprintf(line, sizeof line, "%s", argv[i]);
        ctl_run(line);
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"ctl_run.inc": srccut.function(SOURCE, "void ctl_run(")}
    return srccut.build(tmp_path_factory.mktemp("ctl"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def ctl(exe: Path, *lines: str) -> list[str]:
    r = srccut.run(exe, *lines)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_drawstacks_asks_for_n_frames(exe: Path) -> None:
    assert ctl(exe, "drawstacks") == ["dstk(1)"]
    assert ctl(exe, "drawstacks 5") == ["dstk(5)"]


def test_threads_answers_once_they_are_written(exe: Path) -> None:
    assert ctl(exe, "threads") == ["threads", "ctl: threads above, at frame 42"]


def test_mem_commits_the_range_before_writing(exe: Path, tmp_path: Path) -> None:
    out = tmp_path / "mem.bin"
    lines = ctl(exe, f"@mem {out}")
    assert lines[0] == "commit(guest,64)"  # 0x40 bytes of the guest buffer, before the fwrite (#198)
    assert lines[1].endswith(f"64 bytes to {out}")
    assert out.read_bytes() == bytes(i * 3 for i in range(64))


def test_mem_where_nothing_is_mapped_writes_nothing(exe: Path, tmp_path: Path) -> None:
    """A tool that follows the game's pointers reads a stale one sooner or later: the run died of it (#1543)."""
    out = tmp_path / "mem.bin"
    assert ctl(exe, f"mem 3f8 8 {out}", "frame")[1:] == [f"ctl: mem 0x3f8: 0 bytes to {out}", "ctl: frame 42"]
    assert out.read_bytes() == b""


def test_mem_without_a_path_is_refused(exe: Path) -> None:
    assert ctl(exe, "mem 1000 10") == ["ctl: mem 1000 10: needs ADDR SIZE PATH (hex) and a writable path"]


def test_focus_reaches_the_window(exe: Path) -> None:
    assert ctl(exe, "focus 0") == ["focus_changed(0)", "ctl: focus 0 at frame 42"]
    assert ctl(exe, "focus 1")[0] == "focus_changed(1)"
    assert ctl(exe, "focus 2") == ["ctl: unknown command: focus 2"]


def test_a_setting_of_the_environment_is_not_said_to_change(exe: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MKW_FPS", "120")
    assert ctl(exe, "set MKW_FPS 30") == [
        "ctl: set MKW_FPS refused: the run started with MKW_FPS=120 in its environment, which wins"
    ]


def test_line_ending_set_and_dump(exe: Path) -> None:
    assert ctl(exe, "set MKW_FPS 30\r\n") == ["cfg_set(MKW_FPS,30)", "ctl: set MKW_FPS = 30 at frame 42"]
    assert ctl(exe, "set MKW_HUD")[0] == "cfg_set(MKW_HUD,)"
    assert ctl(exe, "dump d ubo")[0] == "dump(d,1,0,0)"
    assert ctl(exe, "dump d lut")[0] == "dump(d,0,1,0)"
    assert ctl(exe, "dump d log 7")[0] == "dump(d,0,0,7)"
    assert ctl(exe, "step 3", "resume", "pause") == ["freeze(1,3)", "freeze(0,0)", "freeze(1,0)"]
    assert ctl(exe, "finish", "hud") == ["finish", "hud(-1)"]
