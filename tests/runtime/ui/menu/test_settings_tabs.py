"""The game language row, the presentation note and the upscaler row of the settings menu
(runtime/ui/menu/settings_tabs.cpp), cut from the real source (the language row with ui_text_lang,
runtime/gfx/nvn/host/ui_text.c) and built as C++ without ImGui: the rows' values are what reaches MKW_LANG,
MKW_TEMPORAL and the game.

- row_game_lang: Chinese is offered as zh-Hans and zh-Hant, the codes the game reads (#1012: zh-CN reached it), and
  Brazilian Portuguese as pt-BR (d655a8e7), and the other regional variants the game ships as their own rows (es-419,
  en-GB, fr-CA: discussion #1291); Polish and Thai only when this copy of the game ships them; a value set by an alias
  (zh-CN) selects its language's row.
- present_note: "in use" under Presentation only when the swapchain got another mode than the setting.
- the upscaler row (row_temporal): its four engines, AMD FSR 4 the fourth; the libraries the picks ask for
  (libs_wanted): fsr4 asks for FSR 3.1's files on Windows (AMD's SDK 2.4.0 holds both) and for nothing on Linux, where
  the library is the player's own; the note under the row (temporal_note): a download names the engine picked,
  "after restart" and "not available" as vk_tmp_menu_state says, and Linux's fsr4 without its library says where one
  goes instead.
- settings_tab_at: the VR page stands before General while it is shown, a release's menu has the other seven in their order,
  and a tab keeps the number plugins know it by either way.
- tab_hacks: every setting of mkw.ini's [hacks] (cfg.c) has its row, so none can be found only by reading the file, as
  keep_players was (#1075).

Usage: uv run pytest tests/runtime/ui/menu/test_settings_tabs.py
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/ui/menu/settings_tabs.cpp"
UI_TEXT = ROOT / "runtime/gfx/nvn/host/ui_text.c"

HARNESS = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define IDS(X) X(UI_MENU_LANGNAME_EN) X(UI_MENU_LANGNAME_JA) X(UI_MENU_LANGNAME_FR) X(UI_MENU_LANGNAME_DE) \
    X(UI_MENU_LANGNAME_IT) X(UI_MENU_LANGNAME_ES) X(UI_MENU_LANGNAME_NL) X(UI_MENU_LANGNAME_PT) \
    X(UI_MENU_LANGNAME_PT_BR) X(UI_MENU_LANGNAME_RU) X(UI_MENU_LANGNAME_ZH_HANS) X(UI_MENU_LANGNAME_ZH_HANT) \
    X(UI_MENU_LANGNAME_KO) X(UI_MENU_LANGNAME_CA) X(UI_MENU_LANGNAME_GL) X(UI_MENU_LANGNAME_EU) X(UI_MENU_LANGNAME_TR) \
    X(UI_MENU_LANGNAME_VI) X(UI_MENU_LANGNAME_UK) X(UI_MENU_LANGNAME_ID) X(UI_MENU_LANGNAME_AR) X(UI_MENU_LANGNAME_HI) \
    X(UI_MENU_LANGNAME_PL) X(UI_MENU_LANGNAME_TH) X(UI_MENU_LANGNAME_ES_419) X(UI_MENU_LANGNAME_EN_GB) \
    X(UI_MENU_LANGNAME_FR_CA) X(UI_MENU_GAME_LANG_AUTO) X(UI_MENU_GAME_LANG) \
    X(UI_MENU_GAME_LANG_DESC) X(UI_MENU_PRESENT_MAILBOX) X(UI_MENU_PRESENT_VSYNC) X(UI_MENU_PRESENT_IMMEDIATE) \
    X(UI_MENU_PRESENT_IN_USE)
#define ENUM(x) x,
#define NAME(x) #x,
enum UiTextId { IDS(ENUM) };
static const char *const names[] = {IDS(NAME)};
static const char *menu_text(UiTextId id) { return id == UI_MENU_PRESENT_IN_USE ? "in use: %s" : names[id]; }

static const char *lang_set = "", *present_set = "mailbox", *present_got = "";
static bool polish;
static const char *cfg_value(const char *k) { return !strcmp(k, "MKW_LANG") ? lang_set : present_set; }
static int romfs_has_language(const char *code) { return polish && !strcmp(code, "pl"); }
static const char *gfx_window_present_mode(void) { return present_got; }
static const char *const *row_vals;
static int row_n, row_cur;
static void opt_choice_list(const char *key, UiTextId label, const char *const *vals, const char *const *nm, int n,
                            UiTextId desc, int cur) {
    (void)key, (void)label, (void)nm, (void)desc;
    static const char *keep[64];
    for (int i = 0; i < n; i++) keep[i] = vals[i];
    row_vals = keep, row_n = n, row_cur = cur;
}

#include "ui_text_lang.inc"
#include "pieces.inc"

static int has(const char *code) {
    for (int i = 0; i < row_n; i++)
        if (!strcmp(row_vals[i], code)) return 1;
    return 0;
}

static const char *selected(const char *set) {
    lang_set = set;
    row_game_lang();
    return row_cur < 0 ? "none" : row_vals[row_cur];
}

int main() {
    row_game_lang();
    assert(has("zh-Hans") && has("zh-Hant") && !has("zh-CN") && !has("zh-TW"));   // the game's codes (#1012)
    assert(has("pt-BR") && has("pt") && !has("pl") && !has("th") && row_cur == 0 && !*row_vals[0]);
    int n = row_n;
    polish = true;
    row_game_lang();
    assert(has("pl") && !has("th") && row_n == n + 1);
    assert(!strcmp(selected("pl"), "pl"));
    assert(has("es-419") && has("en-GB") && has("fr-CA"));                           // the game's variants (#1291)
    assert(!strcmp(selected("es-419"), "es-419") && !strcmp(selected("en-GB"), "en-GB"));
    assert(!strcmp(selected("fr-CA"), "fr-CA") && !strcmp(selected("es"), "es"));
    assert(!strcmp(selected("zh-CN"), "zh-Hans"));
    assert(!strcmp(selected("pt-BR"), "pt-BR") && !strcmp(selected(""), ""));
    assert(!strcmp(selected("xx"), "none"));

    assert(present_note() == nullptr);                                               // no swapchain yet
    present_got = "fifo";
    assert(!strcmp(present_note(), "in use: UI_MENU_PRESENT_VSYNC"));                // asked mailbox, got VSync
    present_set = "fifo";
    assert(present_note() == nullptr);
    present_got = "other";
    assert(present_note() == nullptr && settings_present_name("other") == nullptr);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    pieces = srccut.function(SOURCE, "static void row_game_lang(") + srccut.between(
        SOURCE, "const char *settings_present_name(", "static void hdr_rows(void);"
    )
    cuts = {"ui_text_lang.inc": srccut.function(UI_TEXT, "const char *ui_text_lang("), "pieces.inc": pieces}
    return srccut.build(tmp_path_factory.mktemp("settings_tabs"), HARNESS, cuts,
                        flags=("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-format-security"))  # fmt: skip


def test_language_row_and_present_note(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr


UPSCALER = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define IDS(X) X(UI_MENU_PERF_OFF) X(UI_MENU_TEMPORAL) X(UI_MENU_TEMPORAL_DESC) X(UI_MENU_AFTER_RESTART) \
    X(UI_MENU_NOT_AVAILABLE) X(UI_MENU_DOCKED_ONLY) X(UI_MENU_LIB_FETCHING) X(UI_MENU_LIB_FAILED) X(UI_MENU_LIB_READY) \
    X(UI_MENU_FSR4_LINUX_LIBRARY) X(UI_MENU_TQ_NATIVE) X(UI_MENU_TQ_NATIVE_AA)
#define ENUM(x) x,
#define NAME(x) #x,
enum UiTextId { IDS(ENUM) };
static const char *const ids[] = {IDS(NAME)};
static const char *menu_text(UiTextId id) {
    return id == UI_MENU_LIB_FETCHING ? "fetching %s %d" : id == UI_MENU_LIB_FAILED ? "failed %s: %s"
         : id == UI_MENU_LIB_READY    ? "ready %s"        : ids[id];
}
static void opt_text(UiTextId id, bool warn = false) { printf("note %s%s\n", ids[id], warn ? " warn" : ""); }
static void opt_text(const char *text, bool warn = false) { printf("note %s%s\n", text, warn ? " warn" : ""); }
static bool opt_choice_list(const char *key, UiTextId label, const char *const *vals, const char *const *names, int n,
                            UiTextId desc) {
    printf("%s %s %s:", key, ids[label], ids[desc]);
    for (int i = 0; i < n; i++) printf(" %s=%s", vals[i], names[i]);
    printf("\n");
    return false;
}
struct LibsState {
    int running;
    long long done, total;
    int fetched, finished;
    char features[64], error[256];
};
static LibsState libs = {};
static LibsState libs_state(void) { return libs; }
static const char *temporal = "fsr4";
static const char *cfg_value(const char *k) { return !strcmp(k, "MKW_TEMPORAL") ? temporal : ""; }
static int vk_tmp_menu_state(const char *k) { (void)k; return 0; }
static int lookups, library_there;
static unsigned version = 7;
static unsigned cfg_version(void) { return version; }
static int vk_tmp_fsr4_library_path(char *out, size_t cap) { (void)out, (void)cap; lookups++; return library_there; }
static void libs_sync(void) { printf("libs synced\n"); }

#include "pieces.inc"

int main(int argc, char **argv) {
    (void)argc;
    if (!strcmp(argv[1], "row")) row_temporal();
    if (!strcmp(argv[1], "frames")) {   // the open menu's frames, a setting changed, the library put in place
        for (int i = 0; i < 3; i++) row_temporal();
        printf("lookups %d\n", lookups);
        library_there = 1;   // not seen until a setting changes
        row_temporal();
        printf("lookups %d\n", lookups);
        version++;
        for (int i = 0; i < 3; i++) row_temporal();
        printf("lookups %d\n", lookups);
        temporal = "fsr3";   // another engine: its library is not looked for
        version++;
        row_temporal();
        printf("lookups %d\n", lookups);
    }
    if (!strcmp(argv[1], "want")) {   // want NV TEMPORAL FG ENGINE RENHDRUM WINDOWS
        char want[64] = "";
        libs_wanted(want, sizeof want, argv[2][0] == '1', argv[3], argv[4][0] == '1', argv[5], argv[6][0] == '1',
                    argv[7][0] == '1');
        printf("want '%s'\n", want);
    }
    if (!strcmp(argv[1], "native")) printf("%s\n", ids[native_quality_label(argv[2])]);
    if (!strcmp(argv[1], "note")) {   // note TEMPORAL STATE NO_LIBRARY [FETCHING_FEATURES]
        if (argc > 5) libs.running = 1, libs.done = 1, libs.total = 2, snprintf(libs.features, 64, "%s", argv[5]);
        const char *names[5] = {"off", "NVIDIA DLSS", "AMD FSR 3.1", "AMD FSR 4", "Intel XeSS"};
        temporal_note(argv[2], names, atoi(argv[3]), argv[4][0] == '1');
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def upscaler_exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    names = ("static void engine_note(", "static void libs_wanted(", "static void libs_note(")
    names += ("static void temporal_note(", "static bool fsr4_library_missing(", "static void row_temporal(")
    names += ("static UiTextId native_quality_label(",)
    cuts = {"pieces.inc": "".join(srccut.function(SOURCE, n) for n in names)}
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-format-security", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("settings_upscaler"), UPSCALER, cuts, flags=flags)


def lines(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def test_the_upscaler_row_has_every_engine(upscaler_exe: Path) -> None:
    # Intel's XeSS exists for Windows only
    assert lines(upscaler_exe, "row")[0] == (
        "MKW_TEMPORAL UI_MENU_TEMPORAL UI_MENU_TEMPORAL_DESC: off=UI_MENU_PERF_OFF dlss=NVIDIA DLSS "
        "fsr3=AMD FSR 3.1 fsr4=AMD FSR 4" + (" xess=Intel XeSS" if sys.platform == "win32" else "")
    )


@pytest.mark.parametrize(
    ("args", "want"),
    [
        (("1", "fsr4", "0", "flow", "0", "1"), "fsr3"),  # Windows: AMD's SDK 2.4.0, FSR 3.1's files
        (("1", "fsr4", "0", "flow", "0", "0"), ""),  # Linux: the player's own library, nothing fetched
        (("1", "fsr3", "0", "flow", "0", "1"), "fsr3"),
        (("1", "fsr3", "0", "flow", "0", "0"), ""),
        (("1", "fsr4", "1", "dlss", "1", "1"), "dlssg,fsr3,renhdrum"),
        (("1", "dlss", "1", "dlss", "0", "0"), "dlss,dlssg"),
        (("0", "dlss", "1", "dlss", "0", "1"), ""),  # DLSS's files for an NVIDIA card only
        (("1", "off", "1", "fsr3", "0", "1"), "fsr3,fsr3fg"),
        (("0", "xess", "0", "flow", "0", "1"), "xess"),  # any GPU
        (("0", "xess", "0", "flow", "0", "0"), ""),  # Intel publishes no Linux library
    ],
)
def test_the_libraries_the_picks_ask_for(upscaler_exe: Path, args: tuple[str, ...], want: str) -> None:
    assert lines(upscaler_exe, "want", *args) == [f"want '{want}'"]


@pytest.mark.parametrize(
    ("args", "said"),
    [
        (("fsr4", "2", "1"), ["note UI_MENU_FSR4_LINUX_LIBRARY warn"]),  # Linux, no library: where one goes
        (("fsr4", "1", "0"), ["note UI_MENU_AFTER_RESTART warn"]),  # found after the start: the next start
        (("fsr4", "2", "0"), ["note UI_MENU_NOT_AVAILABLE warn"]),
        (("fsr4", "0", "0"), []),
        (("fsr4", "2", "0", "fsr3"), ["note fetching AMD FSR 4 50"]),  # Windows: FSR 3.1's files, under FSR 4's name
        (("fsr4", "4", "0"), ["note UI_MENU_DOCKED_ONLY warn"]),  # handheld mode (#1319)
        (("fsr3", "2", "1"), ["note UI_MENU_NOT_AVAILABLE warn"]),  # the Linux text is FSR 4's only
        (("fsr3", "2", "0", "fsr3"), ["note fetching AMD FSR 3.1 50"]),
        (("dlss", "1", "0"), ["note UI_MENU_AFTER_RESTART warn"]),
        (("xess", "1", "0", "xess"), ["note fetching Intel XeSS 50"]),
        (("xess", "1", "0", "fsr3"), ["note UI_MENU_AFTER_RESTART warn"]),  # another engine's download is not its own
    ],
)
def test_the_note_under_the_upscaler_row(upscaler_exe: Path, args: tuple[str, ...], said: list[str]) -> None:
    assert lines(upscaler_exe, "note", *args) == said


# The row is laid out on every frame of the open menu: the library is looked for once per change of the settings, not
# per frame (one or two access() calls each, review of #1173), and the note follows what the last lookup found.
@pytest.mark.skipif(sys.platform == "win32", reason="Windows has FSR 4 in AMD's library: no file is looked for")
def test_the_library_is_looked_for_once_per_change_of_the_settings(upscaler_exe: Path) -> None:
    out = lines(upscaler_exe, "frames")
    assert [x for x in out if x.startswith("lookups")] == ["lookups 1", "lookups 1", "lookups 2", "lookups 2"]
    notes = [x for x in out if x.startswith("note")]
    assert notes[:4] == ["note UI_MENU_FSR4_LINUX_LIBRARY warn"] * 4  # still the missing library's note
    assert "note UI_MENU_FSR4_LINUX_LIBRARY warn" not in notes[4:]


# The quality row's 100 % entry carries the name its engine's maker gives the mode: NVIDIA's DLAA, AMD's Native AA.
@pytest.mark.parametrize(
    ("engine", "label"),
    [
        ("fsr4", "UI_MENU_TQ_NATIVE_AA"),
        ("xess", "UI_MENU_TQ_NATIVE_AA"),
        ("fsr3", "UI_MENU_TQ_NATIVE_AA"),
        ("dlss", "UI_MENU_TQ_NATIVE"),
        ("off", "UI_MENU_TQ_NATIVE"),  # no engine picked: the text the row had
    ],
)
def test_the_native_entry_is_named_for_the_engine(upscaler_exe: Path, engine: str, label: str) -> None:
    assert lines(upscaler_exe, "native", engine) == [label]


TABS = r"""
#include <stdio.h>
#include <stdlib.h>
#include "tabs.inc"
static int shown;
static int vr_page_shown(void) { return shown; }
int settings_tab_count(void);
int settings_tab_at(int place);
bool settings_tab_quiet(int tab);
#include "pieces.inc"
int main(int argc, char **argv) {
    shown = argc > 1 && atoi(argv[1]);
    for (int i = 0; i < settings_tab_count(); i++)
        printf("%d%s ", settings_tab_at(i), settings_tab_quiet(settings_tab_at(i)) ? "q" : "");
    return 0;
}
"""


@pytest.mark.parametrize(("shown", "want"), [("1", "0 1 2 3 7 4 5q 6q "), ("0", "0 1 2 3 4 5q 6q ")])
def test_the_vr_page_moves_no_other_tab(tmp_path: Path, shown: str, want: str) -> None:
    header = SOURCE.with_suffix(".h")
    cuts = {
        "tabs.inc": srccut.between(header, "enum { TAB_SCREEN", "int settings_tab_at("),
        "pieces.inc": srccut.between(SOURCE, "int settings_tab_count(void) {", "const char *settings_tab_name("),
    }
    exe = srccut.build(tmp_path, TABS, cuts, flags=("-x", "c++", "-std=c++17"))
    assert srccut.run(exe, shown).stdout == want


FPS = r"""
#include <stdio.h>
#include <stdlib.h>
#define IDS(X) X(UI_MENU_FPS_AUTO) X(UI_MENU_FPS_MONITOR) X(UI_MENU_FPS_UNLIMITED) X(UI_MENU_FPS_LOCKED) X(UI_MENU_FPS) \
    X(UI_MENU_FPS_DESC) X(UI_MENU_FPS_VERSION) X(UI_MENU_FPS_FREE) X(UI_MENU_FPS_LAN) X(UI_MENU_AFTER_RESTART) \
    X(UI_MENU_POWER_LOW)
