// The audio renderer's RequestUpdate (runtime/audio/audren.c, its section cut out by test_audren_update.py as
// request.inc) fed synthetic REV11/REV15 voice records: state belongs to the input slot, not the record's id.
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "audren.h"

void rt_log(const char *fmt, ...) { (void)fmt; }
static void need(int ok, const char *what) { if (!ok) { fprintf(stderr, "%s\n", what); exit(3); } }
static int revision_number(uint32_t rev) { return (int)(rev >> 24) - '0'; }
void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
void audio_mixer_update_effects(AudioRenderer *r) { (void)r; }
void audio_mixer_update_routing(AudioRenderer *r, const uint8_t *s, uint32_t sn, const uint8_t *m, uint32_t mn, int mc) {
    (void)r; (void)s; (void)sn; (void)m; (void)mn; (void)mc;
}
void audio_mixer_effect_result(AudioRenderer *r, int i, void *p, unsigned n) { (void)r; (void)i; (void)p; (void)n; }
uint32_t audio_mixer_sink_written(AudioRenderer *r, int i) { (void)r; (void)i; return 0; }

#include "request.inc"

static void set_voice(uint8_t *p, int rev, const AudrenVoiceIn *v) {
    if (rev < 15) memcpy(p, v, sizeof *v);
    else {
        AudrenVoiceInV2 v2 = {0};
        memcpy(v2.prefix, v, sizeof v2.prefix);
        memcpy(v2.tail, (const uint8_t *)v + 0x3c, sizeof v2.tail);
        memcpy(p, &v2, sizeof v2);
    }
}

int main(int argc, char **argv) {
    int rev = argc > 1 ? atoi(argv[1]) : 11;
    AudioRenderer r = {0};
    r.param.voice_count = 3; r.param.sink_count = 1; r.logged = 1;
    ServerVoice voices[3] = {0}; AudrenPoolIn pools[12] = {0};
    AudrenMixIn mixes[1] = {0}; AudrenSinkIn sinks[1] = {0}; AudrenChannelIn channels[18] = {0};
    r.voices = voices; r.pools = pools; r.mixes = mixes; r.sinks = sinks; r.channels = channels;
    AudrenHeader h = {0};
    h.revision = AUDREN_REV(rev); h.behavior = 0x10; h.memory_pools = sizeof pools;
    size_t stride = rev >= 15 ? sizeof(AudrenVoiceInV2) : sizeof(AudrenVoiceIn);
    h.voices = 3 * stride; h.mixes = sizeof mixes; h.sinks = sizeof sinks;
    h.total = sizeof h + h.behavior + h.memory_pools + h.voices + h.mixes + h.sinks;
    uint8_t *input = calloc(h.total, 1), output[16384];
    memcpy(input, &h, sizeof h);
    uint8_t *vdata = input + sizeof h + h.behavior + h.memory_pools;
    AudrenVoiceIn active = {0};
    active.id = 0; active.in_use = 1; active.play_state = PLAY_STARTED; active.sample_rate = 48000;
    active.channel_count = 1; active.pitch = active.volume = 1;
    for (int i = 0; i < 4; i++) active.wave_buffers[i].sent = 1;
    set_voice(vdata, rev, &active);
    // Slot 1 was active previously, then the client freed/zeroed it; slot 2 has always been unused.
    voices[1].in.in_use = 1; voices[1].state = SV_STARTED; voices[1].valid[0] = 1;
    voices[0].played = 1234; voices[0].consumed = 7; voices[0].offset = 33; voices[0].valid[0] = 1;
    request_update(&r, input, h.total, output, sizeof output, 0);
    need(voices[0].in.in_use && voices[0].state == SV_STARTED, "unused record stopped active voice 0");
    need(voices[0].played == 1234 && voices[0].consumed == 7 && voices[0].offset == 33 && voices[0].valid[0],
         "unused record reset active voice 0 cursor/status");
    need(!voices[1].in.in_use && voices[1].state == SV_STOPPED && !voices[1].valid[0], "freed slot kept playing");
    AudrenHeader *out = (AudrenHeader *)output;
    AudrenVoiceOut status;
    memcpy(&status, output + sizeof *out + out->memory_pools, sizeof status);
    need(status.played_samples == 1234 && status.wave_buffers_consumed == 7, "wrong slot's status returned");
    // A new voice in a reused slot resets that slot (including its cached audio tag), and clearing slot 0 stops it.
    active.id = 1; active.is_new = 1;
    set_voice(vdata + stride, rev, &active);
    voices[1].played = 999; voices[1].tag_addr = 0x10000; voices[1].tag_gen = 5; voices[1].tag_cat = 1;
    memset(vdata, 0, stride);
    request_update(&r, input, h.total, output, sizeof output, 0);
    need(!voices[0].in.in_use && voices[0].state == SV_STOPPED, "cleared slot 0 kept playing");
    need(voices[1].in.in_use && voices[1].state == SV_STARTED && !voices[1].played, "new voice slot was not reset");
    need(!voices[1].tag_addr && !voices[1].tag_gen && !voices[1].tag_cat, "new voice slot kept stale audio tag");

    // One render block has room for 140 samples past the first buffer. With an end-of-stream marker
    // the mixer leaves those silent, so the clock must leave the next sound at sample zero.
    r.param.sample_rate = 48000;
    r.param.sample_count = 240;
    int16_t first[100], next[480];
    for (int i = 0; i < 100; i++) first[i] = 8192;
    for (int i = 0; i < 480; i++) next[i] = (int16_t)(16384 + i);
    float samples[6][MAX_FRAME];
    memset(vdata, 0, h.voices);
    active.id = 0;
    active.is_new = 1;
    active.sample_format = FMT_PCM16;
    for (int empty = 0; empty <= 1; empty++) for (int eos = 0; eos <= 1; eos++) {
        active.wave_buffer_count = 2 + empty;
        active.wave_buffers[0] = (AudrenWaveBuffer){.address = (uintptr_t)first, .size = sizeof first, .end = 100};
        if (empty) active.wave_buffers[1] = (AudrenWaveBuffer){0};
        active.wave_buffers[empty].end_of_stream = eos;
        active.wave_buffers[1 + empty] = (AudrenWaveBuffer){.address = (uintptr_t)next, .size = sizeof next, .end = 480};
        set_voice(vdata, rev, &active);
        request_update(&r, input, h.total, output, sizeof output, 0);
        voices_prepare(&r);
        voice_render(&r, &voices[0], samples, r.param.sample_count);
        advance_voice(&r, &voices[0], (double)r.param.sample_count / r.param.sample_rate);
        need(samples[0][99] == 0.25f, "lost the end of the first buffer");
        need(samples[0][100] == (eos ? 0 : 0.5f), "wrong output at stream boundary");
        need(voices[0].consumed == (uint32_t)(1 + empty), "wrong number of released buffers");
        need(voices[0].played == (eos ? 0u : 240u), "clock advanced past the end of the stream");
        voices_prepare(&r);
        voice_render(&r, &voices[0], samples, r.param.sample_count);
        need(samples[0][0] == next[eos ? 0 : 140] / 32768.0f, "wrong first sample of next block");
    }
    free(input);
    puts("voice slots and stream boundaries passed");
    return 0;
}
