"""The game's language and focus state as runtime/sdk/ov/ov_system.c answers nn::oe, cut from the real source:

- switch_language: a system locale tag to the Switch language the game ships: pt-BR only for Brazil (6bc3a5db),
  zh-Hant for the Hant script, Taiwan, Hong Kong and Macao, es-419 for Spanish outside Spain, en-GB for the British
  regions, Polish and Thai only when this copy has them, Spain's other languages as its Spanish, the rebuilt ones
  (Turkish, Ukrainian...) as British English, en-US for the rest.
- ov_language / ov_text_language: MKW_LANG first, where an old mkw.ini's zh-CN and zh-TW are read as the scripts the
  game has texts for (#1012: it showed Japanese); a rebuilt language tells the game its base and romfs its own code;
  the menu language picked in Settings is the fallback before the system's (discussion #193).
- oe_set_focus / oe_hold_focus: no focus change reaches the game before its startup logo ends (#83 #89 #92: a window
  that lost the focus during the boot ended the run), and a plugin's hold is out of focus whatever the window says.

Usage: uv run pytest tests/runtime/sdk/ov/test_ov_system.py
"""

from __future__ import annotations

from pathlib import Path
import subprocess

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/ov/ov_system.c"

HARNESS = r"""
#include <assert.h>
#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { OE_MSG_FOCUS_STATE_CHANGED = 15 };
typedef int PlatMutex;
#define PLAT_MUTEX_INIT 0
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static const char *cfg_get(const char *k) { return getenv(k); }
static const char *plat_user_locale(void) { const char *v = getenv("TEST_LOCALE"); return v ? v : ""; }
static int romfs_has_language(const char *code) { const char *v = getenv("TEST_ROMFS"); return v && strstr(v, code); }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static void rt_fatal(const char *fmt, ...) { (void)fmt; puts("fatal"); exit(3); }
static int messages, frozen;
static void oe_push_message(uint32_t m) { assert(m == OE_MSG_FOCUS_STATE_CHANGED); messages++; }
static void freeze_set(int on, int why) { (void)why; frozen = on; }
static volatile int32_t focus_mode;

#include "lang.inc"
#include "focus.inc"

static void focus(void) {
    oe_set_focus(0);                                     // during the boot's logo: nothing reaches the game
    assert(focus_state == 1 && messages == 0 && focus_window == 2);
    logo_done = 1;                                       // FinishStartupLogo tells what waits (ov_finish_logo)
    oe_set_focus(1);
    assert(focus_state == 1 && messages == 1);
    oe_set_focus(0);
    assert(focus_state == 2 && messages == 2);
    oe_set_focus(1);
    focus_mode = 2;                                      // SuspendAndNotify
    assert(oe_hold_focus(1, 1) == 1 && focus_state == 2 && frozen == 1);   // a plugin's overlay: HOME
    oe_set_focus(0);
    oe_set_focus(1);                                     // the window's changes wait for the hold's end
    assert(focus_state == 2);
    focus_mode = 1;                                      // Notify only (online): runs on out of focus
    hold_apply();
    assert(frozen == 0);
    int before = messages;
    assert(oe_hold_focus(0, 0) == 0 && focus_state == 1 && messages == before + 1);
}

int main(int argc, char **argv) {
    if (!strcmp(argv[1], "switch"))
        for (int i = 2; i < argc; i++) printf("%s\n", switch_language(argv[i]));
    if (!strcmp(argv[1], "lang")) {
        const char *t = ov_text_language();
        printf("%s %s\n", ov_language(), t ? t : "-");
    }
    if (!strcmp(argv[1], "focus")) focus(), puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "lang.inc": srccut.between(
            SOURCE, "static const char *switch_language(", "// LanguageCode GetDesiredLanguage()"
        ),
        "focus.inc": srccut.between(SOURCE, "static volatile int32_t focus_state = 1", "int oe_suspended(void)"),
    }
    cuts["focus.inc"] = "static void hold_apply(void);\n" + cuts["focus.inc"]
    return srccut.build(tmp_path_factory.mktemp("ov_system"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


def run(exe: Path, *args: str, **env: str) -> list[str]:
    clean = srccut.clean_env()
    r = subprocess.run([str(exe), *args], capture_output=True, text=True, timeout=30, env={**clean, **env})
    assert r.returncode in (0, 3), r.stderr
    return r.stdout.splitlines()


TAGS = {
    "pt-BR": "pt-BR", "pt_PT": "pt", "pt": "pt", "zh-Hant-TW": "zh-Hant", "zh_HK": "zh-Hant", "zh-CN": "zh-Hans",
    "zh-Hans-SG": "zh-Hans", "es-419": "es-419", "es_MX": "es-419", "es-ES": "es", "es": "es", "fr-CA": "fr-CA",
    "fr_BE": "fr", "en-GB": "en-GB", "en_AU": "en-GB", "en-US": "en-US", "en-IN": "en-US", "ca-ES": "es", "eu": "es",
    "tr-TR": "en-GB", "uk_UA": "en-GB", "pl-PL": "en-US", "th": "en-US", "sv-SE": "en-US", "JA-jp": "ja",
    "de_AT": "de", "ko-KR": "ko",
}  # fmt: skip


def test_system_locale_to_switch_language(exe: Path) -> None:
    assert dict(zip(TAGS, run(exe, "switch", *TAGS))) == TAGS
    assert run(exe, "switch", "pl-PL", "th-TH", TEST_ROMFS="pl th") == ["pl", "th"]  # 1.5.0 and 1.7.0 copies


@pytest.mark.parametrize(("env", "expected"), [
    ({"MKW_LANG": "zh-CN"}, "zh-Hans -"),                     # an old mkw.ini (#1012)
    ({"MKW_LANG": "zh-TW"}, "zh-Hant -"),
    ({"MKW_LANG": "pt-BR"}, "pt-BR -"),
    ({"MKW_LANG": "ca"}, "es ca"),                            # rebuilt over the game's Spanish
    ({"MKW_LANG": "uk"}, "en-GB uk"),
    ({"TEST_LOCALE": "pt-BR"}, "pt-BR -"),
    ({"TEST_LOCALE": "tr-TR"}, "en-GB tr"),
    ({"MKW_LOCALE": "fr-CA", "TEST_LOCALE": "de-DE"}, "fr-CA -"),
    ({"TEST_LOCALE": "en-GB", "MKW_MENU_LANG": "ja"}, "ja -"),           # the menu's language first (#193)
    ({"TEST_LOCALE": "en-GB", "MKW_MENU_LANG": "en"}, "en-GB -"),        # the menu's English keeps the region
    ({"TEST_LOCALE": "de-DE", "MKW_MENU_LANG": "th"}, "de -"),           # Thai the copy lacks: the system's
    ({}, "en-US -"),
])  # fmt: skip
def test_game_language(exe: Path, env: dict[str, str], expected: str) -> None:
    assert run(exe, "lang", **env) == [expected]


def test_unknown_language_is_fatal(exe: Path) -> None:
    assert run(exe, "lang", MKW_LANG="xx-YY") == ["fatal"]


def test_focus_waits_for_the_logo_and_the_hold(exe: Path) -> None:
    assert run(exe, "focus") == ["ok"]
