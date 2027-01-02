"""The settings recorder and the slider rows of runtime/ui/menu/option_rows.cpp, cut from the real source and built as
C++ without ImGui: between opt_sink_begin and opt_sink_end a row reports itself as a plugin's MkwSettingRow and takes
an injected value as the player's change would.

- the stick dead zone row, unset, shows the open gamepad's own default and marks it the default (#523: an Xbox pad's
  is not the table's 8 %); set, the set value; without a gamepad, the table's default.
- an injected slider value is rounded to the row's step and kept in its range; one equal to the current value
  changes nothing, text that is no number is refused, and a row an environment variable sets refuses any.

Usage: uv run pytest tests/runtime/ui/menu/test_option_rows.py
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/menu/option_rows.cpp"
PLUGIN = ROOT / "runtime/plugin"

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mkw_plugin.h"

enum UiTextId { UI_DEADZONE, UI_DEADZONE_DESC, UI_MENU_SET_BY_ENV };
static const char *menu_text(UiTextId id) {
    return id == UI_DEADZONE ? "Stick dead zone" : id == UI_MENU_SET_BY_ENV ? "Set by" : "How far the stick moves";
}

// mkw.ini: one setting, MKW_STICK_DEADZONE, default 0.08; "from env" when TEST_ENV is set
typedef struct { const char *key, *def, *values; int live; } CfgMeta;
static const CfgMeta meta = {"MKW_STICK_DEADZONE", "0.08", NULL, 1};
static char value[32];
static const CfgMeta *cfg_meta(const char *k) { (void)k; return &meta; }
static const char *cfg_get(const char *k) { (void)k; return value; }
static const char *cfg_value(const char *k) { (void)k; return *value ? value : meta.def; }
static double cfg_double(const char *k) { return atof(cfg_value(k)); }
static int cfg_from_env(const char *k) { (void)k; return getenv("TEST_ENV") != NULL; }
static double pad_default = -1;
static double input_stick_deadzone_default(void) { return pad_default; }
static void apply(const char *k, const char *v) { (void)k; printf("apply %s\n", v); snprintf(value, sizeof value, "%s", v); }

struct OptSink {
    MkwSettingFn cb;
    void *user;
    uint32_t flags;
    const char *inject_id, *inject_value;
    int result;
};
static OptSink *g_sink;
static bool g_disable_next, g_indent, g_held;
static UiTextId g_disable_note;
static const char *g_disable_text;
static void (*g_side_draw)(float width, float max_h);
static int row(const char *key, UiTextId label, UiTextId desc, const struct RowView &v);
static int row_text_str(const char *key, const char *label, const char *desc, const struct RowView &v,
                        const struct OptRowLook *look);

// Minimal ImGui stubs for compiling opt_page_header without Dear ImGui; calling any of them under opt_sink aborts.
struct ImVec2 { float x, y; ImVec2(float a = 0, float b = 0) : x(a), y(b) {} };
struct ImVec4 { float x, y, z, w; ImVec4(float a = 0, float b = 0, float c = 0, float d = 0) : x(a), y(b), z(c), w(d) {} };
typedef uint32_t ImU32;
#define IM_COL32(R, G, B, A) (((uint32_t)(A) << 24) | ((uint32_t)(B) << 16) | ((uint32_t)(G) << 8) | (uint32_t)(R))
struct ImFont {
    ImVec2 CalcTextSizeA(float, float, float, const char *) { abort(); }
};
struct ImDrawList {
    void AddRectFilled(ImVec2, ImVec2, ImU32, float = 0) { abort(); }
    void AddRect(ImVec2, ImVec2, ImU32, float = 0, int = 0, float = 1) { abort(); }
    void AddText(ImFont *, float, ImVec2, ImU32, const char *) { abort(); }
    void AddCircleFilled(ImVec2, float, ImU32) { abort(); }
    void AddLine(ImVec2, ImVec2, ImU32, float = 1) { abort(); }
};
enum { ImGuiCol_NavCursor = 0, ImGuiButtonFlags_EnableNav = 0, ImGuiScrollFlags_KeepVisibleEdgeY = 0 };
struct ImGuiCtx { bool NavCursorVisible = false; };
namespace ImGui {
static ImVec2 GetCursorScreenPos() { abort(); }
static ImFont *GetFont() { abort(); }
static float GetFontSize() { abort(); }
static ImVec2 GetContentRegionAvail() { abort(); }
static void PushID(const char *) { abort(); }
static void PopID() { abort(); }
static void PushStyleColor(int, ImVec4) { abort(); }
static void PopStyleColor() { abort(); }
static bool InvisibleButton(const char *, ImVec2, int) { abort(); }
static void SetFocusID(int, void *) { abort(); }
static int GetItemID() { abort(); }
static void *GetCurrentWindow() { abort(); }
static void SetNavCursorVisible(bool) { abort(); }
static void ScrollToItem(int) { abort(); }
static bool IsItemFocused() { abort(); }
static bool IsItemHovered() { abort(); }
static ImGuiCtx *GetCurrentContext() { abort(); }
static ImDrawList *GetWindowDrawList() { abort(); }
static void SetCursorScreenPos(ImVec2) { abort(); }
static void Dummy(ImVec2) { abort(); }
}
struct Desc { char text[8]; };
static Desc g_focus, g_hover;
static bool g_mouse;
static float g_scale = 1;
static char g_focus_key[64];
struct OptLook { ImU32 fill_hot, select, border, label, dim; };
static const OptLook kStubLook = {};
static const OptLook *g_look = &kStubLook;
static void desc_set_str(Desc &, const char *, const char *, const CfgMeta *, const char *, const char * = nullptr) { abort(); }
static void draw_chevron_left(ImDrawList *, float, float, float, ImU32, float) { abort(); }
static void truncate_ellipsis(ImFont *, float, const char *, float, char *, size_t) { abort(); }

#include "rows.inc"

static int row(const char *key, UiTextId label, UiTextId desc, const RowView &v) { (void)key, (void)label, (void)desc, (void)v; return 0; }
static int row_text_str(const char *key, const char *label, const char *desc, const RowView &v,
                        const OptRowLook *look) {
    (void)key, (void)label, (void)desc, (void)v, (void)look;
    return 99;
}

static void sentinel_side(float, float) {}

static void show(const MkwSettingRow *r, void *user) {
    (void)user;
    printf("row %s value '%s' shown '%s' num %.2f default %d disabled %d note %s\n", r->id, r->value, r->value_text, r->num,
           !!(r->flags & MKW_SETF_DEFAULT), !!(r->flags & MKW_SETF_DISABLED), r->note ? r->note : "-");
}

int main(int argc, char **argv) {
    if (argc > 1 && !strcmp(argv[1], "--sink-custom")) {
        // Emit, inject, refuse and disable via opt_sink_blank/opt_sink_row/opt_sink_changed without ImGui.
        OptSink s = {show, NULL, 0, NULL, NULL, 0};
        opt_sink_begin(&s);
        MkwSettingRow r;
        opt_sink_blank(r, MKW_SET_BUTTON);
        r.id = "##custom";
        r.label = "Custom";
        r.value = "v";
        r.value_text = "Run";
        const char *in = opt_sink_row(r);
        opt_sink_end();
        printf("emit in_null %d rc %d\n", in == nullptr, s.result);

        s = {NULL, NULL, 0, "##custom", "press", 0};
        opt_sink_begin(&s);
        opt_sink_blank(r, MKW_SET_BUTTON);
        r.id = "##custom";
        r.value_text = "Run";
        in = opt_sink_row(r);
        if (in && !strcmp(in, "press")) opt_sink_changed();
        opt_sink_end();
        printf("inject '%s' rc %d\n", in ? in : "-", s.result);

        s = {NULL, NULL, 0, "##custom", "bad", 0};
        opt_sink_begin(&s);
        opt_sink_blank(r, MKW_SET_BUTTON);
        r.id = "##custom";
        in = opt_sink_row(r);
        if (in && strcmp(in, "press")) opt_sink_refuse();
        opt_sink_end();
        printf("refuse rc %d\n", s.result);

        s = {show, NULL, 0, "##custom", "press", 0};
        opt_sink_begin(&s);
        g_disable_next = true;
        g_disable_text = "locked";
        opt_sink_blank(r, MKW_SET_BUTTON);
        r.id = "##custom";
        r.value_text = "Run";
        in = opt_sink_row(r);
        opt_sink_end();
        printf("disabled in_null %d rc %d\n", in == nullptr, s.result);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "--sink-look")) {
        OptSink s = {show, NULL, 0, NULL, NULL, 0};
        g_side_draw = sentinel_side;
        g_disable_next = true;
        g_disable_text = "locked";
        opt_sink_begin(&s);
        opt_side(NULL);
        OptRowLook look;
        look.button = "Open";
        look.chevron = true;
        int rc = opt_look_row("##hdr", "HDrumble", "On", "desc", look, nullptr);
        bool hdr = opt_page_header("##back", "Controls", "HDrumble", "DualSense", true, "back");
        bool side_kept = (g_side_draw == sentinel_side);
        bool dis_after = g_disable_next;
        const char *dt_after = g_disable_text;
        opt_sink_end();
        printf("look %d hdr %d side_kept %d dis_after %d dt_null %d\n", rc, hdr, side_kept, dis_after, dt_after == nullptr);
        return 0;
    }
    // argv[1]: the set value ("" unset), argv[2]: the gamepad's default (-1 none), argv[3]: a value injected
    snprintf(value, sizeof value, "%s", argv[1]);
    pad_default = atof(argv[2]);
    OptSink s = {show, NULL, 0, argc > 3 ? "MKW_STICK_DEADZONE" : NULL, argc > 3 ? argv[3] : NULL, 0};
    opt_sink_begin(&s);
    bool changed = opt_slider("MKW_STICK_DEADZONE", UI_DEADZONE, 0, 0.5f, UI_DEADZONE_DESC, 0.01f, "%.2f");
    opt_sink_end();
    printf("changed %d result %d\n", changed, s.result);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "rows.inc": srccut.function(ROOT / "runtime/ui/menu/option_rows.h", "struct OptRowLook {")
        + ";\n"
        + srccut.function(SOURCE, "struct RowView {")
        + ";\n"
        + srccut.between(SOURCE, "// ---- the recorder", "void opt_sink_end(void)")
        + srccut.function(SOURCE, "void opt_sink_end(")
        + srccut.function(SOURCE, "void opt_sink_refuse(")
        + srccut.function(SOURCE, "bool opt_slider(")
        + srccut.function(SOURCE, "void opt_side(")
        + srccut.function(SOURCE, "int opt_look_row(")
        + srccut.function(SOURCE, "bool opt_page_header(")
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function", "-I", str(PLUGIN))
    return srccut.build(tmp_path_factory.mktemp("option_rows"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str, env: bool = False) -> list[str]:
    old = os.environ.pop("TEST_ENV", None)
    if env:
        os.environ["TEST_ENV"] = "1"
    try:
        r = srccut.run(exe, *args)
    finally:
        os.environ.pop("TEST_ENV", None)
        if old is not None:
            os.environ["TEST_ENV"] = old
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


@pytest.mark.parametrize(
    ("set_value", "pad", "shown", "default"),
    [
        ("", "0.15", "0.15", 1),  # #523: unset, the open gamepad's own default, marked as the default
        ("", "-1", "0.08", 1),  # no gamepad: the table's default
        ("0.20", "0.15", "0.20", 0),  # set: the set value
        ("0.15", "0.15", "0.15", 0),  # set to what the pad would use: still the table's default that counts
    ],
)
def test_dead_zone_row_shows_the_gamepad_default_while_unset(
    exe: Path, set_value: str, pad: str, shown: str, default: int
) -> None:
    lines = out(exe, set_value, pad)
    assert lines[0].startswith(f"row MKW_STICK_DEADZONE value '{set_value or '0.08'}' shown '{shown}' num {shown} ")
    assert f" default {default} " in lines[0]


@pytest.mark.parametrize(
    ("inject", "lines"),
    [
        ("0.123", ["apply 0.12", "changed 1 result 1"]),  # on a step
        ("9", ["apply 0.5", "changed 1 result 1"]),  # kept in range
        ("-1", ["apply 0", "changed 1 result 1"]),
        ("0.08", ["changed 0 result 2"]),  # the value it has: found, nothing to change
        ("abc", ["changed 0 result -1"]),
        ("", ["changed 0 result -1"]),
    ],
)
def test_injected_values_round_clamp_or_are_refused(exe: Path, inject: str, lines: list[str]) -> None:
    # (the row itself is reported when the pass ends, after the change)
    assert [ln for ln in out(exe, "", "-1", inject) if not ln.startswith("row ")] == lines


def test_a_row_set_by_the_environment_refuses_a_change(exe: Path) -> None:
    assert out(exe, "0.30", "-1", "0.1", env=True) == [
        "row MKW_STICK_DEADZONE value '0.30' shown '0.30' num 0.30 default 0 disabled 1 note Set by MKW_STICK_DEADZONE",
        "changed 0 result -1",
    ]


def test_new_look_rows_do_not_call_imgui_under_sink(exe: Path) -> None:
    assert out(exe, "--sink-look") == ["look 0 hdr 0 side_kept 1 dis_after 0 dt_null 1"]


def test_custom_sink_row_emits_injects_refuses_and_disables(exe: Path) -> None:
    assert out(exe, "--sink-custom") == [
        "row ##custom value 'v' shown 'Run' num 0.00 default 0 disabled 0 note -",
        "emit in_null 1 rc 0",
        "inject 'press' rc 1",
        "refuse rc -1",
        "row ##custom value '' shown 'Run' num 0.00 default 0 disabled 1 note locked",
        "disabled in_null 1 rc -1",
    ]
