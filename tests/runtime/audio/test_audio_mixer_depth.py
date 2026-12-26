"""The order the submixes are folded in (mix_depths of runtime/audio/audio_mixer.c), cut out of the source: a mix that
sends through a splitter comes before every mix the splitter sends to, as one with a plain destination does, whatever
their numbers; unused splitter destinations do not count, and a loop in the graph ends.

Usage: uv run pytest tests/runtime/audio/test_audio_mixer_depth.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

SOURCE = Path(__file__).resolve().parents[3] / "runtime/audio/audio_mixer.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define SPLITTER_UNUSED 0xffffffffu
typedef struct { int32_t in_use, dest_mix_id; uint32_t dest_splitter_id; } AudrenMixIn;
typedef struct { int32_t dest; uint8_t used; } SplitDest;
typedef struct { int32_t ndest; int32_t *ids; } SplitInfo;
typedef struct { int nsplit; SplitInfo *split; SplitDest *dest; } Mixer;
typedef struct { Mixer *mixer; AudrenMixIn *mixes; struct { int submix_count; } param; } AudioRenderer;
#include "depth.inc"

#define CHECK(c) do { if (!(c)) { printf("line %d\n", __LINE__); return 1; } } while (0)

int main(void) {
    AudrenMixIn mix[6];
    for (int i = 0; i < 6; i++) mix[i] = (AudrenMixIn){1, i ? 0 : -1, SPLITTER_UNUSED};
    int32_t ids[] = {0, 1};
    SplitInfo split = {2, ids};
    SplitDest dest[] = {{2, 1}, {4, 1}};
    Mixer m = {1, &split, dest};
    AudioRenderer r = {&m, mix, {5}};
    int d[6];

    mix[2].dest_mix_id = 1;            // 2 -> 1 -> final
    mix[5].in_use = 0;
    mix_depths(&r, d, 6);
    CHECK(d[0] == 0 && d[1] == 1 && d[2] == 2 && d[3] == 1 && d[4] == 1);

    mix[3].dest_splitter_id = 0, mix[3].dest_mix_id = -1;   // 3 -> splitter -> 2 and 4
    mix_depths(&r, d, 6);
    CHECK(d[3] == 3 && d[3] > d[2] && d[3] > d[4]);

    dest[0].used = 0;                  // only 4 left
    mix_depths(&r, d, 6);
    CHECK(d[3] == 2);

    mix[1].dest_mix_id = 2;            // 1 <-> 2
    mix_depths(&r, d, 6);
    return 0;
}
"""


def test_a_splitter_s_mixes_come_after_it(tmp_path: Path) -> None:
    body = srccut.function(SOURCE, "static int mix_valid(")
    body += srccut.function(SOURCE, "static void mix_depths(")
    exe = srccut.build(tmp_path, HARNESS, {"depth.inc": body})
    r = srccut.run(exe)
    assert r.returncode == 0, r.stdout + r.stderr
