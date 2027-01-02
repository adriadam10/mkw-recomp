"""The queue is as long as the lateness a computer shows (queue_fit of runtime/audio/audio_output.c): a render thread
that wakes 25, 40 or 60 ms late every 3 s makes a gap each time with the 20 ms of a computer without that, and stops
making them after the first notes; a stop of half a second changes nothing, as no queue covers it; the queue comes back
once the lateness is over; and a prefill the player set is never changed.

Usage: uv run pytest tests/runtime/audio/test_audio_output_queue.py
"""

from __future__ import annotations

from pathlib import Path

import audiofake
import pytest
import srccut

# argv: how late it wakes (ms), every how many seconds, until which second, MKW_AUDIO_PREFILL_MS ("-": not set).
# 20 min of game; prints the gaps of its first 20 s and the later ones, and the blocks queued at the end of the
# lateness and of the game.
CODE = r"""
static AudioOutput o;
int main(int argc, char **argv) {
    (void)argc;
    double late = atof(argv[1]) / 1000, every = atof(argv[2]), until = atof(argv[3]), asks = 0.003, due = 0, free_at = 0, owed = 0;
    if (strcmp(argv[4], "-")) prefill = argv[4];
    audio_output_open(&o, 240, 48000, 1);
    float lr[480];
    for (int i = 0; i < 480; i++) lr[i] = 0.25f;
    unsigned long long first = 0;
    int at_end = 0;
    double next_late = 2;
    for (double t = 0; t < 1200; t += 0.001) {
        now = 1000000000ull + (uint64_t)(t * 1e9);
        if (due >= next_late && t < until) free_at = due + late, next_late += every;
        uint64_t woken = free_at > due ? (uint64_t)((free_at - due) * 1e9) : 0;
        for (; due <= t && free_at <= t; due += 0.005, woken = 0) {
            audio_output_push(&o, lr, 240);
            audio_output_late(&o, (uint64_t[]){woken, 1000, 300000});
        }
        for (; asks <= t; asks += PERIOD / 48000.0) {
            owed += PERIOD * ratio;
            int n = (int)owed;
            owed -= n;
            pull(pull_user, &the_stream, n * 8, n * 8);
        }
        if (t < 20) first = atomic_load(&o.underruns);
        if (t < until) at_end = atomic_load(&o.prefill);
    }
    printf("%llu %llu %d %d\n", first, (unsigned long long)atomic_load(&o.underruns) - first, at_end, atomic_load(&o.prefill));
    return 0;
}
"""


@pytest.fixture(scope="module")
def program(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return audiofake.build(tmp_path_factory.mktemp("queue"), 480, CODE)


def play(program: Path, *args: object) -> tuple[int, ...]:
    r = srccut.run(program, *map(str, args))
    assert r.returncode == 0, r.stdout + r.stderr
    return tuple(map(int, r.stdout.split()))


@pytest.mark.parametrize("late", [25, 40, 60])
def test_the_queue_covers_the_lateness(program: Path, late: int) -> None:
    first, later, _, after = play(program, late, 3, 300, "-")
    assert first <= 4
    assert later <= 1
    assert after <= 8  # on its way back, a block every one or two minutes


def test_a_lateness_that_goes_on_is_rarely_a_gap(program: Path) -> None:
    first, later, _, _ = play(program, 40, 3, 1200, "-")  # 400 times late in 20 min
    assert first + later <= 6


def test_a_long_stop_changes_nothing(program: Path) -> None:
    assert play(program, 500, 30, 300, "-")[2:] == (4, 4)


def test_a_computer_on_time_keeps_its_queue(program: Path) -> None:
    assert play(program, 3, 3, 1200, "-") == (0, 0, 4, 4)


def test_the_players_own_prefill_stays(program: Path) -> None:
    assert play(program, 40, 3, 300, 20)[2:] == (4, 4)
