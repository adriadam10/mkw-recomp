// Adapted from MacNativeGames games/totk/runtime/audio_mixer.c @ b75be8c (MIT, Copyright (c) 2026 MacNativeGames
// contributors): the output side of its mixer. The CoreAudio output is replaced by SDL3 audio.
//
// The render thread writes each mixed block into a single-producer single-consumer ring. The SDL audio thread drains
// that ring without taking any lock: an empty ring plays silence and never blocks the render thread or the guest.
// MKW_AUDIO=none (or MKW_AUDIO_OFF) mixes without a device; MKW_AUDIO_PREFILL_MS (0..500, default 20) is the queued
// audio the output waits for after start or underrun, never less than the device's own period plus one render block
// (SDL asks a whole period at once). The stream resamples by the ratio between the game's rate and the one the device
// really drains (rate_match). Blocks late enough to leave the device without sound make the queue longer, unless the
// setting names it (queue_fit). A device that stops asking is opened again (stall_watch).
#include "audio_output.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#include "audren.h"
#include "cfg.h"
#include "host.h"

#define RING_MIN 16384   // frames, about 340 ms at 48 kHz
#define MAX_PERIOD (RING_MIN / 2)

// stall_watch, in seconds
#define STALL_FIRST 3
#define STALL_MOST 60
#define STALL_FINE 10

#define STOP_NS 20000000ull      // the device asks nothing for this long over two periods: it stopped, heard as a cut
#define LATE_NS 5000000ull       // a block this late can leave the device without sound
#define LATE_BLOCKS 20           // and explains the gaps of the next 100 ms: the queue is still low

// How much audio the output waits for before it starts, and again after an underrun: MKW_AUDIO_PREFILL_MS rounded up
// to whole 5 ms render blocks. Returns -1 for a value outside 0..500 ms.
static int prefill_blocks_for(const char *e) {
    if (!e || !*e) return 4;
    char *end;
    double ms = strtod(e, &end);
    if (end == e || *end || !(ms >= 0) || ms > 500) return -1;
    return (int)ceil(ms / 5.0);
}

// Fills `frames` frames of o->ch channels from the ring (zeros for what is missing); `need` is SDL's whole request,
// which a (re)start waits to have queued so it is not cut short by its own second chunk. Lock-free; SDL's audio thread.
static void ring_pull(AudioOutput *o, float *out, uint32_t frames, uint32_t need) {
    atomic_fetch_add(&o->callback_frames, frames);
    unsigned epoch = atomic_load_explicit(&o->stop_epoch, memory_order_acquire);
    uint64_t rd = atomic_load(&o->rd), wr = atomic_load_explicit(&o->wr, memory_order_acquire), have = wr - rd;
    if (epoch != o->callback_epoch) {   // the renderer stopped: drop what was queued before the stop
        uint64_t until = atomic_load_explicit(&o->flush_until, memory_order_acquire);
        if (until > rd) {
            rd = until < wr ? until : wr;
            atomic_store_explicit(&o->rd, rd, memory_order_release);
        }
        have = wr - rd;
        o->callback_epoch = epoch;
        o->ready = 0;
    }
    if (!atomic_load_explicit(&o->playing, memory_order_acquire)) {
        memset(out, 0, (size_t)frames * o->ch * sizeof(float));
        o->ready = 0;
        atomic_store_explicit(&o->rd, wr, memory_order_release);
        return;
    }
    if (!o->ready) {
        uint64_t prefill = (uint64_t)o->frame * (uint64_t)o->prefill;
        uint64_t period = (uint64_t)o->device_frames + (uint64_t)o->frame;   // one period plus a block of jitter
        if (prefill < period) prefill = period;
        if (prefill < need) prefill = need;
        if (prefill < frames) prefill = frames;
        // An unusually large request can exceed the ring. It fills in whole render blocks only.
        uint64_t full = o->capacity - o->capacity % (uint32_t)o->frame;
        if (prefill > full) prefill = full;
        if (have < prefill) {
            memset(out, 0, (size_t)frames * o->ch * sizeof(float));
            return;
        }
        o->ready = 1;
    }
    uint32_t n = frames < have ? frames : (uint32_t)have;
    uint64_t nonzero = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint64_t k = (rd + i) & (o->capacity - 1u);
        int any = 0;
        for (int c = 0; c < o->ch; c++) any |= (out[o->ch * i + c] = o->ring[o->ch * k + c]) != 0;
        nonzero += any;
    }
    atomic_fetch_add(&o->callback_nonzero, nonzero);
    if (n < frames) {
        memset(out + (size_t)o->ch * n, 0, (size_t)(frames - n) * o->ch * sizeof(float));
        atomic_fetch_add(&o->underruns, 1);
        atomic_fetch_add(&o->missing_frames, frames - n);
        o->ready = 0;
    }
    atomic_store_explicit(&o->rd, rd + n, memory_order_release);
}

