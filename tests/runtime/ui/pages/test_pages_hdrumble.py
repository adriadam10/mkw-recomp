"""The native HDrumble page (runtime/ui/pages/hdrumble) without a window, GPU, runtime or RenHDrum:
test_pages_hdrumble.cpp is built with settings_rows.cpp and hdrumble_view.cpp (not hdrumble.cpp or hdrumble_art.cpp),
the UI kit's sources, ImGui's four .cpp files and the rasteriser of tests/_lib/ui. It drives the page over a fake
HdRumbleSource (toggle, slider clamped visually at 2x default while arrows reach real max, speaker choice, Advanced
route, Reset confirmation modal, no-controller state, InitialFocus) and compares five renders with golden PNGs in
golden/ beside it (pages_hdrumble*.png).

Usage: uv run pytest tests/runtime/ui/pages/test_pages_hdrumble.py
"""

from pathlib import Path

import pytest

import uibuild
from ui_sources import src, tree

PAGES = uibuild.ROOT / "runtime/ui/pages"
GOLDEN = uibuild.ROOT / "tests/runtime/ui/pages/golden"
VIEWS = ["settings_rows.cpp", "hdrumble_view.cpp"]


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cxx = uibuild.find_cxx()
    if not cxx:
        pytest.skip("no C++ compiler (set CXX, or install clang++ or zig)")
    work = tmp_path_factory.mktemp("test_pages_hdrumble")
    base, log = uibuild.base(cxx)
    incs = [*uibuild.kit_includes(), *tree(PAGES), uibuild.ROOT / "runtime/plugin"]
    srcs = [*(src(PAGES, v) for v in VIEWS), Path(__file__).with_name("test_pages_hdrumble.cpp")]
    mine, log2 = uibuild.compile_all(cxx, uibuild.CXXFLAGS, srcs, incs)
    ours = uibuild.our_warnings(log + log2, (*(str(src(PAGES, v)) for v in VIEWS), "settings_rows.h", "hdrumble_view.h", "test_pages_hdrumble.cpp"))
    assert not ours, "\n".join(ours)
    return uibuild.link(cxx, base + mine, work / "test_pages_hdrumble")


def test_ui_pages_hdrumble(exe: Path) -> None:
    uibuild.run_golden(exe, GOLDEN, ("pages_hdrumble*.png",))
