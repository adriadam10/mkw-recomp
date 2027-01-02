"""The audio preview's feed of runtime/ui/pages/get_mods/get_mods_audio.cpp (SDL's audio thread), cut from the real
source and built without SDL: the clock and the stream are scripted.

- a page that ticked within 300 ms gets its samples, and the next frame moves on;
- a page silent for longer than 300 ms is taken as gone: nothing is queued and the preview is marked stale;
- the UI thread storing a newer heartbeat between the feed's two reads (the clock, then the heartbeat) is not a page
  gone: an unsigned `now - heartbeat` wrapped around and stopped a preview that was playing (#1115's review).

Usage: uv run pytest tests/runtime/ui/pages/get_mods/test_get_mods_audio.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/ui/pages/get_mods/get_mods_audio.cpp"


HARNESS = r"""
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#define SDLCALL
typedef struct SDL_Mutex SDL_Mutex;
typedef struct SDL_AudioStream SDL_AudioStream;
enum class GbPreview { Idle, Loading, Playing, Paused, Ended, Failed };

// the clock: `now`; with `race` set, the UI thread stores a newer heartbeat right after the feed read the clock
static uint64_t now;
static bool race;
static uint64_t SDL_GetTicks(void);
static int queued;  // bytes the feed put on the stream
static bool SDL_PutAudioStreamData(SDL_AudioStream *, const void *, int n) { queued += n; return true; }

#include "feed.inc"

static uint64_t SDL_GetTicks(void) {
    const uint64_t t = now;
    if (race) S.heartbeat = now + 1;
    return t;
}

static void feed(const char *what) {
    queued = 0, S.stale = false;
    Feed(nullptr, nullptr, 64 * 2 * (int)sizeof(float), 0);
    printf("%s: queued %d stale %d pos %llu\n", what, queued, (int)S.stale.load(), (unsigned long long)S.pos.load());
}

int main() {
    S.clip.channels = 2, S.clip.rate = 48000;
    S.clip.pcm.assign(2 * 1000, 0.5f);
    now = 10000, S.heartbeat = 9900;
    feed("ticked");
    now = 10000, S.heartbeat = 9000;
    feed("gone");
    now = 10000, S.heartbeat = 10000, race = true;
    feed("race");
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> str:
    cuts = {
        "feed.inc": "namespace {\n"
        + srccut.between(SOURCE, "constexpr uint64_t kMaxSeconds", "SDL_Mutex *Lock()")
        + srccut.function(SOURCE, "void SDLCALL Feed(")
        + "}\n"
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-const-variable")
    exe = srccut.build(tmp_path_factory.mktemp("get_mods_audio"), HARNESS, cuts, flags=flags)
    return srccut.output(exe)


def test_a_ticking_page_gets_its_samples(out: str) -> None:
    assert "ticked: queued 512 stale 0 pos 64" in out


def test_a_silent_page_is_gone(out: str) -> None:
    assert "gone: queued 0 stale 1 pos 64" in out


def test_a_newer_heartbeat_between_the_reads_is_no_page_gone(out: str) -> None:
    assert "race: queued 512 stale 0 pos 128" in out
