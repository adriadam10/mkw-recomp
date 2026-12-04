// The Get Mods page's audio preview (get_mods_audio.h). One worker thread fetches the file through gamebanana.py and
// decodes it (dr_mp3 for MP3, stb_vorbis for Ogg Vorbis: runtime/third_party) into float samples; the UI thread then
// opens an SDL audio stream of the file's own rate and channels on the default output, which SDL resamples and mixes
// with the game's own stream (runtime/audio), so the game's mixer is not touched. The stream pulls the samples through
// Feed, which also keeps the page's heartbeat: the shell draws only the page on top and tells a page nothing when it
// leaves, so a preview whose page stopped calling PreviewTick goes silent by itself instead of playing on over the next
// page or the game.
#include "get_mods_audio.h"

#include <SDL3/SDL.h>
#include <algorithm>
#include <atomic>
#include <cstdlib>
#include <cstring>
#include <vector>

#include "get_mods_gb.h"

extern "C" {
#include "cfg.h"
#include "platform/platform.h"
}

// The decoders, from memory only (the file is read by plat_file_read: a path in UTF-8 on Windows too).
// dr_mp3.h v0.7.4, github.com/mackron/dr_libs @ aec2dd20 (public domain or MIT-0); stb_vorbis.c v1.25,
// github.com/nothings/stb @ 033efa1b (MIT or public domain), named .h: both unchanged, licenses at the end of each file
#define DR_MP3_IMPLEMENTATION
#define DR_MP3_NO_STDIO
#include "../../../third_party/dr_libs/dr_mp3.h"
#define STB_VORBIS_NO_STDIO
#define STB_VORBIS_NO_PUSHDATA_API
#include "../../../third_party/stb/stb_vorbis.h"