static void SDLCALL sdl_pull(void *user, SDL_AudioStream *stream, int additional, int total) {
    (void)total;
    AudioOutput *o = user;
    uint64_t now = kern_now_ns(), since = o->asked_ns ? now - o->asked_ns : 0;
    if (since > STOP_NS + 2000000000ull * (uint64_t)o->device_frames / (uint64_t)o->rate)
        atomic_fetch_add(&o->stops, 1), atomic_fetch_add(&o->stops_ms, since / 1000000u);
    o->asked_ns = now;
    float tmp[6 * 1024];
    const int bytes = o->ch * (int)sizeof(float);   // one frame
    const uint32_t need = (uint32_t)(additional / bytes);
    while (additional > 0) {
        uint32_t frames = (uint32_t)(additional / bytes);
        if (!frames) break;
        if (frames > 1024) frames = 1024;
        ring_pull(o, tmp, frames, need);
        if (!SDL_PutAudioStreamData(stream, tmp, (int)frames * bytes)) break;
        additional -= (int)frames * bytes;
    }
}

// MKW_AUDIO_CHANNELS: auto (default: 5.1 when the default output device has 6 channels or more), 2 or 6. The game
// asks it (IAudioDevice GetActiveChannelCount, audren_sf.c) and mixes its device sink to that many, as the console
// does with a 5.1 TV or receiver; the output opens with the same count (SDL's 5.1 order FL FR FC LFE BL BR is the
// sink's). Decided once: the game asks before and after the renderer opens its output.
int audio_output_channels(void) {
    static _Atomic int ch;
    int n = atomic_load(&ch);
    if (n) return n;
    const char *e = cfg_value("MKW_AUDIO_CHANNELS"), *mode = cfg_get("MKW_AUDIO");
    SDL_AudioSpec dev = {0};
    int have = 0;
    if (!strcmp(e, "auto") && !(mode && !strcmp(mode, "none")) && SDL_InitSubSystem(SDL_INIT_AUDIO)) {
        have = SDL_GetAudioDeviceFormat(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, &dev, NULL) ? dev.channels : 0;
        SDL_QuitSubSystem(SDL_INIT_AUDIO);   // output_open takes its own reference
    }
    n = !strcmp(e, "6") || have >= 6 ? 6 : 2;
    int was = 0;
    if (atomic_compare_exchange_strong(&ch, &was, n))
        rt_log("audio: %s output (MKW_AUDIO_CHANNELS=%s, default device %d channels)", n == 6 ? "5.1" : "stereo", e, have);
    return atomic_load(&ch);
}

static void device_close(AudioOutput *o) {
    if (!o->stream) return;
    SDL_DestroyAudioStream(o->stream);   // closes the device and waits for the callback to finish
    SDL_QuitSubSystem(SDL_INIT_AUDIO);
    o->stream = NULL;
}

