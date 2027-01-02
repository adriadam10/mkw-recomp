"""The software keyboard's front end, runtime/sdk/swkbd/swkbd_sdl.c (text_entry_run), cut from the real source over a
scripted text entry:

- a number or a code (numeric mode, or download-code characters only in at most 12 units) asks for digits, starting
  from the game's text alone (the catalog's default name is no code); anything else asks for text when the overlay has
  a keyboard, starting from the game's text or the default name. The prompt, lengths and password flag go with it.
- the answer comes back as UTF-16; a cancel gives nothing; with no overlay drawing within its wait, or no keyboard for
  a text request, the starting text is taken (1 when there is one). MKW_SWKBD_TEST=cancel stands for Cancel.

Usage: uv run pytest tests/runtime/sdk/swkbd/test_swkbd_sdl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/swkbd/swkbd_sdl.c"

HARNESS = r"""
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define KB_LIMIT 500
typedef struct {
    uint16_t prompt[0x101];
    uint16_t initial[KB_LIMIT + 1];
    int game_initial;
    int max_len, min_len, password, numeric;
    uint32_t disabled;
} SwkbdRequest;
enum { TEXT_ENTRY_DIGITS = 0, TEXT_ENTRY_TEXT = 1 };
#define TEXT_ENTRY_PROMPT_BYTES (0x101 * 3 + 1)
#define TEXT_ENTRY_TEXT_BYTES (500 * 3 + 1)

static const char *test_knob;
static const char *cfg_get(const char *name) { return !strcmp(name, "MKW_SWKBD_TEST") ? test_knob : NULL; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
// ASCII both ways: the conversions have their own test (swkbd.c)
static size_t swkbd_utf16_to_utf8(const uint16_t *s, size_t n, char *out, size_t cap) {
    size_t i = 0;
    for (; i < n && i + 1 < cap; i++) out[i] = (char)s[i];
    out[i] = 0;
    return i;
}
static size_t swkbd_utf8_to_utf16(const char *s, uint16_t *out, size_t cap) {
    size_t i = 0;
    for (; s[i] && i < cap; i++) out[i] = (uint16_t)s[i];
    return i;
}
static int has_keyboard, answer = 1, asked;
static const char *typed = "typed";
static int text_entry_has_keyboard(void) { return has_keyboard; }
static int text_entry_ask(int kind, const char *prompt, const char *initial, int min_len, int max_len, int password,
                          char *out, size_t cap) {
    asked = 1;
    printf("ask %s prompt '%s' initial '%s' len %d-%d password %d\n", kind == TEXT_ENTRY_DIGITS ? "digits" : "text",
           prompt, initial, min_len, max_len, password);
    snprintf(out, cap, "%s", typed);
    return answer;
}

#include "run.inc"

static void put(uint16_t *dst, const char *s) { while (*s) *dst++ = (uint16_t)*s++; }

int main(int argc, char **argv) {
    // argv: numeric disabled max_len game_initial has_keyboard answer(1, 0, -1) [initial] [cancel]
    static SwkbdRequest req;
    put(req.prompt, "Code");
    req.numeric = atoi(argv[1]);
    req.disabled = (uint32_t)strtoul(argv[2], NULL, 0);
    req.max_len = atoi(argv[3]);
    req.min_len = 1;
    req.password = 0;
    req.game_initial = atoi(argv[4]);
    has_keyboard = atoi(argv[5]);
    answer = atoi(argv[6]);
    if (argc > 7) put(req.initial, argv[7]);
    if (argc > 8) test_knob = argv[8];
    uint16_t out[64];
    size_t n = 99;
    int r = text_entry_run(&req, out, 64, &n);
    char s[65] = {0};
    for (size_t i = 0; i < n && i < 64; i++) s[i] = (char)out[i];
    printf("r %d n %zu '%s' asked %d\n", r, n, s, asked);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cut = srccut.between(SOURCE, "#define DISABLED_OUTSIDE_DOWNLOAD_CODE", "int text_entry_run(")
    cut += srccut.function(SOURCE, "int text_entry_run(")
    return srccut.build(tmp_path_factory.mktemp("swkbd"), HARNESS, {"run.inc": cut})


def run(exe: Path, *args: object) -> list[str]:
    return srccut.output(exe, *map(str, args)).splitlines()


def test_a_number_asks_for_digits_from_the_games_text_alone(exe: Path) -> None:
    assert run(exe, 1, 0, 6, 1, 0, 1, "123") == ["ask digits prompt 'Code' initial '123' len 1-6 password 0",
                                                  "r 1 n 5 'typed' asked 1"]  # fmt: skip
    assert run(exe, 1, 0, 6, 0, 0, 1, "Mario")[0] == "ask digits prompt 'Code' initial '' len 1-6 password 0"


@pytest.mark.parametrize(("max_len", "kind"), [(12, "digits"), (13, "text")])
def test_a_download_code_asks_for_digits_up_to_12(exe: Path, max_len: int, kind: str) -> None:
    out = run(exe, 0, 1 << 7 | 1, max_len, 0, 1, 1, "Mario")
    assert out[0].startswith(f"ask {kind} ")


def test_text_from_the_default_name(exe: Path) -> None:
    assert run(exe, 0, 0, 10, 0, 1, 1, "Mario")[0] == "ask text prompt 'Code' initial 'Mario' len 1-10 password 0"


def test_no_keyboard_takes_the_starting_text(exe: Path) -> None:
    assert run(exe, 0, 0, 10, 0, 0, 1, "Mario") == ["r 1 n 5 'Mario' asked 0"]
    assert run(exe, 0, 0, 10, 0, 0, 1) == ["r 0 n 0 '' asked 0"]  # nothing to take


def test_no_overlay_within_the_wait_takes_the_starting_text(exe: Path) -> None:
    assert run(exe, 1, 0, 6, 1, 0, -1, "42")[-1] == "r 1 n 2 '42' asked 1"


def test_cancel(exe: Path) -> None:
    assert run(exe, 0, 0, 10, 0, 1, 0, "Mario")[-1] == "r 0 n 0 '' asked 1"
    assert run(exe, 0, 0, 10, 0, 1, 1, "Mario", "cancel") == ["r 0 n 0 '' asked 0"]  # MKW_SWKBD_TEST=cancel
