"""The full-screen movies and the end credits' names on frames of two ticks (runtime/core/boot/movie_rate.c, patch set
movierate, #1178), cut from the real source, and the sites of the 1.8.0 and 1.9.0 patch tables, without a game.

Why: below 60 fps the credits' movie fell behind its music and the game paused the music, half a second every 1.6 s.
"""

from __future__ import annotations

from pathlib import Path
import re

import pytest

import srccut

ROOT = srccut.ROOT
SOURCE = ROOT / "runtime/core/boot/movie_rate.c"

# The game's own step (1.8.0 main+0x24e9a10): nothing before the 941st count, then one speed a call
HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "defs.inc"
#include "ticks.inc"
#include "step.inc"
#include "room.inc"
#include "due.inc"
int main(int argc, char **argv) {
    if (argc == 4 && argv[1][0] == 'r') {   // a player of 1 or 2 pictures a frame, the decoder's work memory
        _Alignas(8) uint8_t frame[0x80] = {0};
        *(uint64_t *)(frame + 0x10) = strtoull(argv[3], NULL, 0), *(int32_t *)(frame + 0x38) = atoi(argv[2]);
        int more = movie_room(frame);
        printf("%d %#llx %d\n", more, (unsigned long long)*(uint64_t *)(frame + 0x10), *(int32_t *)(frame + 0x38));
        return 0;
    }
    if (argc == 4 && argv[1][0] == 'd') {   // frames of an interval that last REAL ticks, asked twice each
        MovieClock m = {0};
        int interval = atoi(argv[2]), most = 0;
        double real = 5, frame = atof(argv[3]);
        uint64_t ticks = 7;
        long got = 0, played = 0;
        for (int i = 0; i < 6000; i++) {
            if (i == 3000) real += 600;   // a pause: the game's time stands still
            int out = movie_due(&m, ticks, real, interval);
            if (out != movie_due(&m, ticks, real, interval)) return 1;
            got += out, played++, most = out > most ? out : most;
            ticks += (uint64_t)interval, real += frame;
        }
        printf("%ld %.0f %d\n", got, (double)played * frame, most);
        return 0;
    }
    for (int page = 0; page < 2; page++) {   // a second time through: the counts start over
        float y = 0;
        int frames = 0, first = 0, calls = 0;
        while (frames < 2000) {
            int ticks = movie_ticks(atoi(argv[1 + calls % (argc - 1)]));
            int count = credits_step(++calls, ticks, 0.5f, &y);
            if (count >= CREDITS_FIRST) { y += 0.5f; if (!first) first = frames; }
            frames += ticks;
        }
        printf("%d %d %g ", calls, first, (double)y);
    }
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    text = SOURCE.read_text()
    enum = re.search(r"^enum \{.*?^\};\n", text, re.M | re.S)[0]
    return srccut.build(tmp_path_factory.mktemp("movie_rate"), HARNESS, {
        "defs.inc": enum,
        "ticks.inc": srccut.function(SOURCE, "static int movie_ticks("),
        "step.inc": srccut.function(SOURCE, "static int credits_step("),
        "room.inc": srccut.function(SOURCE, "static int movie_room("),
        "due.inc": "#define LATE_START 3.0\n" + re.search(r"^typedef struct .* MovieClock;$", text, re.M)[0] + "\n"
                   + srccut.function(SOURCE, "static int movie_due("),
    })


@pytest.mark.parametrize("ticks", [("1",), ("2",), ("1", "2"), ("2", "1", "1")])
def test_the_names_keep_the_movies_time(exe: Path, ticks: tuple[str, ...]) -> None:
    # 2000 ticks of movie: the names start at the console's 940 and go as far, but for the frame that crosses each end
    out = [float(x) for x in srccut.run(exe, *ticks).stdout.split()]
    assert out[:3] == out[3:]
    calls, first, y = out[:3]
    assert calls == pytest.approx(2000 * len(ticks) / sum(map(int, ticks)), abs=2)
    assert first == pytest.approx(940, abs=1) and y == pytest.approx(530, abs=1)


def test_one_tick_is_the_consoles_step(exe: Path) -> None:
    assert srccut.run(exe, "1").stdout.split() == ["2000", "940", "530"] * 2


@pytest.mark.parametrize(("interval", "frame", "most"), [("1", "1", 1), ("2", "2", 2), ("1", "1.12", 2), ("2", "2.25", 3)])
def test_the_time_a_slow_pc_loses(exe: Path, interval: str, frame: str, most: int) -> None:
    # at full speed never a picture more; at 0.89x (#1178's log) as many as the music's time, and none for a pause
    got, real, top = (int(x) for x in srccut.run(exe, "d", interval, frame).stdout.split())
    assert top == most and got == pytest.approx(real, abs=8)


def test_two_pictures_need_their_memory(exe: Path) -> None:
    # without it a 2560x1440 movie had no texture and the game fell (28/12/2026)
    assert srccut.run(exe, "r", "1", "0x8c00000").stdout.split() == ["1", "0x7c00000", "2"]
    assert srccut.run(exe, "r", "1", "0x1400000").stdout.split() == ["0", "0x1400000", "1"]   # little work memory
    assert srccut.run(exe, "r", "2", "0x1400000").stdout.split() == ["0", "0x1400000", "2"]   # a small movie's player


def bl_target(at: int, word: int) -> int:
    assert word >> 26 == 0x25, f"{word:#x} is not a bl"
    imm = word & 0x3FFFFFF
    return at + 4 * (imm - (1 << 26) if imm >> 25 else imm)


@pytest.mark.parametrize("table", ["patches-mkw-180.txt", "patches-mkw-190.txt"])
def test_sites(table: str) -> None:
    text = (ROOT / "recomp" / table).read_text()
    fpcam = re.search(r"^site fpcam main ([0-9a-f]+) [0-9a-f]+ ([0-9a-f]+)", text, re.M)
    page = bl_target(int(fpcam[1], 16), int(fpcam[2], 16)) & ~0xFFF
    slot = {k: int(v, 16) for k, v in re.findall(r"#define (\w+)_HOST (0x[0-9a-f]+)", SOURCE.read_text())}
    # the instruction each host stands in for: fmov s0/s1, #1.0; ldr w8, [x19, #0x444]; mov w0, #0x1a0
    host = {0x1E2E1000: slot["MOVIE_SPEED_S0"], 0x1E2E1001: slot["MOVIE_SPEED_S1"], 0xB9444668: slot["CREDITS_COUNT"],
            0x52803400: slot["MOVIE_ROOM"]}  # fmt: skip
    assert re.search(r"^set movierate MKW_MOVIE_RATE_PATCH 1", text, re.M)
    sites = [[int(x, 16) for x in s] for s in
             re.findall(r"^site movierate main ([0-9a-f]+) ([0-9a-f]+) ([0-9a-f]+)", text, re.M)]
    assert len(sites) == 5
    for at, orig, repl in sites:
        assert bl_target(at, repl) == page + host[orig]
