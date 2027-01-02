"""The native in-game overlay's view (runtime/ui/overlay) without a window, GPU, SDL or runtime: test_overlay_view.cpp is
built with the view (overlay_view.cpp, overlay_anim.h), the game's text entry (overlay_entry.cpp), the start screen's renderer of a mod's descriptors and its
routes (shell_modpage.cpp, shell_stack.cpp), the real UI registry (registry.c, compiled as C), the UI kit, ImGui's four
.cpp files and the rasteriser of tests/_lib/ui; the Settings page and the runtime's state are stubs inside the test.
It checks the picture's way into its tile and back, the view (opening with the picture and without, closing, the tabs
with LB / RB and the focus, Continue, Back, Quit game, the Mods tab) and a fake mod in the registry (its tab coming and
going while the overlay is open, its build answered for the game's host, its pages over a tab) and the game's text
entry (a code on the kit's number pad, a text on its keyboard, cancelled, withdrawn), then compares the Game tab, the
mod's tab, the Mods tab, the picture half way into its tile and the text entry's number pad and keyboard with golden
PNGs in golden/ beside it (overlay_*.png). A failed comparison leaves <name>.actual.png and <name>.diff.png in the test's temporary folder
(printed on failure).

The host (overlay_host.cpp: the menu's frame, Vulkan, SDL's events, the game's pad) is not built here: it needs the
running game. Regenerate the goldens with UPDATE_GOLDEN=1 (rewritten in place, then compressed) and look at the PNGs
before committing them.

Compilers: $CXX, else clang++, g++, `zig c++` (MKW_ZIG or zig on PATH); for registry.c $CC, else the C compiler
beside it (clang, gcc, `zig cc`). The overlay's files must build without a warning under -Wall -Wextra.

Usage: uv run pytest tests/runtime/ui/overlay/test_overlay_view.py
"""

from pathlib import Path

import pytest

import uibuild
from ui_sources import src, tree

RT = uibuild.ROOT / "runtime"
GOLDEN = Path(__file__).resolve().parent / "golden"
SHELL = RT / "ui/shell"
PAGES = RT / "ui/pages"
OVERLAY = RT / "ui/overlay"
SOURCES = [
    src(OVERLAY, "overlay_view.cpp"),
    src(OVERLAY, "overlay_entry.cpp"),
    src(SHELL, "shell_modpage.cpp"),
    src(SHELL, "shell_stack.cpp"),
    src(PAGES / "settings", "settings_rows.cpp"),
    src(PAGES / "hdrumble", "hdrumble_view.cpp"),
]
INCLUDES = [*uibuild.kit_includes(), *tree(SHELL), *tree(PAGES), OVERLAY, RT, RT / "plugin", RT / "gfx/nvn/host",
            RT / "core/base", RT / "core/boot", RT / "cpu"]  # fmt: skip


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cxx, cc = uibuild.find_cxx(), uibuild.find_cc()
    if not cxx or not cc:
        pytest.skip("no C and C++ compiler (set CC and CXX, or install clang or zig)")
    work = tmp_path_factory.mktemp("ui_overlay")
    base, log = uibuild.base(cxx)
    # the registry is C (compound literals, designated initialisers), with whose each mod's texture is
    c_objs, log2 = uibuild.compile_all(cc, uibuild.CFLAGS, [src(SHELL, "registry.c"), src(SHELL, "registry_tex.c")],
                                       INCLUDES)  # fmt: skip
    srcs = [*SOURCES, Path(__file__).with_name("test_overlay_view.cpp")]
    mine, log3 = uibuild.compile_all(cxx, [*uibuild.CXXFLAGS, "-D_GNU_SOURCE"], srcs, INCLUDES)
    # Our own files build warning-free (ImGui's and the kit's own warnings are not the overlay's to chase).
    ours = uibuild.our_warnings(log + log2 + log3, (str(OVERLAY), "test_overlay_view.cpp"))
    assert not ours, "\n".join(ours)
    return uibuild.link(cxx, base + c_objs + mine, work / "test_overlay_view")


def test_ui_overlay(exe: Path) -> None:
    uibuild.run_golden(exe, GOLDEN, ("overlay_*.png",))
