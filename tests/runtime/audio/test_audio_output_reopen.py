"""An output that stops asking for sound is opened again (stall_watch of runtime/audio/audio_output.c), the whole file
built against a fake SDL and a thread the harness runs by hand: 3 s without a request close the device and open it from
another thread, the render thread goes on meanwhile, the wait doubles up to a minute while it stays silent and comes
back to 3 s after 10 s of sound, a failed open leaves no SDL reference behind, and neither a device that keeps asking
nor MKW_AUDIO=none ever reopens. A prefill up to 500 ms starts on the first request with enough audio queued.

Usage: uv run pytest tests/runtime/audio/test_audio_output_reopen.py
"""

from __future__ import annotations

from pathlib import Path

import srccut

AUDIO = Path(__file__).resolve().parents[3] / "runtime/audio"

SDL = r"""
#pragma once
#include <stdbool.h>
#define SDLCALL
#define SDL_INIT_AUDIO 0x10u
#define SDL_AUDIO_F32 1
#define SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK 1
typedef struct SDL_AudioStream SDL_AudioStream;
typedef unsigned SDL_AudioDeviceID;
typedef struct { int format, channels, freq; } SDL_AudioSpec;
typedef void (*Pull)(void *, SDL_AudioStream *, int, int);
bool SDL_InitSubSystem(unsigned f);
void SDL_QuitSubSystem(unsigned f);
const char *SDL_GetError(void);
SDL_AudioStream *SDL_OpenAudioDeviceStream(SDL_AudioDeviceID d, const SDL_AudioSpec *s, Pull p, void *u);
bool SDL_ResumeAudioStreamDevice(SDL_AudioStream *s);
void SDL_DestroyAudioStream(SDL_AudioStream *s);
bool SDL_SetAudioStreamFrequencyRatio(SDL_AudioStream *s, float r);
SDL_AudioDeviceID SDL_GetAudioStreamDevice(SDL_AudioStream *s);
bool SDL_GetAudioDeviceFormat(SDL_AudioDeviceID d, SDL_AudioSpec *s, int *period);
const char *SDL_GetAudioDeviceName(SDL_AudioDeviceID d);
const char *SDL_GetCurrentAudioDriver(void);
bool SDL_PutAudioStreamData(SDL_AudioStream *s, const void *p, int n);
"""

PLATFORM = r"""
#pragma once
#include <stdint.h>
typedef struct PlatThread PlatThread;
typedef void (*PlatThreadFn)(void *);
PlatThread *plat_thread_new(PlatThreadFn fn, void *arg, const char *name);
void plat_thread_join(PlatThread *t);
"""

