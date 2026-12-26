"""The benchmark (runtime/core/diag/benchmark.c, bench_stats.h; MKW_BENCHMARK=1), without the game:

- the numbers of a set of frame intervals: mean, 1 % and 0.1 % lows, the slowest frame, and hitches, which a PC slow on
  every frame does not have.
- a run: nothing counts before the start line nor in the settling frames; then exactly FRAMES frames, one text in the
  game folder whose first line the start screen shows, and one way out (the start screen, or the end without one).
- a race that never comes is given up instead of leaving the game running.
- its settings go into the environment, where they win over mkw.ini, only for a benchmark, and all come out again
  before the start screen runs: the player's next game is a normal one.

Usage: uv run pytest tests/runtime/core/diag/test_benchmark.py
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/diag/benchmark.c"

STATS = r"""
#include <stdio.h>
#include "bench_stats.h"
int main(int argc, char **argv) {
    static uint32_t us[10000];
    uint32_t n = 0;
    for (int i = 1; i + 1 < argc; i += 2)
        for (int k = atoi(argv[i]); k > 0; k--) us[n++] = (uint32_t)atoi(argv[i + 1]);
    BenchStats s;
    int ok = bench_stats(us, n, &s);
    printf("%d %.2f %.2f %.2f %.1f %.1f %u %.3f\n", ok, s.fps, s.low1, s.low01, s.p99_ms, s.worst_ms, s.hitches, s.seconds);
    return 0;
}
"""

RUN = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "bench_stats.h"
#define PLAT_PATH_MAX 1024
typedef struct { const char *display; } RtVersion;
static const RtVersion version = {"1.9.0"};
static const RtVersion *rt_version(void) { return &version; }
const char rt_port_version[] = "9.9.9";
static uint64_t clock_ns = 1;
static int64_t since = -1;
static int from_start, to_start, closed;
static const char *folder;
static uint64_t kern_now_ns(void) { return clock_ns; }
static int64_t seqwatch_since_us(void) { return since; }
static int rt_from_start_screen(void) { return from_start; }
static void gfx_window_request_to_start(void) { to_start++; }
static void gfx_window_request_close(void) { closed++; }
static const char *cfg_game_dir(void) { return folder; }
static const char *cfg_get(const char *k) { const char *v = getenv(k); return v && *v ? v : NULL; }
#ifdef _WIN32
static int plat_setenv(const char *k, const char *v) { return !_putenv_s(k, v); }   // (an empty value removes it)
#else
static int plat_setenv(const char *k, const char *v) { return *v ? !setenv(k, v, 1) : !unsetenv(k); }
#endif
static int sysinfo_text(char *b, size_t n) { return snprintf(b, n, "GPU: a GPU\n"); }
static void rt_log(const char *f, ...) { va_list a; va_start(a, f); vfprintf(stderr, f, a); va_end(a); fputc('\n', stderr); }
static int plat_file_write_atomic(const char *p, const void *d, size_t n) {
    FILE *f = fopen(p, "wb");
    if (!f) return 0;
    fwrite(d, 1, n, f);
    return !fclose(f);
}
static uint8_t *plat_file_read(const char *p, uint64_t *n) {
    FILE *f = fopen(p, "rb");
    if (!f) return NULL;
    uint8_t *b = calloc(1, 30000);
    *n = fread(b, 1, 29999, f);
    fclose(f);
    return b;
}
#include "bench.inc"
static void frames(int n, uint64_t ms) { while (n--) clock_ns += ms * 1000000, bench_frame(ms * 1000000); }
static int env_left(void) {
    int n = 0;
    for (size_t i = 0; i < sizeof env / sizeof *env; i++) n += getenv(env[i][0]) != NULL;
    return n;
}
int main(int argc, char **argv) {
    (void)argc;
    folder = argv[1], from_start = atoi(argv[3]);
    bench_env();
    printf("env %d fps %s\n", env_left(), getenv("MKW_FPS") ? getenv("MKW_FPS") : "-");
    if (!strcmp(argv[2], "never")) {
        frames(700, 1000);
    } else {
        frames(500, 100);   // the menus and the loading: not measured
        since = 0;
        frames(SETTLE, 200);
        frames(FRAMES - 1, 20);
        printf("early %d\n", to_start + closed);
        frames(50, 20);
    }
    printf("start screen %d closed %d\n", to_start, closed);
    static char text[30000], line[200];
    int have = bench_last(text, sizeof text, line, sizeof line);
    printf("last %d [%s]\n", have, line);
    bench_env_clear();
    bench_ask(1);
    printf("asked %s", getenv("MKW_BENCHMARK") ? "on" : "off");
    bench_ask(0);
    printf(", a normal Play %s\n", getenv("MKW_BENCHMARK") ? "on" : "off");
    printf("env after %d, benchmark %s\n", env_left(), getenv("MKW_BENCHMARK") ? "on" : "off");
    return 0;
}
"""


