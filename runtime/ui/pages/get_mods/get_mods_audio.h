// The Get Mods page's audio preview of a GameBanana sound (get_mods_audio.cpp): a sound has no pictures, only an audio
// file to hear before installing it (MP3 or Ogg Vorbis, the two formats GameBanana takes for it). The file is fetched
// by tools/mod/gamebanana.py (`audio URL`, into <game>/mods/.gamebanana/audio), decoded on a thread of ours and played
// on the default output, apart from the game's mixer: one preview at a time. Nothing here draws or knows the page.
// Threads: every call is the UI thread's.
#pragma once

#include <string>

#include "get_mods_parse.h"

namespace pages {
namespace gb {

// url's preview from the start, or on from its pause; another url's stops first.
void PreviewPlay(const char *exe_dir, const std::string &url);
void PreviewPause(bool pause);
void PreviewStop();
// What url's preview does (Idle when another url is the current one).
GbPreview PreviewOf(const std::string &url);
// Every frame the page is on screen: starts the output once the samples are decoded, follows the player's volume and
// the preview's end. Without it for 300 ms (the page left: another page, the game started) the preview falls silent
// and is stopped at the next call.
void PreviewTick();

} // namespace gb
} // namespace pages
