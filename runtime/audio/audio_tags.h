// Which sound a voice plays, from the RomFS file its samples were read from: music (BGM_*), character voices
// (Voice_*) or effects (the rest), so music, effects and voices each get their own volume (discussion #834).
#pragma once
#include <stddef.h>
#include <stdint.h>

enum { AUDIO_CAT_UNTAGGED, AUDIO_CAT_MUSIC, AUDIO_CAT_EFFECTS, AUDIO_CAT_VOICES, AUDIO_CAT_COUNT };

// The category of a sound's name (n bytes, no terminator needed): BGM_* and Dm_* (the movies) music, Voice_* voices,
// anything else effects.
int audio_cat_of_name(const char *name, size_t n);
// The category of a RomFS path: a Sound/Resource/Stream/<name>.bwav by its name; any other file AUDIO_CAT_UNTAGGED.
int audio_cat_of_path(const char *path);
// A decompressed BARS archive at p (n bytes, the game's memory): each of its BWAVs tagged by its asset's name. Returns
// how many assets it tagged, 0 if p is not a well-formed BARS.
int audio_tag_bars(const uint8_t *p, uint64_t n);
// A file the game decompressed to p (sdk/ov/ov_zstd.c, the host's zstd): its range loses older tags, and a BARS
// archive (Sound/Resource/*.bars.zs) has its BWAVs tagged.
void audio_tag_decoded(const uint8_t *p, uint64_t n);
// The game's memcpy (sdk: ov_memcpy) of n bytes: dst takes src's category, or loses its own when src has none.
void audio_tag_copy(uintptr_t dst, uintptr_t src, uint64_t n);
// How many copies carried category cat so far (the MKW_TRACE=audio line).
uint64_t audio_tag_copies(int cat);
// A RomFS read of n bytes to addr from a file of category cat (fs: romfs_read): the range takes cat, and a read of any
// other file there (cat AUDIO_CAT_UNTAGGED) clears what it overwrites, as the game reuses its heap.
void audio_tag_write(uintptr_t addr, uint64_t n, int cat);
// The category of the bytes at addr (a wave buffer's address), AUDIO_CAT_UNTAGGED if no sound file was read there.
int audio_tag_at(uintptr_t addr);
// How many tagged ranges there are (the MKW_TRACE=audio line).
int audio_tag_count(void);
// Monotonic counter incremented whenever the tag table changes; voices re-query their buffer's tag when it moves.
uint64_t audio_tag_gen(void);
// The player's volume for a category, 0..2: MKW_MUSIC_VOLUME, MKW_EFFECTS_VOLUME, MKW_VOICE_VOLUME (untagged sounds
// follow the effects'). Live: read again when cfg_version changes. Render thread only.
float audio_cat_gain(int cat);
int audio_cat_boosted(void);   // a category is over 100 %: the mixer limits its peaks (audio_mixer.c output_ceiling)
