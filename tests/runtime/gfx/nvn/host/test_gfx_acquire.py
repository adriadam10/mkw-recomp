"""How long a present waits for a swapchain image (runtime/gfx/nvn/host/gfx_acquire.c), the whole file run against a
simulated display and a game that presents every 33 ms unless an acquire holds it:

- a display that gives one image back every 500 ms (RL230213: the game ran at 0.08x) leaves the game at full speed, still
  shows what it can, and once it is quick again no picture is left out;
- a display that never gives one has its swapchain made again once, after 3 s; three errors in a row do it at once;
- a healthy display, and a single slow image, change nothing after it; a capture waits for every picture.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_acquire.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_acquire.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { VK_SUCCESS = 0, VK_NOT_READY = 1, VK_TIMEOUT = 2, VK_SUBOPTIMAL_KHR = 1000001003, LOST = -4 };
#define rt_log(...) (printf(__VA_ARGS__), puts(""))
#include "acquire.inc"

#define MS 1000000ull
static uint64_t now = 1000 * MS, next_image, period;   // the display: an image every period, 0: none
static int shown, left_out, remakes;

static void present(int every) {
    uint64_t t0 = now, wait = gfx_acquire_wait(every);
    int r;
    if (period && next_image <= t0 + wait) {
        if (next_image > now) now = next_image;
        next_image = now + period, r = VK_SUCCESS, shown++;
    } else {
        now += wait, r = wait ? VK_TIMEOUT : VK_NOT_READY, left_out++;
    }
    remakes += gfx_acquire_done(r, t0, now);
    if (now < t0 + 33 * MS) now = t0 + 33 * MS;   // the game's own pace
}

static int frames_in(uint64_t ms, int every) {   // the game's frames in ms of time
    int n = 0;
    shown = left_out = remakes = 0;
    for (uint64_t end = now + ms * MS; now < end; n++) present(every);
    return n;
}

static void line(const char *what, int n) { printf("%s %d %d %d %d\n", what, n, shown, left_out, remakes); }

int main(void) {
    period = 8 * MS;
    line("healthy", frames_in(9900, 0));
    next_image = now + 150 * MS;
    line("hitch", frames_in(9900, 0));
    period = 500 * MS;
    line("late", frames_in(9900, 0));
    line("capture", frames_in(9900, 1));
    period = 8 * MS;
    frames_in(1000, 0);
    line("again", frames_in(9900, 0));
    period = 0;
    line("none", frames_in(9900, 0));
    period = 8 * MS, next_image = now;
    frames_in(1000, 0);
    int n = 0;
    for (int i = 1; i <= 6; i++)
        if (gfx_acquire_done(LOST, now, now)) n = n * 10 + i;
    printf("errors %d\n", n);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> dict[str, list[int]]:
    text = SOURCE.read_text(encoding="utf-8")
    source = text[text.index("#define ACQ_WAIT") :]
    exe = srccut.build(tmp_path_factory.mktemp("acquire"), HARNESS, {"acquire.inc": source},
                       flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = [x.split() for x in r.stdout.splitlines() if not x.startswith("gfx:")]
    return {x[0]: [int(v) for v in x[1:]] for x in lines}


def test_a_healthy_display_leaves_nothing_out(out: dict[str, list[int]]) -> None:
    assert out["healthy"] == [300, 300, 0, 0]


def test_one_slow_image_leaves_out_a_few_pictures_only(out: dict[str, list[int]]) -> None:
    frames, _, left_out, remakes = out["hitch"]
    assert frames >= 295 and left_out <= 3 and remakes == 0


def test_a_late_display_does_not_slow_the_game(out: dict[str, list[int]]) -> None:
    frames, shown, _, remakes = out["late"]
    assert frames >= 290 and remakes == 0  # 0.08x before: 20 frames of 300
    assert shown >= 18


def test_a_capture_waits_for_each_picture(out: dict[str, list[int]]) -> None:
    frames, shown, left_out, _ = out["capture"]
    assert frames == shown <= 21 and left_out == 0


def test_every_picture_is_shown_once_the_display_is_quick_again(out: dict[str, list[int]]) -> None:
    assert out["again"] == [300, 300, 0, 0]


def test_no_image_at_all_makes_the_swapchain_again_once(out: dict[str, list[int]]) -> None:
    frames, shown, _, remakes = out["none"]
    assert frames >= 295 and shown == 0 and remakes == 1


def test_three_errors_in_a_row_make_it_again_once(out: dict[str, list[int]]) -> None:
    assert out["errors"] == [3]