HARNESS = r"""
#include <stdio.h>
#include "audio_output.c"

struct SDL_AudioStream { int open; };
struct PlatThread { int ran; };
static struct SDL_AudioStream the_stream;
static struct PlatThread the_thread;
static PlatThreadFn job; static void *job_arg;
static Pull pull; static void *pull_user;
static int refs, opens, closes, open_fails, threads, stalled; static uint64_t now;
static const char *audio_mode, *prefill;

bool SDL_InitSubSystem(unsigned f) { (void)f; refs++; return true; }
void SDL_QuitSubSystem(unsigned f) { (void)f; refs--; }
const char *SDL_GetError(void) { return "fake"; }
SDL_AudioStream *SDL_OpenAudioDeviceStream(SDL_AudioDeviceID d, const SDL_AudioSpec *s, Pull p, void *u) {
    (void)d; (void)s;
    if (open_fails) return NULL;
    pull = p; pull_user = u; opens++; the_stream.open = 1;
    return &the_stream;
}
bool SDL_ResumeAudioStreamDevice(SDL_AudioStream *s) { (void)s; return true; }
void SDL_DestroyAudioStream(SDL_AudioStream *s) { s->open = 0; closes++; }
bool SDL_SetAudioStreamFrequencyRatio(SDL_AudioStream *s, float r) { (void)r; return s->open; }
SDL_AudioDeviceID SDL_GetAudioStreamDevice(SDL_AudioStream *s) { (void)s; return 2; }
bool SDL_GetAudioDeviceFormat(SDL_AudioDeviceID d, SDL_AudioSpec *s, int *period) {
    (void)d; s->channels = 2; s->freq = 48000;
    if (period) *period = 960;
    return true;
}
const char *SDL_GetAudioDeviceName(SDL_AudioDeviceID d) { (void)d; return "fake"; }
const char *SDL_GetCurrentAudioDriver(void) { return "fake"; }
bool SDL_PutAudioStreamData(SDL_AudioStream *s, const void *p, int n) { (void)s; (void)p; (void)n; return true; }
PlatThread *plat_thread_new(PlatThreadFn fn, void *arg, const char *name) {
    (void)name; job = fn; job_arg = arg; the_thread.ran = 0; threads++;
    return &the_thread;
}
static void run_job(void) { if (job) job(job_arg); job = NULL; }
void plat_thread_join(PlatThread *t) { (void)t; run_job(); }
uint64_t kern_now_ns(void) { return now; }
void rt_log(const char *f, ...) { (void)f; }
const char *cfg_get(const char *n) {
    if (prefill && !strcmp(n, "MKW_AUDIO_PREFILL_MS")) return prefill;
    return !strcmp(n, "MKW_AUDIO") ? audio_mode : NULL;
}
const char *cfg_value(const char *n) { (void)n; return "2"; }

static AudioOutput o;
static int blocks;
// `ms` of game: a 5 ms block pushed each time, and the device asking 960 frames every 20 ms unless it stalled
static void play(int ms) {
    float lr[480];
    for (int i = 0; i < 480; i++) lr[i] = 0.25f;
    for (int t = 0; t < ms; t += 5) {
        audio_output_push(&o, lr, 240);
        now += 5000000;
        if (++blocks % 4 == 0 && the_stream.open && !stalled) pull(pull_user, &the_stream, 960 * 8, 960 * 8);
    }
}
#define CHECK(c, m) do { if (!(c)) { printf("%s (opens %d closes %d threads %d refs %d)\n", m, opens, closes, threads, refs); return 1; } } while (0)

int main(void) {
    audio_output_open(&o, 240, 48000, 1);
    play(20000);
    CHECK(opens == 1 && threads == 0, "a device that keeps asking is left alone");

    stalled = 1;
    play(2900);
    CHECK(threads == 0, "2.9 s of silence: not yet");
    play(200);
    CHECK(threads == 1 && closes == 0, "3 s: the reopening starts, on its thread");
    uint64_t wr = atomic_load(&o.wr), lost = atomic_load(&o.overruns);
    play(5000);
    CHECK(threads == 1 && atomic_load(&o.wr) == wr + 240000 && atomic_load(&o.overruns) == lost,
          "the render thread goes on while the driver closes");
    stalled = 0;
    run_job();
    play(1000);
    CHECK(opens == 2 && closes == 1 && refs == 1 && o.device_ok, "opened again, with one SDL reference");
    CHECK(atomic_load(&o.rd) < atomic_load(&o.wr), "it plays from the ring");

    // it stalls again before 10 s of sound: the waits go on doubling, and an open that fails is tried again
    int wait[] = {6, 12, 24, 48, 60, 60};
    stalled = open_fails = 1;
    for (int k = 0; k < 6; k++) {
        int was = threads;
        play(wait[k] * 1000 - 100);
        CHECK(threads == was, "a doubled wait, not before");
        play(200);
        CHECK(threads == was + 1, "a doubled wait, up to a minute");
        run_job();
        play(5);
        CHECK(refs == 0 && !o.device_ok, "a failed open keeps no SDL reference");
    }
    stalled = open_fails = 0;
    play(60100);
    run_job();
    play(11000);
    CHECK(o.device_ok && refs == 1, "back after failing");
    stalled = 1;
    int was = threads;
    play(3100);
    CHECK(threads == was + 1, "after 10 s of sound the wait is 3 s again");
    audio_output_close(&o);   // with the reopening under way: it waits for it
    CHECK(refs == 0 && opens == closes && !the_stream.open, "closed, nothing left");

    static AudioOutput none;
    o = none;
    audio_mode = "none";
    was = threads;
    audio_output_open(&o, 240, 48000, 1);
    play(10000);
    CHECK(threads == was && refs == 0, "MKW_AUDIO=none never opens a device");
    audio_output_close(&o);

    // 68 whole blocks fit in 16384 frames. With a 341 ms prefill SDL used to wait forever for the 69th.
    audio_mode = NULL;
    stalled = 0;
    const struct { const char *ms; int first_pull_ms; } cases[] = {
        {"0", 40}, {"340", 340}, {"341", 360}, {"500", 500},
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        o = none;
        blocks = 0;
        prefill = cases[i].ms;
        audio_output_open(&o, 240, 48000, 1);
        play(cases[i].first_pull_ms - 20);
        CHECK(!atomic_load(&o.callback_nonzero), "started before the configured prefill");
        play(20);
        CHECK(atomic_load(&o.callback_nonzero) == 960, "missed the first playable request");
        play(10000);
        CHECK(atomic_load(&o.callback_nonzero) == 480960, "the rest of the stream plays");
        CHECK(!atomic_load(&o.overruns) && !atomic_load(&o.underruns), "room for whole blocks");
        audio_output_close(&o);
    }
    return 0;
}
"""


def test_a_silent_output_is_opened_again(tmp_path: Path) -> None:
    for folder in ("SDL3", "platform"):
        (tmp_path / folder).mkdir()
    cuts = {
        "SDL3/SDL.h": SDL,
        "platform/platform.h": PLATFORM,
        "host.h": "#pragma once\n#include <stdint.h>\nuint64_t kern_now_ns(void);\nvoid rt_log(const char *f, ...);\n",
        "audren.h": "#pragma once\nint audio_output_channels(void);\n",
        "cfg.h": "#pragma once\nconst char *cfg_get(const char *);\nconst char *cfg_value(const char *);\n",
    }
    cuts |= {f: (AUDIO / f).read_text(encoding="utf-8") for f in ("audio_output.c", "audio_output.h")}
    r = srccut.run(srccut.build(tmp_path, HARNESS, cuts))
    assert r.returncode == 0, r.stdout + r.stderr