// Opens the default device; o->stream stays NULL without one, with no SDL reference kept. The render thread sets
// device_ok, so a reopening leaves the ring to it until the end.
static void device_open(AudioOutput *o) {
    if (!SDL_InitSubSystem(SDL_INIT_AUDIO)) {
        rt_log("audio: SDL audio init failed (%s): mixing without sound", SDL_GetError());
        return;
    }
    SDL_AudioSpec spec = {SDL_AUDIO_F32, o->ch, o->rate};
    o->asked_ns = 0;
    o->stream = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, &spec, sdl_pull, o);
    if (!o->stream) {
        rt_log("audio: no output device (%s): mixing without sound", SDL_GetError());
        SDL_QuitSubSystem(SDL_INIT_AUDIO);
        return;
    }
    if (!SDL_ResumeAudioStreamDevice(o->stream)) {
        rt_log("audio: starting the output failed (%s): mixing without sound", SDL_GetError());
        device_close(o);
        return;
    }
    o->ratio = 1;
    const char *skew = cfg_get("MKW_AUDIO_SKEW");
    o->skew = skew && atof(skew) >= 0.5 && atof(skew) <= 2 ? atof(skew) : 1;
    if (o->skew != 1) {
        SDL_SetAudioStreamFrequencyRatio(o->stream, (float)o->skew);
        rt_log("audio: the device made %.5fx as fast as it says (MKW_AUDIO_SKEW, a test of rate matching)", o->skew);
    }
    SDL_AudioDeviceID dev = SDL_GetAudioStreamDevice(o->stream);
    SDL_AudioSpec got = {0};
    int period = 0;
    if (!SDL_GetAudioDeviceFormat(dev, &got, &period) || period < 0) period = 0;
    if (period > MAX_PERIOD) period = MAX_PERIOD;
    o->device_frames = period;
    const char *name = SDL_GetAudioDeviceName(dev);
    int prefill_ms = atomic_load(&o->prefill) * 5, floor_ms = (period + o->frame) * 1000 / o->rate;
    rt_log("audio: SDL device '%s' opened, %d Hz %s float, period %d frames (device %d Hz %d ch), prefill %d ms, "
           "driver %s", name ? name : "?", o->rate, o->ch == 6 ? "5.1" : "stereo", period, got.freq, got.channels,
           prefill_ms > floor_ms ? prefill_ms : floor_ms, SDL_GetCurrentAudioDriver() ? SDL_GetCurrentAudioDriver() : "?");
}

void audio_output_open(AudioOutput *o, int frame, int rate, int playing) {
    const char *pe = cfg_get("MKW_AUDIO_PREFILL_MS");
    int prefill = prefill_blocks_for(pe);
    if (prefill < 0) {
        rt_log("audio: MKW_AUDIO_PREFILL_MS=%s is not 0..500 ms: using 20", pe);
        prefill = 4;
        pe = NULL;
    }
    atomic_store(&o->prefill, prefill);
    o->prefill_least = pe && *pe ? 0 : prefill;   // 0: the player's own, never changed
    o->frame = frame;
    o->rate = rate;
    atomic_store(&o->playing, playing);
    o->ch = audio_output_channels();
    const char *mode = cfg_get("MKW_AUDIO");
    if ((mode && !strcmp(mode, "none")) || cfg_get("MKW_AUDIO_OFF")) {
        rt_log("audio: MKW_AUDIO=none: mixing without a device");
        return;
    }
    // At 48 kHz a 500 ms prefill needs 24000 frames. Leave room for the extra device period that
    // rate_match targets. Keep the same allocation across device reopens while the mixer keeps writing.
    o->capacity = RING_MIN;
    while (o->capacity < (uint32_t)(frame * prefill + MAX_PERIOD)) o->capacity *= 2;
    o->ring = calloc((size_t)o->capacity * (size_t)o->ch, sizeof *o->ring);
    if (!o->ring) {
        rt_log("audio: ring allocation failed: mixing without a device");
        return;
    }
    device_open(o);
    o->device_ok = o->stream != NULL;
    o->sw_wait = o->device_ok ? STALL_FIRST : 0;
}

