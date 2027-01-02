"""The output follows the rate the device really drains (rate_match of runtime/audio/audio_output.c) without taking a
stop for a slow device: one that stops asking for 300 ms, early or later, once or every half minute, plays on with no
gap and no resampling beyond the 1 % that puts the queue back (a mean over every reading made 10 to 60 gaps), and one
that drains 44 032 or 44 100 frames a second of 48 000 (#544) is still resampled to match, with no gap and no block lost.

Usage: uv run pytest tests/runtime/audio/test_audio_output_rate.py
"""

from __future__ import annotations

from pathlib import Path

import audiofake
import pytest
import srccut

# argv: the device's frames a second, when it stops (s), for how long (ms), and every how many seconds again (0: once).
# 120 s of game; prints the gaps, the blocks dropped, and the least and most it resampled by from the 8th second on.
CODE = r"""
static AudioOutput o;
int main(int argc, char **argv) {
    (void)argc;
    double rate = atof(argv[1]), stop = atof(argv[2]), lasts = atof(argv[3]) / 1000, every = atof(argv[4]);
    audio_output_open(&o, 240, 48000, 1);
    float lr[480];
    for (int i = 0; i < 480; i++) lr[i] = 0.25f;
    double asks = 0.003, owed = 0, least = 9, most = 0;   // when the device asks next; frames of the ring it is owed
    for (int block = 0; block < 24000; block++) {
        double t = block * 0.005;
        now = 1000000000ull + (uint64_t)block * 5000000ull;
        audio_output_push(&o, lr, 240);
        for (; asks < t + 0.005; asks += PERIOD / rate) {
            double since = every > 0 && asks > stop ? fmod(asks - stop, every) : asks - stop;
            if (since >= 0 && since < lasts) asks += lasts - since;
            owed += PERIOD * ratio;
            int n = (int)owed;
            owed -= n;
            pull(pull_user, &the_stream, n * 8, n * 8);
        }
        if (t < 8) continue;
        if (ratio < least) least = ratio;
        if (ratio > most) most = ratio;
    }
    printf("%llu %llu %.4f %.4f\n", (unsigned long long)o.underruns, (unsigned long long)o.overruns, least, most);
    return 0;
}
"""


@pytest.fixture(scope="module", params=[480, 1024])
def program(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    return audiofake.build(tmp_path_factory.mktemp("rate"), request.param, CODE)


def play(program: Path, *args: float) -> tuple[int, int, float, float]:
    r = srccut.run(program, *map(str, args))
    assert r.returncode == 0, r.stdout + r.stderr
    gaps, lost, least, most = r.stdout.split()
    return int(gaps), int(lost), float(least), float(most)


@pytest.mark.parametrize(("stop", "every"), [(2.5, 0), (10, 0), (60, 0), (10, 30)])
def test_a_device_that_stops_is_not_a_slow_one(program: Path, stop: float, every: float) -> None:
    gaps, _, least, most = play(program, 48000, stop, 300, every)
    assert gaps == 0
    assert least > 0.989
    assert most < 1.0101


@pytest.mark.parametrize("rate", [44032, 44100])
def test_a_device_off_its_rate_is_matched(program: Path, rate: int) -> None:
    gaps, lost, least, most = play(program, rate, 1000, 0, 0)
    assert (gaps, lost) == (0, 0)
    assert 48000 / rate * 0.989 < least
    assert most < 48000 / rate * 1.011


def test_a_device_at_its_rate_is_left_alone(program: Path) -> None:
    gaps, lost, least, most = play(program, 48002, 1000, 0, 0)
    assert (gaps, lost) == (0, 0)
    assert least > 0.997
    assert most < 1.003
