"""The underrun line says why the device ran out of sound (underrun_note and audio_output_late of
runtime/audio/audio_output.c): each gap goes to what delayed the last late block, the thread's waking, the renderer's
lock or the mixing, within 100 ms of it; a gap with every block on time goes to none; the next line counts from zero;
and a device that stops asking by itself is told with how long, although the queue never ran out.

Usage: uv run pytest tests/runtime/audio/test_audio_output_late.py
"""

from __future__ import annotations

from pathlib import Path

import audiofake
import srccut

CODE = r"""
#define MS 1000000ull
static AudioOutput o;
static double asks;
// One block of 5 ms, `late` ms after its time because of `why`, and the device's requests until then (unless it stopped)
static void block(int why, int late, int stopped) {
    float lr[480];
    for (int i = 0; i < 480; i++) lr[i] = 0.25f;
    uint64_t ns[AUDIO_LATE_N] = {100000, 2000, 400000};
    ns[why] += (uint64_t)late * MS;
    now += (uint64_t)(5 + late) * MS;
    for (; asks <= (double)now; asks += 10e6)
        if (!stopped) pull(pull_user, &the_stream, 480 * 8, 480 * 8);
    audio_output_push(&o, lr, 240);
    audio_output_late(&o, ns);
}
static void blocks(int n) { while (n--) block(0, 0, 0); }
static void line(const char *name) { said[0] = 0; while (!said[0] && o.blocks_since_log < 999) blocks(1); blocks(1); printf("%s: %s\n", name, said); }

int main(void) {
    audio_output_open(&o, 240, 48000, 1);
    now = 1000 * MS, asks = (double)now;
    blocks(400);
    block(AUDIO_LATE_WAKE, 60, 0);
    blocks(60);
    block(AUDIO_LATE_LOCK, 45, 0);
    line("both");
    blocks(200);
    block(AUDIO_LATE_MIX, 50, 0);
    line("mix");
    blocks(100);
    atomic_store(&o.rd, atomic_load(&o.wr));   // the queue gone with every block on time
    line("none");
    line("quiet");
    blocks(100);
    for (int i = 0; i < 60; i++) block(0, 0, 1);
    line("stop");
    audio_output_close(&o);
    return 0;
}
"""


def test_each_gap_has_its_cause(tmp_path: Path) -> None:
    r = srccut.run(audiofake.build(tmp_path, 480, CODE))
    assert r.returncode == 0, r.stdout + r.stderr
    said = dict(line.split(": ", 1) for line in r.stdout.splitlines())
    print(r.stdout)
    assert "; late block: 1 woken (most 60.1 ms), 1 lock (45.0), 0 mixing (0.0);" in said["both"]
    assert "; late block: 0 woken (most 0.0 ms), 0 lock (0.0), 1 mixing (50.4);" in said["mix"]
    assert said["none"].startswith("audio: 1 underruns")
    assert "; late block: 0 woken (most 0.0 ms), 0 lock (0.0), 0 mixing (0.0);" in said["none"]
    assert said["quiet"] == ""
    assert said["stop"].startswith("audio: 0 underruns")
    assert "device stopped 1 times, 3" in said["stop"]