// The queue as long as the lateness this computer shows: on a busy Windows the render thread wakes 20 to 60 ms late now
// and then, past the ~30 ms queued, and each time is a gap. After 5 s with gaps the queue covers the latest block behind
// one of them that QUEUE_MOST can cover (a longer stop is a gap whatever is queued); rate_match fills it with no cut.
// A block shorter for each minute without gaps, back to the start; the minutes double each time it had to grow again,
// so a lateness that comes back is a gap ever more rarely. Render thread only, once per 5 s.
#define QUEUE_MOST 16   // blocks: 80 ms, about 50 more than a computer without gaps hears its sound after the picture
#define QUEUE_CALM 12   // notes of 5 s
static void queue_fit(AudioOutput *o) {
    int was = atomic_load(&o->prefill), want = was;
    uint64_t late = o->late.fit_ns;
    o->late.fit_ns = 0;
    if (!o->prefill_least) return;
    if (late) {
        want = (int)((late * (uint64_t)o->rate / 1000000000u + (uint64_t)o->device_frames) / (uint64_t)o->frame) + 1;
        if (want > QUEUE_MOST) want = QUEUE_MOST;
        if (want > was) o->calm_need = o->calm_need ? o->calm_need * 2 : QUEUE_CALM;
        o->calm = 0;
    } else if (was > o->prefill_least && ++o->calm >= o->calm_need) {
        want = was - 1;
        o->calm = 0;
    }
    if (late ? want <= was : want == was) return;
    atomic_store(&o->prefill, want);
    if (late) rt_log("audio: %d ms of sound queued instead of %d: a block %.1f ms late left the device without any",
                     want * 5, was * 5, (double)late / 1e6);
}

// One line per 5 s of output while the device runs out of audio, with or without MKW_TRACE: each underrun is a gap
// the player hears (#544), with what delayed the block before it (audio_output_late; the rest found every block on
// time: the queue was low or the device asked in bursts), and the times the device itself stopped. Render thread only.
static void underrun_note(AudioOutput *o) {
    if (!o->device_ok || ++o->blocks_since_log < 1000) return;
    o->blocks_since_log = 0;
    queue_fit(o);
    uint64_t now = atomic_load(&o->underruns), stops = atomic_exchange(&o->stops, 0);
    uint64_t stops_ms = atomic_exchange(&o->stops_ms, 0);
    if (now == o->underruns_logged && !stops) return;
    const unsigned *n = o->late.n;
    const uint64_t *most = o->late.most_ns;
    rt_log("audio: %llu underruns in the last 5 s (%llu total, %llu frames of silence), device period %d frames; "
           "late block: %u woken (most %.1f ms), %u lock (%.1f), %u mixing (%.1f); device stopped %llu times, %llu ms",
           (unsigned long long)(now - o->underruns_logged), (unsigned long long)now,
           (unsigned long long)atomic_load(&o->missing_frames), o->device_frames,
           n[AUDIO_LATE_WAKE], (double)most[AUDIO_LATE_WAKE] / 1e6, n[AUDIO_LATE_LOCK],
           (double)most[AUDIO_LATE_LOCK] / 1e6, n[AUDIO_LATE_MIX], (double)most[AUDIO_LATE_MIX] / 1e6,
           (unsigned long long)stops, (unsigned long long)stops_ms);
    o->underruns_logged = now;
    memset(o->late.n, 0, sizeof o->late.n);
    memset(o->late.most_ns, 0, sizeof o->late.most_ns);
}

void audio_output_late(AudioOutput *o, const uint64_t ns[AUDIO_LATE_N]) {
    int why = 0;
    for (int i = 1; i < AUDIO_LATE_N; i++)
        if (ns[i] > ns[why]) why = i;
    if (++o->late.age > LATE_BLOCKS) o->late.worst_ns = 0;
    if (ns[why] >= LATE_NS && ns[why] >= o->late.worst_ns) o->late.worst_ns = ns[why], o->late.why = why, o->late.age = 0;
    uint64_t now = atomic_load(&o->underruns), gaps = now - o->late.seen;
    o->late.seen = now;
    if (!gaps || !o->late.worst_ns) return;
    o->late.n[o->late.why] += (unsigned)gaps;
    if (o->late.worst_ns > o->late.fit_ns && o->late.worst_ns <= QUEUE_MOST * 5000000ull) o->late.fit_ns = o->late.worst_ns;
    if (o->late.worst_ns > o->late.most_ns[o->late.why]) o->late.most_ns[o->late.why] = o->late.worst_ns;
}