namespace pages {
namespace gb {
namespace {

// The longest stretch decoded: previews are excerpts (the ones seen 20 s to 2 min); a long one stops at 3 minutes, so a
// file of the 8 MB gamebanana.py takes holds at most ~63 MB of samples (48 kHz stereo floats).
constexpr uint64_t kMaxSeconds = 180;
constexpr uint64_t kHeartbeatMs = 300; // a page frame is 16-33 ms: 300 ms without one is a page that left

struct Clip {
    std::vector<float> pcm; // interleaved
    int channels = 0, rate = 0;
};

struct State {
    SDL_Mutex *lock = nullptr;
    // the worker's side (under the lock)
    std::string want;        // the url to fetch and decode
    std::string exe_dir;
    int gen = 0;             // bumped by each new url and each stop: a late result of an older one is dropped
    bool worker = false;
    bool decoded = false;    // `next` holds want's samples
    bool failed = false;
    Clip next;
    // the UI thread's side
    std::string url;         // the current preview
    GbPreview state = GbPreview::Idle;
    Clip clip;               // url's samples, kept for a Play after its end
    SDL_AudioStream *stream = nullptr;
    float gain = -1;
    // shared with Feed (SDL's audio thread)
    std::atomic<uint64_t> pos{0};       // the next frame fed
    std::atomic<uint64_t> heartbeat{0}; // SDL_GetTicks of the page's last PreviewTick
    std::atomic<bool> stale{false};     // Feed found the page gone
};
State S;

SDL_Mutex *Lock() {
    if (!S.lock) S.lock = SDL_CreateMutex();
    return S.lock;
}

struct Guard {
    Guard() { SDL_LockMutex(Lock()); }
    ~Guard() { SDL_UnlockMutex(S.lock); }
};

// The player's volume (Settings > Sound, the game's mixer reads the same rows): 0..1, 0 when muted.
float Gain() {
    if (cfg_int("MKW_MUTE")) return 0;
    const double pct = cfg_double("MKW_VOLUME");
    return static_cast<float>(std::clamp(pct, 0.0, 100.0) / 100.0);
}

bool DecodeMp3(const uint8_t *data, uint64_t n, Clip *out) {
    drmp3 mp3;
    if (!drmp3_init_memory(&mp3, data, static_cast<size_t>(n), nullptr)) return false;
    out->channels = static_cast<int>(mp3.channels), out->rate = static_cast<int>(mp3.sampleRate);
    bool ok = out->channels > 0 && out->rate > 0;
    if (ok) {
        const uint64_t max = kMaxSeconds * static_cast<uint64_t>(out->rate);
        const uint64_t chunk = 4096;
        uint64_t frames = 0;
        while (frames < max) {
            out->pcm.resize((frames + chunk) * static_cast<uint64_t>(out->channels));
            const uint64_t got = drmp3_read_pcm_frames_f32(&mp3, std::min(chunk, max - frames), out->pcm.data() + frames * static_cast<uint64_t>(out->channels));
            frames += got;
            if (got == 0) break;
        }
        out->pcm.resize(frames * static_cast<uint64_t>(out->channels));
        ok = frames > 0;
    }
    drmp3_uninit(&mp3);
    return ok;
}

bool DecodeOgg(const uint8_t *data, uint64_t n, Clip *out) {
    if (n > INT32_MAX) return false;
    int error = 0;
    stb_vorbis *v = stb_vorbis_open_memory(data, static_cast<int>(n), &error, nullptr);
    if (!v) return false;
    const stb_vorbis_info info = stb_vorbis_get_info(v);
    out->channels = info.channels, out->rate = static_cast<int>(info.sample_rate);
    bool ok = out->channels > 0 && out->rate > 0;
    if (ok) {
        const uint64_t max = kMaxSeconds * static_cast<uint64_t>(out->rate);
        const uint64_t chunk = 4096;
        uint64_t frames = 0;
        while (frames < max) {
            out->pcm.resize((frames + chunk) * static_cast<uint64_t>(out->channels));
            const int floats = static_cast<int>(std::min(chunk, max - frames) * static_cast<uint64_t>(out->channels));
            const int got = stb_vorbis_get_samples_float_interleaved(v, out->channels, out->pcm.data() + frames * static_cast<uint64_t>(out->channels), floats);
            if (got <= 0) break;
            frames += static_cast<uint64_t>(got);
        }
        out->pcm.resize(frames * static_cast<uint64_t>(out->channels));
        ok = frames > 0;
    }
    stb_vorbis_close(v);
    return ok;
}

// The file's samples: Ogg by its "OggS" page mark, else MP3 (with or without an ID3 tag in front).
bool Decode(const std::string &path, Clip *out) {
    uint64_t n = 0;
    uint8_t *data = plat_file_read(path.c_str(), &n);
    if (!data) return false;
    const bool ok = n >= 4 && !memcmp(data, "OggS", 4) ? DecodeOgg(data, n, out) : DecodeMp3(data, n, out);
    free(data);
    return ok;
}

// The worker: the newest url asked for, fetched (once: gamebanana.py keeps it in its cache) and decoded, until no newer
// one waits.
int SDLCALL Worker(void *) {
    for (;;) {
        std::string url, exe_dir;
        int gen;
        {
            Guard g;
            if (S.want.empty() || S.decoded || S.failed) {
                S.worker = false;
                return 0;
            }
            url = S.want, exe_dir = S.exe_dir, gen = S.gen;
        }
        std::string path;
        RunScript(exe_dir.c_str(), {"audio", url}, [&](const std::string &line) {
            // audio URL PATH
            const size_t a = line.find('\t'), b = a == std::string::npos ? a : line.find('\t', a + 1);
            if (!line.compare(0, 6, "audio\t") && b != std::string::npos && line.compare(a + 1, b - a - 1, url) == 0) path = line.substr(b + 1);
        });
        Clip clip;
        const bool ok = !path.empty() && Decode(path, &clip);
        Guard g;
        if (gen != S.gen) continue; // asked for another meanwhile: that one next
        if (ok) S.next = std::move(clip), S.decoded = true;
        else S.failed = true;
    }
}

// SDL's audio thread: the next samples, while the page is there.
void SDLCALL Feed(void *, SDL_AudioStream *stream, int additional, int) {
    if (SDL_GetTicks() - S.heartbeat.load() > kHeartbeatMs) {
        S.stale = true;
        return; // nothing queued: the output plays silence
    }
    const Clip &c = S.clip; // not changed while the stream exists (CloseStream destroys it first)
    const uint64_t frames = c.pcm.size() / static_cast<uint64_t>(c.channels);
    const uint64_t pos = S.pos.load();
    const uint64_t frame_bytes = sizeof(float) * static_cast<uint64_t>(c.channels);
    const uint64_t want = (static_cast<uint64_t>(std::max(additional, 0)) + frame_bytes - 1) / frame_bytes;
    const uint64_t n = std::min(want, frames - std::min(pos, frames));
    if (n) SDL_PutAudioStreamData(stream, c.pcm.data() + pos * static_cast<uint64_t>(c.channels), static_cast<int>(n * frame_bytes));
    S.pos = pos + n;
}

void CloseStream() {
    if (S.stream) SDL_DestroyAudioStream(S.stream); // waits for a Feed under way: S.clip may change after it
    S.stream = nullptr;
}

bool OpenStream() {
    CloseStream();
    static bool audio_up = false;
    if (!audio_up) audio_up = SDL_InitSubSystem(SDL_INIT_AUDIO); // counted: the game's own output keeps its reference
    if (!audio_up) return false;
    SDL_AudioSpec spec;
    spec.format = SDL_AUDIO_F32, spec.channels = S.clip.channels, spec.freq = S.clip.rate;
    S.pos = 0, S.stale = false, S.heartbeat = SDL_GetTicks();
    S.stream = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, &spec, Feed, nullptr);
    if (!S.stream) {
        SDL_Log("get mods: no output for the audio preview: %s", SDL_GetError());
        return false;
    }
    S.gain = Gain();
    SDL_SetAudioStreamGain(S.stream, S.gain);
    SDL_ResumeAudioStreamDevice(S.stream);
    return true;
}

} // namespace

void PreviewPlay(const char *exe_dir, const std::string &url) {
    if (url.empty()) return;
    S.heartbeat = SDL_GetTicks();
    if (url == S.url) {
        if (S.state == GbPreview::Paused && S.stream) {
            SDL_ResumeAudioStreamDevice(S.stream);
            S.state = GbPreview::Playing;
        } else if (S.state == GbPreview::Ended) {
            S.state = OpenStream() ? GbPreview::Playing : GbPreview::Failed;
        }
        return; // Loading, Playing, Failed: as it is
    }
    PreviewStop();
    S.url = url, S.state = GbPreview::Loading;
    Guard g;
    S.want = url, S.exe_dir = exe_dir, S.gen++;
    S.decoded = S.failed = false;
    if (!S.worker) {
        S.worker = true;
        SDL_Thread *t = SDL_CreateThread(Worker, "get-mods-audio", nullptr);
        if (t) SDL_DetachThread(t);
        else S.worker = false, S.failed = true;
    }
}

void PreviewPause(bool pause) {
    if (!S.stream) return;
    if (pause && S.state == GbPreview::Playing) {
        SDL_PauseAudioStreamDevice(S.stream);
        S.state = GbPreview::Paused;
    } else if (!pause && S.state == GbPreview::Paused) {
        S.heartbeat = SDL_GetTicks();
        SDL_ResumeAudioStreamDevice(S.stream);
        S.state = GbPreview::Playing;
    }
}

void PreviewStop() {
    CloseStream();
    S.clip = Clip();
    S.url.clear(), S.state = GbPreview::Idle;
    Guard g;
    S.want.clear(), S.gen++;
    S.decoded = S.failed = false;
    S.next = Clip();
}

GbPreview PreviewOf(const std::string &url) { return !url.empty() && url == S.url ? S.state : GbPreview::Idle; }

void PreviewTick() {
    // the page was away (Feed went silent): what played is over; the page asks again for what it wants
    if (S.stale && S.stream) PreviewStop();
    S.heartbeat = SDL_GetTicks();
    if (S.state == GbPreview::Loading) {
        Guard g;
        if (S.decoded) {
            S.clip = std::move(S.next), S.next = Clip(), S.decoded = false;
            S.want.clear();
        } else if (S.failed) {
            S.state = GbPreview::Failed, S.want.clear(), S.failed = false;
            return;
        } else {
            return;
        }
    } else if (S.state != GbPreview::Playing) {
        return;
    }
    if (S.state == GbPreview::Loading) {
        S.state = OpenStream() ? GbPreview::Playing : GbPreview::Failed;
        return;
    }
    const float gain = Gain();
    if (gain != S.gain) SDL_SetAudioStreamGain(S.stream, gain), S.gain = gain;
    // fed to its end and heard to its end: the output is let go, the samples kept for a Play again
    const uint64_t frames = S.clip.channels ? S.clip.pcm.size() / static_cast<uint64_t>(S.clip.channels) : 0;
    if (S.pos.load() >= frames && SDL_GetAudioStreamQueued(S.stream) == 0) {
        CloseStream();
        S.state = GbPreview::Ended;
    }
}

} // namespace gb
} // namespace pages
