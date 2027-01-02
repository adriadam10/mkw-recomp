"""Sounds cut because the game had no samples for them (voice_dry and cut_note of runtime/audio/audio_mixer.c, cut out
of the source): a playing voice without a buffer that goes on within 2 s is one cut under its own category with its
length, in one line per 5 s; a sound that ended and is played again later is none, nor is one that had not started.

Usage: uv run pytest tests/runtime/audio/test_audio_mixer_cuts.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[3] / "runtime/audio/audio_mixer.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
enum { AUDIO_CAT_UNTAGGED, AUDIO_CAT_MUSIC, AUDIO_CAT_EFFECTS, AUDIO_CAT_VOICES, AUDIO_CAT_COUNT };
typedef struct { int valid[4]; unsigned index, consumed; uint16_t dry; uint8_t tag_cat; } ServerVoice;
typedef struct {
    uint64_t dry_runs, dry_blocks; int dry_count[256];
    unsigned cuts[AUDIO_CAT_COUNT], cut_most, cut_blocks;
} Mixer;
static void rt_log(const char *f, ...) { va_list a; va_start(a, f); vprintf(f, a); va_end(a); puts(""); }
#include "cuts.inc"

static Mixer m;
static void blocks(ServerVoice *v, int has, int n) {
    v->valid[v->index] = has;
    while (n--) if (voice_dry(&m, v, 3) == has) puts("wrong answer");
}
static void line(const char *name) { printf("%s: ", name); m.cut_blocks = 999; cut_note(&m); puts(""); }

int main(void) {
    ServerVoice music = {.consumed = 9, .tag_cat = AUDIO_CAT_MUSIC}, horn = {.consumed = 9, .tag_cat = AUDIO_CAT_EFFECTS};
    ServerVoice fresh = {.consumed = 0, .tag_cat = AUDIO_CAT_VOICES};
    blocks(&music, 1, 50), blocks(&music, 0, 60), blocks(&music, 1, 50), blocks(&music, 0, 2), blocks(&music, 1, 1);
    blocks(&fresh, 0, 10), blocks(&fresh, 1, 10);
    line("cut");
    line("next");
    blocks(&horn, 1, 10), blocks(&horn, 0, 70000), blocks(&horn, 1, 10);
    line("again");
    return 0;
}
"""


def test_cuts_are_told_apart_from_ends(tmp_path: Path) -> None:
    cut = srccut.between(SOURCE, "#define CUT_BLOCKS", "// Level meter (MKW_TRACE=audio)")
    r = srccut.run(srccut.build(tmp_path, HARNESS, {"cuts.inc": cut}))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "wrong answer" not in r.stdout
    said = r.stdout.split("\n")
    assert said[0] == (
        "cut: audio: sounds cut while the game had no samples for them, last 5 s: "
        "music 2, effects 0, voices 0, other 0; the longest 300 ms"
    )
    assert "next: " in said
    assert "again: " in said