// Rate matching (#544): the renderer fills the ring at its rate by the wall clock (audren.c render_thread), the device
// drains it at whatever rate it really runs, and the two differ: by a fraction of a per mille between any sound card's
// crystal and the system clock, and by 8.1 % on a player's PipeWire (quantum 2048, rates 44100/48000) that took
// 44 032 frames a second of the 48 000 written (215 requests of 1024 in every 5 s), so the ring stayed full and 8 % of
// the blocks were dropped: choppy sound. Each second the device's own rate is read (frames SDL pulled over the ratio in
// force) and device_rate makes one of the last readings; the stream resamples by game rate / device rate, corrected by
// up to 1 % to bring the queue back to the start threshold plus a period. A device at the right rate keeps a ratio of
// 1.000x. The level line (MKW_TRACE=audio) gives the ratio.
// MKW_AUDIO_SKEW (a test, default 1): multiplies the ratio SDL gets without the matching knowing, as a device at
// another rate would (0.91875 is the player's 44 100 against 48 000). Render thread only.
#define RATE_READINGS ((unsigned)(sizeof ((AudioOutput *)0)->rm_rate / sizeof(double)))
#define RATE_DEAD 0.003   // nearer than this to the game's rate is the game's: the queue's correction follows a crystal

static int rate_cmp(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

// The mean of the readings near their median; the game's rate until three agree. A device that stops for 300 ms (a busy
// computer, a load) reads 30 % slow that second, and a mean over every reading took it for a slow device: resampled 2 to
// 9 % too fast, more than the correction can give back, the queue ran dry several times a second for half a minute
// (most of the gaps in the Windows logs of 0.1.16 to 0.1.30). Near: two periods, as SDL asks by periods, and 0.5 %.
static double device_rate(const AudioOutput *o) {
    double v[RATE_READINGS], sum = 0;
    unsigned n = o->rm_n < RATE_READINGS ? o->rm_n : RATE_READINGS, near = 0;
    if (!n) return o->rate;
    memcpy(v, o->rm_rate, n * sizeof *v);
    qsort(v, n, sizeof *v, rate_cmp);
    double median = v[n / 2], most = 2.0 * o->device_frames + 0.005 * o->rate;
    for (unsigned i = 0; i < n; i++)
        if (fabs(v[i] - median) <= most) sum += v[i], near++;
    if (near < 3 || near * 2 <= n) return o->rate;
    double dead = RATE_DEAD + (double)o->device_frames / (near * (double)o->rate);   // one request more or less in them
    return fabs(sum / near / o->rate - 1) < dead ? o->rate : sum / near;
}

static void rate_match(AudioOutput *o) {
    if (!o->device_ok) return;
    o->rm_fill += (double)(atomic_load(&o->wr) - atomic_load_explicit(&o->rd, memory_order_acquire));
    if (++o->rm_blocks * o->frame < o->rate) return;   // a second of render blocks
    uint64_t now = kern_now_ns(), pulled = atomic_load(&o->callback_frames);
    double queued = o->rm_fill / o->rm_blocks;
    o->rm_fill = 0;
    o->rm_blocks = 0;
    if (o->rm_ns) {
        double secs = (double)(now - o->rm_ns) / 1e9, got = (double)(pulled - o->rm_pulled) / o->ratio;
        if (secs > 0.5 && secs < 2) o->rm_rate[o->rm_n++ % RATE_READINGS] = got / secs;
    }
    o->rm_ns = now;
    o->rm_pulled = pulled;
    double device = device_rate(o);
    double start = (double)o->frame * o->prefill, floor = (double)o->device_frames + o->frame;
    double target = (start > floor ? start : floor) + o->device_frames;
    // A bursty device can drain a period at once. Reserve half a period above the mean plus a whole block.
    double high = (double)o->capacity - o->frame - 0.5 * o->device_frames;
    if (target > high) target = high;
    double fix = (queued - target) / (4.0 * o->rate);   // the excess drained over about 4 s
    if (fix > 0.01) fix = 0.01;
    if (fix < -0.01) fix = -0.01;
    double r = o->rate / device * (1 + fix);
    if (r < 0.85) r = 0.85;
    if (r > 1.15) r = 1.15;
    if (fabs(r - o->ratio) < 0.0002) return;
    o->ratio = r;
    SDL_SetAudioStreamFrequencyRatio(o->stream, (float)(r * o->skew));
    if (!o->rm_logged && fabs(o->rate / device - 1) > 0.005) {
        o->rm_logged = 1;
        rt_log("audio: the device takes %.0f frames a second of the %d written: resampled by %.4fx to match",
               device, o->rate, r);
    }
}

// Some outputs stop asking for sound after a while (an HDMI screen: DKB-Recomp's #762, whose fix gave the idea) and the
// game stayed silent until it was started again. After STALL_FIRST seconds of blocks written without a request the
// device is closed and opened again, from a thread of its own as closing waits for the driver. While it stays silent the
// wait doubles, up to STALL_MOST; STALL_FINE seconds of sound bring it back. Counted in blocks and not by the clock: a
// computer back from sleep is not a stall. Render thread only.
static void reopen_thread(void *p) {
    AudioOutput *o = p;
    device_close(o);
    device_open(o);
    atomic_store_explicit(&o->reopened, 1, memory_order_release);
}

static void stall_watch(AudioOutput *o, int frames) {
    if (o->reopen) {
        if (!atomic_load_explicit(&o->reopened, memory_order_acquire)) return;
        plat_thread_join(o->reopen);
        o->reopen = NULL;
        o->device_ok = o->stream != NULL;
        o->rm_ns = 0, o->rm_blocks = 0, o->rm_n = 0, o->rm_fill = 0;
        atomic_fetch_add_explicit(&o->stop_epoch, 1, memory_order_release);   // the callback waits for the prefill again
        o->sw_quiet = 0;
        return;
    }
    if (!o->sw_wait) return;
    uint64_t pulled = atomic_load(&o->callback_frames);
    o->sw_quiet += (uint64_t)frames;
    if (pulled != o->sw_pulled) {
        o->sw_pulled = pulled;
        o->sw_fine += o->sw_quiet;
        o->sw_quiet = 0;
        if (o->sw_fine >= (uint64_t)o->rate * STALL_FINE) o->sw_wait = STALL_FIRST;
        return;
    }
    if (o->sw_quiet < (uint64_t)o->rate * (uint64_t)o->sw_wait) return;
    rt_log("audio: the output has asked for no sound in %d s: opening it again", o->sw_wait);
    o->sw_quiet = o->sw_fine = 0;
    o->sw_wait = o->sw_wait * 2 < STALL_MOST ? o->sw_wait * 2 : STALL_MOST;
    atomic_store(&o->reopened, 0);
    o->reopen = plat_thread_new(reopen_thread, o, "audio-reopen");
    if (o->reopen) o->device_ok = 0;   // the stream is the thread's until it ends; the ring keeps the latest frames
}

// Render thread only.
static void output_push(AudioOutput *o, const float *lr, int frames) {
    uint64_t wr = atomic_load(&o->wr), rd = atomic_load_explicit(&o->rd, memory_order_acquire);
    if (o->device_ok && wr + (uint64_t)frames - rd > o->capacity) {   // device stalled: drop this frame
        atomic_fetch_add(&o->overruns, 1);
        return;
    }
    if (o->ring) for (int i = 0; i < frames; i++) {
        uint64_t k = (wr + (uint64_t)i) & (o->capacity - 1u);
        memcpy(o->ring + o->ch * k, lr + o->ch * i, (size_t)o->ch * sizeof(float));
    }
    atomic_store_explicit(&o->wr, wr + (uint64_t)frames, memory_order_release);
    if (!o->device_ok) atomic_store(&o->rd, wr + (uint64_t)frames);   // no device: the ring only keeps the latest frames
}

void audio_output_push(AudioOutput *o, const float *lr, int frames) {
    output_push(o, lr, frames);
    underrun_note(o);
    rate_match(o);
    stall_watch(o, frames);
}

void audio_output_set_running(AudioOutput *o, int running) {
    if (!running) {
        atomic_store_explicit(&o->flush_until, atomic_load_explicit(&o->wr, memory_order_acquire), memory_order_release);
        atomic_fetch_add_explicit(&o->stop_epoch, 1, memory_order_release);
    }
    atomic_store_explicit(&o->playing, running, memory_order_release);
}

void audio_output_close(AudioOutput *o) {
    if (o->reopen) plat_thread_join(o->reopen), o->reopen = NULL;
    device_close(o);
    free(o->ring);
    o->ring = NULL;
}
