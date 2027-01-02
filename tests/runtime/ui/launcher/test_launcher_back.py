"""B or Esc on the classic start screen (runtime/ui/launcher/launcher_back.h), on ImGui itself: with a question, an enlarged
picture or a list over the page the first press closes only that, and the next one leaves the page. On the Mods page one
press closed the question and left the page with it.

Usage: uv run pytest tests/runtime/ui/launcher/test_launcher_back.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

import uibuild

ROOT = Path(__file__).resolve().parents[4]
LAUNCHER = ROOT / "runtime/ui/launcher"


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cxx = uibuild.find_cxx()
    if not cxx:
        pytest.skip("no C++ compiler (set CXX, or install clang++ or zig)")
    base, _ = uibuild.compile_all(cxx, uibuild.CXXFLAGS, uibuild.harness(), uibuild.kit_includes())
    mine, log = uibuild.compile_all(
        cxx, uibuild.CXXFLAGS, [Path(__file__).with_suffix(".cpp")], [*uibuild.kit_includes(), ROOT / "runtime"]
    )
    ours = uibuild.our_warnings(log, ("test_launcher_back.cpp", "launcher_back.h"))
    assert not ours, "\n".join(ours)
    return uibuild.link(cxx, base + mine, tmp_path_factory.mktemp("launcher_back") / "test_launcher_back")


@pytest.mark.parametrize("key", ["b", "esc"])
@pytest.mark.parametrize("over", ["question", "picture", "list"])
def test_a_press_closes_what_is_over_the_page_and_no_more(exe: Path, over: str, key: str) -> None:
    out = subprocess.run([str(exe), over, key], capture_output=True, text=True, check=True, timeout=60).stdout
    assert out.splitlines() == ["over stays", "then left"]


@pytest.mark.parametrize("key", ["b", "esc"])
def test_with_nothing_over_it_the_page_is_left(exe: Path, key: str) -> None:
    out = subprocess.run([str(exe), "nothing", key], capture_output=True, text=True, check=True, timeout=60).stdout
    assert out.splitlines()[0] == "page left"


def test_every_page_of_the_start_screen_asks_it() -> None:
    """A page that read the keys itself would leave with a question open, as the Mods page did."""
    source = (LAUNCHER / "launcher.cpp").read_text(encoding="utf-8")
    asks = [line.strip() for line in source.splitlines() if "launcher_back_pressed()" in line]
    assert asks and all(line.startswith("if (ImGui::Button(menu_text(UI_LAUNCH_BACK))") for line in asks), asks   # a question's Back
    assert "ImGuiKey_Escape" not in source and "ImGuiKey_GamepadFaceRight" not in source
    assert "launcher_over_note(mods_browse_zoomed());\n        ImGui::Render();" in source
