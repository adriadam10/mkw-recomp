"""The audio output (runtime/audio/audio_output.c) built whole against a fake SDL, a clock and a thread run by hand.

build(folder, period, code) -> the program: HEAD, then `code` with its main(). The device says it asks `period` frames.
"""

from __future__ import annotations

from pathlib import Path

import srccut

AUDIO = Path(__file__).resolve().parents[2] / "runtime/audio"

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

HEAD = r"""
#include <stdarg.h>
#include <stdio.h>
#include "audio_output.c"

struct SDL_AudioStream { int open; };
struct PlatThread { int ran; };
static struct SDL_AudioStream the_stream;
static struct PlatThread the_thread;
static PlatThreadFn job; static void *job_arg;
static Pull pull; static void *pull_user;
static double ratio = 1;   // what the stream was told to resample by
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
bool SDL_SetAudioStreamFrequencyRatio(SDL_AudioStream *s, float r) { ratio = r; return s->open; }
SDL_AudioDeviceID SDL_GetAudioStreamDevice(SDL_AudioStream *s) { (void)s; return 2; }
bool SDL_GetAudioDeviceFormat(SDL_AudioDeviceID d, SDL_AudioSpec *s, int *period) {
    (void)d; s->channels = 2; s->freq = 48000;
    if (period) *period = PERIOD;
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
static char said[1024];   // the last line logged
void rt_log(const char *f, ...) {
    va_list a;
    va_start(a, f);
    vsnprintf(said, sizeof said, f, a);
    va_end(a);
}
const char *cfg_get(const char *n) {
    if (prefill && !strcmp(n, "MKW_AUDIO_PREFILL_MS")) return prefill;
    return !strcmp(n, "MKW_AUDIO") ? audio_mode : NULL;
}
const char *cfg_value(const char *n) { (void)n; return "2"; }
"""

CUTS = {
    "SDL3/SDL.h": SDL,
    "platform/platform.h": PLATFORM,
    "host.h": "#pragma once\n#include <stdint.h>\nuint64_t kern_now_ns(void);\nvoid rt_log(const char *f, ...);\n",
    "audren.h": "#pragma once\nint audio_output_channels(void);\n",
    "cfg.h": "#pragma once\nconst char *cfg_get(const char *);\nconst char *cfg_value(const char *);\n",
}


def build(tmp_path: Path, period: int, code: str) -> Path:
    for folder in ("SDL3", "platform"):
        (tmp_path / folder).mkdir()
    cuts = CUTS | {f: (AUDIO / f).read_text(encoding="utf-8") for f in ("audio_output.c", "audio_output.h")}
    return srccut.build(tmp_path, f"#define PERIOD {period}\n{HEAD}{code}", cuts)
