"""Which fonts the in-game overlay ends up with (runtime/ui/overlay/overlay_host.cpp overlay_fonts), cut from the source
with a model of ImGui's atlas: Build picks a width from the glyphs' surface unless TexDesiredWidth asks for one, and the
height is the power of two that holds the rest.

- the system's font stays when its glyphs fit the largest atlas: Korean's came out 2048 x 8192 in a 1800-line window,
  and the menu showed "?" for every syllable (#1470).

The surfaces below give the atlas sizes measured with Windows 11's fonts (malgun.ttf, YuGothM.ttc), 31/12/2026.

Usage: uv run pytest tests/runtime/ui/overlay/test_overlay_fonts.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/overlay/overlay_host.cpp"

HARNESS = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>

static double full, compact, bare;   // the glyphs' surface, in M texels: whole bakes, smaller ones, no system font
struct ImFontAtlas {
    int TexWidth = 0, TexHeight = 0, TexDesiredWidth = 0;
    double surface = 0;
    bool Build() {   // ImFontAtlasBuildWithStbTruetype's choice of a width, and rows a tenth empty
        double side = sqrt(surface * 1e6);
        TexWidth = TexDesiredWidth > 0 ? TexDesiredWidth : side >= 4096 * 0.7 ? 4096 : side >= 2048 * 0.7 ? 2048 : 1024;
        for (TexHeight = 1; TexHeight < surface / 0.9 * 1e6 / TexWidth;) TexHeight *= 2;
        return true;
    }
};
static ImFontAtlas the_atlas;
struct IO { ImFontAtlas *Fonts = &the_atlas; };
namespace ImGui { static IO io; static IO &GetIO() { return io; } }
namespace kit { struct FontSet { float bake_scale; bool cjk; }; static void FreeFonts(FontSet *) {} }
namespace shell {
struct MenuFonts { const char *lang = "xx"; bool merged = false; };
constexpr float kCompactBakeScale = 0.5f;
static kit::FontSet *AddMenuFonts(ImFontAtlas *a, float, bool cjk, MenuFonts *keep, float bake) {
    static kit::FontSet set;
    set = {bake, cjk}, keep->merged = cjk;
    a->surface = !cjk ? bare : bake < 1 ? compact : full;
    return &set;
}
}
struct Ui { void SetFonts(kit::FontSet *) {} };
static struct { kit::FontSet *fonts = nullptr; shell::MenuFonts keep; Ui *ui = nullptr, *toasts = nullptr, *entry_ui = nullptr; } H;
static bool Native() { return true; }
static void menu_look_fonts(float) {}
static void text_entry_native(int) {}
static void rt_log(const char *, ...) {}
constexpr float kMaxBake = 1.0f;
constexpr int kMaxAtlas = 4096;
#include "fonts.inc"

int main(int, char **argv) {
    full = atof(argv[1]), compact = atof(argv[2]), bare = atof(argv[3]);
    overlay_fonts(1);
    printf("%g %d %dx%d %d\n", H.fonts->bake_scale, H.fonts->cjk, the_atlas.TexWidth, the_atlas.TexHeight, the_atlas.TexDesiredWidth);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.function(SOURCE, "void overlay_fonts(float scale) {")
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("fonts"), HARNESS, {"fonts.inc": cut}, flags=flags)


@pytest.mark.parametrize(
    ("surfaces", "says"),
    [
        (("9", "2", "9"), "1 1 4096x4096 0"),  # English: the first bakes fit
        (("20", "8", "10"), "0.5 1 4096x4096 0"),  # Korean at 1800 lines, #1470: 2048 wide it is just over 4096 high
        (("20", "6", "10"), "0.5 1 4096x2048 0"),  # Korean at 1080: no more memory than 2048 x 4096
        (("50", "14", "9"), "0.5 1 4096x4096 0"),  # Japanese
        (("50", "20", "9"), "1 0 4096x4096 0"),  # what no atlas of that size holds goes without the font, as before
    ],
)
def test_the_systems_font_stays_when_it_fits_the_largest_atlas(exe: Path, surfaces: tuple[str, ...], says: str) -> None:
    r = srccut.run(exe, *surfaces)
    assert r.returncode == 0 and r.stdout.strip() == says, r.stdout + r.stderr
