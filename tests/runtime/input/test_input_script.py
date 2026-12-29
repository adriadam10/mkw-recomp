"""runtime/input/input_script.c's built-in phase scripts (MKW_QUICK_RACE), read from the source:

- tt presses A on MenuTimeAttackPre before MenuTimeAttackMain: 1.9.0 waits there for a course's layout (Mario Bros.
  Circuit / Mario Bros. Circuit 2) and without that press the run never left it (#1132: no ReadyRace in 240 s).
- the kart select and the cup list keep pressing A until the next screen starts: with the turbo at 3.4x their one press
  came before the screen took it, and the benchmark stayed on the karts (#1463).

Usage: uv run pytest tests/runtime/input/test_input_script.py
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/input/input_script.c"


def script(name: str) -> list[str]:
    """The press lines of `static const char *const NAME[] = {...};`, in order."""
    m = re.search(r"static const char \*const " + name + r"\[\] = \{(.*?)\};", SOURCE.read_text(), re.S)
    assert m, f"{name} not found in {SOURCE}"
    return re.findall(r'"([^"]*)"', m.group(1))


@pytest.mark.parametrize(("name", "screen", "after"), [
    ("quick_gp", "PartsSelectEx", "GrandprixListup"),
    ("quick_gp", "GrandprixListup", "IntoRace2"),
    ("quick_tt", "PartsSelectEx", "VSStageSelect"),
])  # fmt: skip
def test_a_screen_is_pressed_until_the_next_one_starts(name: str, screen: str, after: str):
    lines = script(name)
    last = [line for line in lines if line.startswith(f"{screen}+")][-1]
    _, button, hold, every, until, node = last.split()
    assert (button, until, node) == ("A", "until", after)
    assert int(hold) > 60 * 600 and 60 <= int(every) <= 180
    assert any(line.startswith(f"{after}+") for line in lines)


def test_tt_picks_the_course_layout_before_the_time_trial_menu():
    lines = script("quick_tt")
    phases = [line.split("+")[0] for line in lines]
    assert "MenuTimeAttackPre" in phases, lines
    pre = phases.index("MenuTimeAttackPre")
    assert lines[pre].split()[1] == "A"
    assert pre < phases.index("MenuTimeAttackMain")
