"""The HDrumble page of the classic menu (runtime/ui/menu/hdrumble_page.cpp, with settings_tabs_done of settings_tabs.cpp),
cut from the real source and built as C++ without ImGui or RenHDrum:

- B or Esc on "reset?" closes that question only: the page's own Back, later in the same frame, leaves Advanced alone; the
  next press leaves it.
- a slider's steps reach RenHDrum (which writes renhdrum.ini on each change) once, with the menu's delayed save, and the row
  shows the waiting value meanwhile; moving another slider sends the first one's.
- an option whose parent is 0 is not shown: Xbox's Direct mode sliders in the other mode.
- the recorder gives a mod's page MKW_RENHDRUM as the switch it can change, and the native settings the row that opens the page.

Usage: uv run pytest tests/runtime/ui/menu/test_hdrumble_page.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/menu/hdrumble_page.cpp"
TABS = ROOT / "runtime/ui/menu/settings_tabs.cpp"

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mkw_plugin.h"

// ---- ImGui: one key, pressed in the current frame, and a popup that stays open until it is closed
enum ImGuiKey { ImGuiKey_None, ImGuiKey_Escape, ImGuiKey_GamepadFaceRight };
enum { ImGuiCond_Always, ImGuiWindowFlags_NoDecoration, ImGuiWindowFlags_AlwaysAutoResize };
struct ImVec2 { float x, y; ImVec2(float a = 0, float b = 0) : x(a), y(b) {} };
struct ImGuiStyle { ImVec2 FramePadding; };
static ImGuiKey pressed;
static int frame;
static bool popup;
namespace ImGui {
struct Viewport { ImVec2 GetCenter() { return ImVec2(); } };
static Viewport viewport;
static Viewport *GetMainViewport() { return &viewport; }
static void SetNextWindowPos(ImVec2, int, ImVec2) {}
static bool BeginPopupModal(const char *, bool *, int) { return popup; }
static void EndPopup() {}
static void CloseCurrentPopup() { popup = false; }
static void TextUnformatted(const char *) {}
static void Spacing() {}
static void SameLine() {}
static ImGuiStyle style;
static const ImGuiStyle &GetStyle() { return style; }
static ImVec2 CalcTextSize(const char *) { return ImVec2(); }
static bool Button(const char *, ImVec2) { return false; }
static bool IsWindowAppearing() { return false; }
static void SetItemDefaultFocus() {}
static bool IsKeyPressed(ImGuiKey k, bool) { return k == pressed; }
static int GetFrameCount() { return frame; }
}

// ---- the menu around the page
enum UiTextId { UI_MENU_HD_RESET_CONFIRM, UI_MENU_HD_RESET_YES, UI_MENU_HD_RESET_NO, UI_MENU_RENHDRUM, UI_MENU_RENHDRUM_DESC,
                UI_MENU_HD_RUMBLE, UI_MENU_HD_RUMBLE_DESC, UI_MENU_HD_OPEN, UI_MENU_ON, UI_MENU_OFF };
static const char *menu_text(UiTextId) { return "text"; }
enum { TAB_CONTROLS = 3, TAB_ADVANCED = 6, HL_NONE = 0, HD_LINK_USB = 1, HD_LINK_BT = 2 };
static int g_tab = TAB_CONTROLS, g_hd_view, g_hl_part;
static bool g_modal;
static struct { bool active; int pad; } g_test_hd;
static void opt_focus_key(const char *) {}
static void opt_focus_first(void) {}
static bool sinking, sink_pages;
static bool opt_sinking(void) { return sinking; }
static bool opt_sink_pages(void) { return sink_pages; }
static bool opt_start_screen(void) { return false; }
static bool hdrumble_subpage_open(void) { return g_hd_view != 0; }
static void hdrumble_subpage_close(void) { g_hd_view = 0; }
static void hdrumble_reset_all(void) {}

// ---- the recorder and the drawn rows: which one the entry is
struct OptRowLook { const char *icon, *sub, *button; bool chevron; };
static bool opt_toggle(const char *key, UiTextId, UiTextId, bool = false) { printf("toggle %s\n", key); return true; }
static void opt_sink_blank(MkwSettingRow &r, uint32_t kind) { memset(&r, 0, sizeof r); r.kind = kind; }
static const char *opt_sink_row(MkwSettingRow &r) { printf("%s %s\n", r.kind == MKW_SET_BUTTON ? "button" : "?", r.id); return nullptr; }
static void opt_sink_refuse(void) {}
static int opt_look_row(const char *id, const char *, const char *, const char *, const OptRowLook &, bool * = nullptr) {
    printf("drawn %s\n", id);
    return 0;
}
static int input_hd_pad_info(int *kind, int *bt, char *, size_t) { *kind = 0, *bt = 0; return 1; }
static int cfg_bool(const char *) { return 1; }
static const char *hd_art_family(int) { return "ds"; }
static void hd_format_status(int, int, const char *, char *, size_t, bool *) {}

// ---- RenHDrum
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *) {}
static void plat_mutex_unlock(PlatMutex *) {}
static int saves;
static void opt_save_soon(void) { saves++; }
static int renhdrum_loaded(void) { return 1; }
static void renhdrum_set_enabled(int on) { printf("enabled %d\n", on); }
struct RenHdcOption { const char *key; int def, requires_row; };
static int xbox_mode;
static const RenHdcOption *renhdrum_option_at(int i) {
    static const RenHdcOption table[] = {{"xbox_mode", 0, -1}, {"xbox_trigger_mix", 20, 0}};
    return &table[i];
}
static int renhdrum_option_get(const char *key, int *out) { *out = strcmp(key, "xbox_mode") ? 100 : xbox_mode; return 0; }
static int renhdrum_option_set(const char *key, int value) { printf("write %s %d\n", key, value); return 0; }

#include "page.inc"

static void step(ImGuiKey key) {   // a frame: the page with its question, then the window's B / Esc
    frame++;
    pressed = key;
    hd_draw_reset_popup();
    settings_tabs_done();
    printf("popup %d view %d\n", popup, g_hd_view);
}

int main(int, char **argv) {
    if (!strcmp(argv[1], "reset")) {
        ImGuiKey key = argv[2][0] == 'b' ? ImGuiKey_GamepadFaceRight : ImGuiKey_Escape;
        g_hd_view = 2, popup = true;
        step(ImGuiKey_None), step(key), step(ImGuiKey_None), step(key);
    } else if (!strcmp(argv[1], "slide")) {
        int v = 0;
        for (int i = 95; i >= 80; i -= 5) hd_option_slide("gain", i);
        hd_option_get("gain", &v);
        printf("shown %d\n", v);
        hd_option_slide("low_boost", 5);
        hdrumble_save(), hdrumble_save();
        hd_option_get("gain", &v);
        printf("shown %d saves %d\n", v, saves);
    } else if (!strcmp(argv[1], "applies")) {
        xbox_mode = atoi(argv[2]);
        printf("mode %d slider %d\n", hd_option_applies(renhdrum_option_at(0)), hd_option_applies(renhdrum_option_at(1)));
    } else {
        sinking = argv[2][0] != 'd', sink_pages = argv[2][0] == 'n';
        hdrumble_entry_row();
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    page = "\n".join(
        [
            srccut.between(SOURCE, "static bool g_reset_popup;", "static struct {"),
            srccut.between(SOURCE, "struct PendOpt {", "// MKW_RENHDRUM was changed"),
            srccut.function(SOURCE, "bool hdrumble_subpage_back(void)"),
            srccut.function(SOURCE, "static void hd_draw_reset_popup(void)"),
            srccut.function(SOURCE, "static bool hd_option_applies(const RenHdcOption *o)"),
            srccut.function(SOURCE, "void hdrumble_entry_row(void)"),
            srccut.function(TABS, "void settings_tabs_done(void)"),
        ]
    )
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Wno-format-security", "-Wno-unused-function", "-fno-exceptions", f"-I{ROOT / 'runtime/plugin'}")
    return srccut.build(tmp_path_factory.mktemp("hdrumble_page"), HARNESS, {"page.inc": page}, flags=flags)


def lines(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize("key", ["b", "esc"])
def test_back_on_the_reset_question_closes_only_it(exe: Path, key: str) -> None:
    assert lines(exe, "reset", key) == ["popup 1 view 2", "popup 0 view 2", "popup 0 view 2", "popup 0 view 1"]


def test_a_slider_is_written_once(exe: Path) -> None:
    assert lines(exe, "slide", "") == ["shown 80", "write gain 80", "write low_boost 5", "shown 100 saves 5"]


def test_a_slider_of_the_other_mode_is_not_shown(exe: Path) -> None:
    assert lines(exe, "applies", "0") == ["mode 1 slider 0"]
    assert lines(exe, "applies", "1") == ["mode 1 slider 1"]


def test_a_mod_gets_the_switch_and_the_native_page_the_button(exe: Path) -> None:
    assert lines(exe, "entry", "mod") == ["toggle MKW_RENHDRUM", "enabled 1"]
    assert lines(exe, "entry", "native") == ["button ##open_hdrumble"]
    assert lines(exe, "entry", "drawn") == ["drawn ##open_hdrumble"]
