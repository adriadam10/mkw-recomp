// The audio output: the mixer's blocks (audio_mixer.c) to the sound device through a ring and an SDL3 audio stream.
#pragma once
#include <stdatomic.h>
#include <stdint.h>

#include <SDL3/SDL.h>

#include "platform/platform.h"

enum { AUDIO_LATE_WAKE, AUDIO_LATE_LOCK, AUDIO_LATE_MIX, AUDIO_LATE_N };   // what delayed a block: audio_output_late

typedef struct AudioOutput {
    SDL_AudioStream *stream; int device_ok, rate, frame, ch;   // frame: a render block; ch: audio_output_channels
    float *ring;
    uint32_t capacity;                            // frames, power of two, fixed until the output closes
    _Atomic uint64_t wr, rd, underruns, overruns, missing_frames, callback_frames, callback_nonzero;
    _Atomic int playing; int ready;                // ready: the callback's own state
    _Atomic uint64_t flush_until; _Atomic unsigned stop_epoch; unsigned callback_epoch;
    _Atomic int prefill; int prefill_least, calm, calm_need;   // render blocks; queue_fit: the least, notes without a gap, those a block less asks
    int device_frames;                             // the device's period
    uint64_t underruns_logged, blocks_since_log;   // underrun line without MKW_TRACE (render thread)
    uint64_t asked_ns; _Atomic uint64_t stops, stops_ms;   // the device's last request (callback); its stops since the line
    struct { uint64_t worst_ns, seen, fit_ns; int why, age; unsigned n[AUDIO_LATE_N]; uint64_t most_ns[AUDIO_LATE_N]; } late;
    double ratio, skew;                            // rate_match: the stream's resampling ratio; MKW_AUDIO_SKEW
    double rm_rate[32], rm_fill; unsigned rm_n;    // the device's frames a second, its last readings; queued sum
    uint64_t rm_ns, rm_pulled; int rm_blocks, rm_logged;
    PlatThread *reopen; _Atomic int reopened;      // stall_watch: the thread reopening the device, 1 once it is done
    uint64_t sw_pulled, sw_quiet, sw_fine;         // frames pulled at the last look; written since then; while it asked
    int sw_wait;                                   // seconds of silence before a reopening; 0: no device ever opened
} AudioOutput;

// Opens the default device for blocks of `frame` frames at `rate`; without one the blocks pushed are dropped. `o` zeroed.
void audio_output_open(AudioOutput *o, int frame, int rate, int playing);
void audio_output_close(AudioOutput *o);
void audio_output_set_running(AudioOutput *o, int running);   // stopped: silence, and what was queued is dropped
void audio_output_push(AudioOutput *o, const float *lr, int frames);   // one block of o->ch channels; render thread only
// After each block: how late the render thread woke for it, waited for the renderer's lock and took to mix it, so the
// underrun line says why the device ran out. Render thread only.
void audio_output_late(AudioOutput *o, const uint64_t ns[AUDIO_LATE_N]);
