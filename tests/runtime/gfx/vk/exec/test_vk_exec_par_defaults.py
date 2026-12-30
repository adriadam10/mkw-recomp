"""The replay chunks' defaults by CPU (runtime/gfx/vk/exec/vk_exec_par.c chunk_threads, cost_default), cut from the real
source: with 8 to 11 logical CPUs four chunk threads and MKW_REPLAY_PAR_COST on, where three threads were full and the
replay waited for them; with 12 five threads and the cuts by cost too, where a four-player race waited for each view's
heavy chunk (27/12/2026); every other CPU keeps what it had, since with 24 the cuts by cost left the frame as it was.

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_exec_par_defaults.py
"""

from __future__ import annotations

from pathlib import Path

import pytest
import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_exec_par.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const char *value;
static int warned;
static const char *cfg_get(const char *name) { (void)name; return value; }
static void rt_log(const char *fmt, ...) { (void)fmt; warned++; }
#include "defaults.inc"

int main(int argc, char **argv) {
    if (argc == 4 && !strcmp(argv[1], "draws")) {
        value = argv[3];
        int a = draw_limit("MKW_REPLAY_PAR_DRAWS", chunk_default(atoi(argv[2])));
        int b = draw_limit("MKW_REPLAY_PAR_DRAWS_B", 0);
        printf("%d %d %d\n", a, b, warned);
        return 0;
    }
    for (int i = 1; i < argc; i++) {
        uint32_t cpus = (uint32_t)atoi(argv[i]);
        printf("%u: %d %s\n", cpus, chunk_threads(cpus), cost_default(cpus));
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = ("static int chunk_threads(", "static const char *cost_default(", "static int chunk_default(", "static int draw_limit(")
    cut = "\n".join(srccut.function(SOURCE, head) for head in heads)
    cut = srccut.between(SOURCE, "#define CHUNK_DRAWS_8", "#define MAX_THREADS") + srccut.between(SOURCE, "#define COST_CB", "#define COST_NB") + cut
    return srccut.build(tmp_path_factory.mktemp("par_defaults"), HARNESS, {"defaults.inc": cut})


def defaults(exe: Path, *cpus: int) -> list[str]:
    r = srccut.run(exe, *(str(c) for c in cpus))
    assert r.returncode == 0, r.stdout + r.stderr
    return [line.split(": ")[1] for line in r.stdout.splitlines()]


def test_eight_to_eleven_cpus_get_a_fourth_thread_and_cuts_by_cost(exe: Path) -> None:
    assert defaults(exe, 8, 10, 11) == ["4 1"] * 3


def test_twelve_cpus_get_five_threads_and_cuts_by_cost(exe: Path) -> None:
    assert defaults(exe, 12) == ["5 1"]


def test_every_other_cpu_keeps_its_defaults(exe: Path) -> None:
    assert defaults(exe, 0, 1, 3) == ["1 0"] * 3  # 0: the count is unknown
    assert defaults(exe, 4, 6, 7) == ["2 0"] * 3
    assert defaults(exe, 13, 16, 24, 32) == ["5 0"] * 4


@pytest.mark.parametrize(("cores", "size"), [(0, 384), (4, 384), (7, 384), (8, 160), (16, 160)])
def test_chunk_limit_uses_physical_cores_and_accepts_explicit_overrides(exe: Path, cores: int, size: int) -> None:
    for value in ("", "0"):
        assert srccut.run(exe, "draws", str(cores), value).stdout.strip() == f"{size} 0 0"
    assert srccut.run(exe, "draws", str(cores), "256").stdout.strip() == "256 256 0"


@pytest.mark.parametrize("value", ["-1", "180draws", "2147483647", "999999999999999999999"])
def test_invalid_or_overflowing_draw_limits_warn_and_fall_back(exe: Path, value: str) -> None:
    assert srccut.run(exe, "draws", "8", value).stdout.strip() == "160 0 2"