#ifndef _WIN32
#define _WIN32   // after the headers: the row's Windows note, built on every system
#endif
#define ENUM(x) x,
#define NAME(x) #x,
enum UiTextId { IDS(ENUM) };
static const char *const ids[] = {IDS(NAME)};
static int here, chosen, lan, low;
static const char *menu_text(UiTextId id) { return ids[id]; }
static int power_mode_low() { return low; }
static int frame_fps_free_here() { return here; }
static int frame_fps_free_chosen() { return chosen; }
static int frame_fps_after_restart() { return here > 0 && !lan && chosen; }
static int cfg_bool(const char *) { return lan; }
static int hacks_locked() { return 0; }
static bool opt_start_screen() { return false; }
static void opt_disable_next(UiTextId) {}
static void opt_choice_list(const char *, UiTextId, const char *const *, const char **, int n, UiTextId) { printf("%d rows\n", n); }
static void opt_text(UiTextId id, bool warn = false) { printf("%s%s\n", ids[id], warn ? " warn" : ""); }
int main(int argc, char **argv) {
    here = atoi(argv[1]), chosen = atoi(argv[2]), lan = atoi(argv[3]), low = argc > 4;
    {
#include "fps.inc"
    }
    return 0;
}
"""


@pytest.mark.parametrize(
    ("state", "want"),
    [
        (("1", "1", "1"), ["12 rows", "UI_MENU_FPS_LAN warn"]),  # #1543: 120 chosen, 60 shown and nothing said why
        (("1", "1", "0"), ["12 rows", "UI_MENU_FPS_FREE", "UI_MENU_AFTER_RESTART warn"]),
        (("1", "0", "1"), ["12 rows"]),
        (("1", "0", "0", "low"), ["12 rows", "UI_MENU_POWER_LOW warn"]),  # #1541: Windows saving power
        (("0", "1", "1"), ["5 rows", "UI_MENU_FPS_VERSION"]),
    ],
)
def test_the_frame_rate_row_says_why_it_stays_at_60(tmp_path: Path, state: tuple[str, ...], want: list[str]) -> None:
    cut = srccut.between(SOURCE, '        // Over 60, "monitor" and "unlimited"', '    }\n    // No "Logic rate" row')
    exe = srccut.build(tmp_path, FPS, {"fps.inc": cut}, flags=("-x", "c++", "-std=c++17"))
    assert srccut.run(exe, *state).stdout.splitlines() == want


HACKS = r"""
#include <stdio.h>
#define opt_begin(...) ((void)0)
#define opt_end() ((void)0)
#define opt_text(...) ((void)0)
#define locked_next() ((void)0)
#define opt_choice(key, ...) puts(key)
#define opt_slider(key, ...) puts(key)
#define opt_toggle(key, label, desc) puts(key " " #label " " #desc)
#define row_set_or_not(key, ...) puts(key)
#define opt_choice_list(key, ...) puts(key)
enum UiTextId { @IDS@ };
#include "pieces.inc"
int main() {
    tab_hacks(1.0f);
    return 0;
}
"""


def test_every_hack_has_a_row_in_the_menu(tmp_path: Path) -> None:
    # the courses' row is its own function: here only the row it makes at its end
    own = srccut.function(SOURCE, "static void row_gp_course(")
    tab = srccut.function(SOURCE, "static void tab_hacks(").replace(
        "row_gp_course();", own[own.index("opt_choice_list(") : -2].strip()
    )
    ids = ", ".join(sorted(set(re.findall(r"\bUI_MENU_\w+", tab))))
    flags = ("-x", "c++", "-std=c++17", "-w")
    out = lines(srccut.build(tmp_path, HACKS.replace("@IDS@", ids), {"pieces.inc": tab}, flags=flags))
    cfg = (ROOT / "runtime/core/base/cfg.c").read_text(encoding="utf-8")
    hacks = re.findall(r'^\s*S\("(\w+)", "hacks",', cfg, re.M)
    assert hacks and {f"MKW_{k}" for k in hacks} == {x.split()[0] for x in out}
    assert "MKW_KEEP_PLAYERS UI_MENU_KEEP_PLAYERS UI_MENU_KEEP_PLAYERS_DESC" in out


COURSES = r"""
// C headers: the Windows CI's clang is older than the MSVC STL's <cstdio> accepts (STL1000)
#include <stdio.h>
#include <string.h>
enum UiTextId { UI_MENU_GP_COURSE, UI_MENU_GP_COURSE_DESC, UI_MENU_GP_COURSE_OWN };
static const char *menu_text(UiTextId) { return "own"; }
static void opt_choice_list(const char *, UiTextId, const char *const *vals, const char *const *names, int n, UiTextId) {
    for (int i = 0; i < n; i++) printf("%s|%s\n", vals[i], names[i]);
}
#include "pieces.inc"
int main() { row_gp_course(); }
"""


def test_the_first_courses_have_names_without_the_game(tmp_path: Path) -> None:
    # the start screen has no RomFS open: the row showed the files' names ("Rainbow", "Coaster")
    row = srccut.function(SOURCE, "static void row_gp_course(")
    out = lines(srccut.build(tmp_path, COURSES, {"pieces.inc": row}, flags=("-x", "c++", "-std=c++17", "-w")))
    courses = dict(line.split("|") for line in out)
    assert len(out) == len(courses) == len(set(courses.values())) == 31 and out[0] == "|own"
    assert courses["Race_Rainbow_A_00"] == "Rainbow Road" and courses["Race_Coaster_A_00"] == "Whistlestop Summit"
    assert courses["Race_Central_A_00"] == "Peach Stadium" and courses["Race_Cave_A_00"] == "Dandelion Depths"


def test_reset_all_includes_settings_beyond_first_batch(tmp_path: Path) -> None:
    """Adding the HDR controls pushed wheel force feedback settings past the first 128 rows."""
    cut = srccut.function(SOURCE, "static void reset_all(")
    harness = r"""
#include <assert.h>
#include <stdio.h>
#include <string.h>
struct Meta { const char *key; };
static Meta rows[264];
static const Meta *cfg_meta_at(int i) { return i < 264 ? &rows[i] : nullptr; }
static int total, saved;
static int cfg_reset(const char *const *keys, int n) {
    for (int i = 0; i < n; i++) {
        assert(!strcmp(keys[i], total == 260 ? "WHEEL_FFB_SOFTLOCK" : "setting"));
        total++;
    }
    return n;
}
static void opt_save_soon() { saved++; }
static void rt_log(const char *, int n) { assert(n == total); }
#include "reset.inc"
int main() {
    for (Meta &row : rows) row.key = "setting";
    rows[0].key = "MODS"; rows[128].key = "MODS_ACK"; rows[260].key = "MODS_PLAYED";
    rows[263].key = "WHEEL_FFB_SOFTLOCK";
    reset_all();
    assert(total == 261 && saved == 1);
}
"""
    exe = srccut.build(tmp_path, harness, {"reset.inc": cut}, flags=("-x", "c++", "-std=c++17"))
    assert srccut.run(exe).returncode == 0
