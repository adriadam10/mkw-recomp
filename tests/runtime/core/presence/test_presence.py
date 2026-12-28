"""Discord presence: the phase it shows (phase_text) and the course of a Grand Prix road (interstage_to), cut from the
source: the "To" between two courses follows a lowercase letter or a digit and comes before a capital, so a road that
starts at ToadFactory names the course it leads to, not "adFactory..." (5db6bea9: 11 of 1.0.0's 202 roads).

Usage: uv run pytest tests/runtime/core/presence/test_presence.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/core/presence/presence.c"

HARNESS = r"""
#include <stdio.h>
#include <string.h>

#include "to.inc"

int main(int argc, char **argv) {
    const char *to = interstage_to(argv[1]);
    printf("[%s]\n", to ? to : "none");
    (void)argc;
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"to.inc": srccut.function(SOURCE, "static const char *interstage_to(")}
    return srccut.build(tmp_path_factory.mktemp("presence"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("road", "course"),
    [
        ("InterStageEx1_ToadFactoryToChocoMountain_A_01", "ChocoMountain_A_01"),  # 5db6bea9
        ("InterStageEx1_MarioBros2ToToadFactory_A_01", "ToadFactory_A_01"),  # after a digit
        ("InterStage_DesertHillsToShyGuyBazaar_B", "ShyGuyBazaar_B"),
        ("InterStage_ToadFactory_A", "none"),  # no road's "To"
        ("Course_Tokyo", "none"),
    ],
)
def test_a_roads_course_follows_the_right_to(exe: Path, road: str, course: str) -> None:
    r = srccut.run(exe, road)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == f"[{course}]"


PHASE = r"""
#include <stdio.h>
#include <stdlib.h>

#include "phase.inc"

int main(int argc, char **argv) {
    if (argc != 4) return 2;
    printf("%s\n", phase_text(atoi(argv[1]), atoi(argv[2]), atoi(argv[3])));
    return 0;
}
"""


@pytest.fixture(scope="module")
def phase(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"phase.inc": srccut.function(SOURCE, "static const char *phase_text(")}
    return srccut.build(tmp_path_factory.mktemp("phase"), PHASE, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(
    ("racing", "mode", "course_on", "text"),
    [
        ("0", "0", "0", "Starting the game"),
        ("1", "0", "0", "In the menus"),
        ("1", "0", "1", "Driving"),  # free roam, or a course whose files were kept: it said "In the menus"
        ("2", "1", "1", "Grand Prix"),
        ("2", "0", "0", "Racing"),  # the race loads: its file is open, the course not shown yet
    ],
)
def test_driving_is_never_called_the_menus(phase: Path, racing: str, mode: str, course_on: str, text: str) -> None:
    r = srccut.run(phase, racing, mode, course_on)
    assert r.returncode == 0 and r.stdout.strip() == text
