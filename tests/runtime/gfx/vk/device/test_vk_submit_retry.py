"""A queue submission refused for lack of memory is made again (runtime/gfx/vk/device/vk_submit_retry.c, cut from the
real source, against a scripted driver): it goes on once the driver takes it, gives up after 5 s, and any other error is
returned at once (#437 #878 #1269).

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_submit_retry.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_submit_retry.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int VkResult;
enum { VK_SUCCESS = 0, VK_ERROR_OUT_OF_HOST_MEMORY = -1, VK_ERROR_OUT_OF_DEVICE_MEMORY = -2, LOST = -4 };
#define rt_log(...) (printf(__VA_ARGS__), puts(""))
static int plat_inc32(volatile int32_t *p) { return ++*p; }
static int slept;
static void plat_sleep_ms(uint32_t ms) { slept += (int)ms; }
#include "retry.inc"

int main(int argc, char **argv) {   // the driver answers argv[1], argv[2] times, then takes the submission
    (void)argc;
    int error = atoi(argv[1]), times = atoi(argv[2]), calls = 0, ms = 0;
    VkResult r;
    do r = calls++ < times ? error : VK_SUCCESS;
    while (vk_submit_again(r, &ms));
    printf("%d %d %d\n", r, calls, slept);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text(encoding="utf-8")
    cuts = {"retry.inc": text[text.index("#define SUBMIT_RETRY_MS") :]}
    return srccut.build(tmp_path_factory.mktemp("retry"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def test_taken_at_once_logs_nothing(exe: Path) -> None:
    assert srccut.run(exe, "0", "0").stdout == "0 1 0\n"


@pytest.mark.parametrize("error", ["-1", "-2"])
def test_refused_for_memory_is_made_again(exe: Path, error: str) -> None:
    out = srccut.run(exe, error, "3").stdout.splitlines()
    assert out == ["vk: the driver had no memory for a submission for 60 ms, then took it", "0 4 60"]


def test_gives_up_after_5_s(exe: Path) -> None:
    assert srccut.run(exe, "-2", "100000").stdout == "-2 251 5000\n"


def test_a_lost_device_is_returned_at_once(exe: Path) -> None:
    assert srccut.run(exe, "-4", "100000").stdout == "-4 1 0\n"