def stats(tmp_path: Path, *groups: int) -> list[float]:
    exe = srccut.build(tmp_path, STATS, {"bench_stats.h": (SOURCE.parent / "bench_stats.h").read_text()})
    return [float(v) for v in srccut.run(exe, *map(str, groups)).stdout.split()]


@pytest.mark.parametrize(
    ("groups", "want"),
    [
        # 990 frames of 10 ms, 9 of 40 and one of 100: the 1 % low is the best of the ten slowest
        ((990, 10000, 9, 40000, 1, 100000), [1, 96.53, 25.0, 10.0, 40.0, 100.0, 1, 10.36]),
        ((100, 60000), [1, 16.67, 16.67, 16.67, 60.0, 60.0, 0, 6.0]),  # 60 ms every frame: slow, no hitch
        ((), [0, 0, 0, 0, 0, 0, 0, 0]),
    ],
)
def test_the_numbers(tmp_path: Path, groups: tuple[int, ...], want: list[float]) -> None:
    assert stats(tmp_path, *groups) == pytest.approx(want, abs=0.01)


@pytest.fixture
def exe(tmp_path: Path) -> Path:
    body = re.sub(r"^#include .*\n", "", SOURCE.read_text(), flags=re.M)
    body = re.sub(r"^(extern const char rt_port|void gfx_window_request).*\n", "", body, flags=re.M)
    return srccut.build(
        tmp_path, RUN, {"bench.inc": body, "bench_stats.h": (SOURCE.parent / "bench_stats.h").read_text()}
    )


def run(exe: Path, folder: Path, how: str, from_start: int, monkeypatch: pytest.MonkeyPatch, on: str = "1") -> str:
    monkeypatch.setenv("MKW_BENCHMARK", on)
    monkeypatch.delenv("MKW_FPS", raising=False)
    return srccut.run(exe, str(folder), how, str(from_start)).stdout


def test_a_run_measures_the_race_only(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = run(exe, tmp_path, "race", 1, monkeypatch)
    assert "early 0\n" in out and "start screen 1 closed 0\n" in out
    assert "last 1 [50.0 fps, 1 % low 50.0, 0.1 % low 50.0]" in out  # the 100 and 200 ms frames before are not in
    text = (tmp_path / "benchmark.txt").read_text()
    assert "port 9.9.9, game 1.9.0" in text and "3600 frames in 72.0 s" in text and "GPU: a GPU" in text


def test_without_a_start_screen_the_game_ends(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "start screen 0 closed 1\n" in run(exe, tmp_path, "race", 0, monkeypatch)


def test_a_race_that_never_comes_is_given_up(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = run(exe, tmp_path, "never", 1, monkeypatch)
    assert "start screen 1 closed 0\n" in out and "last 0 []" in out


def test_its_settings_leave_with_it(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = run(exe, tmp_path, "race", 1, monkeypatch)
    assert re.search(r"^env [1-9]\d* fps 60$", out, re.M) and "env after 0, benchmark off" in out
    assert "asked on, a normal Play off\n" in out   # the start screen's two ways in


def test_a_normal_run_is_left_alone(exe: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = run(exe, tmp_path, "race", 1, monkeypatch, on="0")
    assert "env 0 fps -" in out and "start screen 0 closed 0" in out and not (tmp_path / "benchmark.txt").exists()
