# runtime/audio

| File | What it is |
|---|---|
| `audren.c`, `audren.h` | Audio renderer behind the SDK's `nn::audio` client, with Switch 2's `SetVoiceDropParameter`; RequestUpdate keeps voice state/status by input slot, so unused zeroed records do not reset voice 0 (`tests/test_audio_update.py`); with `MKW_RTKIT=1` the render thread runs in real time where Linux grants it (`plat_thread_realtime`) |
| `audren_sf.c` | The client's service objects (`IAudioRendererManager`, `IAudioRenderer`, `IAudioDevice`) made by the host: `nn::audio::CreateAudioRendererManager(bool)`, replaced by name, returns an object whose virtual table is host functions (`HOST_FUNCTION`); no IPC. The ABI of `nn::sf` objects is in its header |
| `audio_tags.c`, `audio_tags.h` | Music, effects and voices told apart by the name of the sound each voice plays (`BGM_`, `Dm_`, `Voice_`, the rest effects), from the stream `.bwav` it was read from or its asset in a `.bars` archive the host's zstd decompressed (`sdk/ov/ov_zstd.c`), for their own volumes (`MKW_MUSIC_VOLUME`, `MKW_EFFECTS_VOLUME`, `MKW_VOICE_VOLUME`, live in the Sound tab; discussion #834); the per-category voice counts on the `MKW_TRACE=audio` level line |
| `audio_mixer.c`, `audio_effects.*`, `audio_reverb.*` | Mixing and effects; `IAudioDevice` with Switch 2's commands 19/20. Diagnostics with `MKW_TRACE=audio` (level, underruns, voices run dry, pauses of voices that were playing) and `MKW_AUDIO_RAW=<path>` (output as stereo float32) |
| `audio_output.c`, `audio_output.h` | The sound device: the ring between the render thread and the SDL3 audio stream, its prefill, underrun line and rate matching, and its reopening after 3 s without asking for sound |
