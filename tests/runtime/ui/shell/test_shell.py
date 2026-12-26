"""The native start screen's shell (runtime/ui/shell) and its home (runtime/ui/pages/home/home.cpp) without a window, GPU,
SDL or runtime: test_shell.cpp is built with the shell's stack, view and mod-page renderer, the home, the real UI
registry (registry.c, compiled as C), the page titles, the UI kit, ImGui's four .cpp files and the rasteriser of
tests/_lib/ui; the other core pages and the runtime's state are stubs inside the test. It checks the routing of
page ids, the page stack and its transition, the view (pages opened and left, the focus given back, Back, Play, Quit)
and a fake mod in the registry (home items, its [sidebar | content] page, events answered by the next build, its
toast, its pages closed under the player; a mod whose texts are catalogs, plugin/mod_text.c reading i18n/<lang>.json
from the test's folder: its page's title by key in English and in Brazilian Portuguese), then compares the home, the
mod's page (also the one from catalogs, in pt-BR) and a core page's frame with golden
PNGs in golden/ beside it (shell_*.png). A failed comparison leaves <name>.actual.png and <name>.diff.png in the test's
temporary folder (printed on failure).

menu_text is the English of i18n/ui/mkw.pot, written into stub_text.cpp: a changed English text is a changed golden.
Regenerate the goldens with UPDATE_GOLDEN=1 (rewritten in place, then compressed) and look at the PNGs before
committing them.

Compilers: $CXX, else clang++, g++, `zig c++` (MKW_ZIG or zig on PATH); for registry.c $CC, else the C compiler
beside it (clang, gcc, `zig cc`). The shell's files must build without a warning under -Wall -Wextra.

Usage: uv run pytest tests/runtime/ui/shell/test_shell.py
"""

from pathlib import Path

import pytest

import uibuild
from ui_sources import src, tree

RT = uibuild.ROOT / "runtime"
GOLDEN = Path(__file__).resolve().parent / "golden"
SHELL = RT / "ui/shell"
PAGES = RT / "ui/pages"
SOURCES = [src(SHELL, "shell_stack.cpp"), src(SHELL, "shell_view.cpp"), src(SHELL, "shell_modpage.cpp"), src(SHELL, "shell_feed.cpp"),
           src(PAGES, "home.cpp"), src(PAGES, "pages_titles.cpp")]  # fmt: skip
INCLUDES = [*uibuild.kit_includes(), *tree(SHELL), *tree(PAGES), RT, RT / "plugin", RT / "gfx/nvn/host", RT / "core/base",
            RT / "core/boot", RT / "core/diag", RT / "cpu"]  # fmt: skip


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cxx, cc = uibuild.find_cxx(), uibuild.find_cc()
    if not cxx or not cc:
        pytest.skip("no C and C++ compiler (set CC and CXX, or install clang or zig)")
    work = tmp_path_factory.mktemp("ui_shell")
    base, log = uibuild.base(cxx)
    # the registry is C (compound literals, designated initialisers), with whose each mod's texture is, and a mod's
    # catalogs (plugin/mod_text.c): the fake mod's page in another language reads real files
    c_srcs = [src(SHELL, "registry.c"), src(SHELL, "registry_tex.c"), RT / "plugin/mod_text.c"]
    c_objs, log2 = uibuild.compile_all(cc, uibuild.CFLAGS, c_srcs, INCLUDES)
    srcs = [*SOURCES, uibuild.menu_text_stub(), Path(__file__).with_name("test_shell.cpp")]
    mine, log3 = uibuild.compile_all(cxx, [*uibuild.CXXFLAGS, "-D_GNU_SOURCE"], srcs, INCLUDES)
    # Our own files build warning-free (ImGui's and the kit's own warnings are not the shell's to chase).
    ours = uibuild.our_warnings(log + log2 + log3, (str(SHELL), "home.cpp", "test_shell.cpp", "mod_text.c"))
    assert not ours, "\n".join(ours)
    return uibuild.link(cxx, base + c_objs + mine, work / "test_shell")


def test_ui_shell(exe: Path) -> None:
    uibuild.run_golden(exe, GOLDEN, ("shell_*.png",))
