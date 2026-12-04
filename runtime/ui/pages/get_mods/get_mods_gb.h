// The Get Mods page's network side (get_mods_gb.cpp): tools/mod/gamebanana.py in the package's Python, one child process
// at a time (a list, a mod's page, a download), its tab-separated lines read by a thread of ours and applied by
// get_mods_parse.cpp, and the preview pictures: a second child process fetches them into the player's cache, and they
// are decoded here and handed to the shell's texture service (shell_textures.h). Nothing here draws or knows the page.
// Same script, same cache (<game>/mods/.gamebanana) and the same download folder (<game>/mods/.downloads) as the classic
// Get Mods tab (ui/launcher/mods_browse.cpp), which keeps its own copy of this logic in one file with its drawing.
// Threads: every call is the UI thread's; the readers' threads only fill their results under a lock.
#pragma once

#include <functional>
#include <string>
#include <vector>

#include "get_mods_parse.h"
#include "imgui.h"

namespace pages {
namespace gb {

// The setup's tools are there (the script runs in their Python).
bool Available(const char *exe_dir);

// The list of mods and sounds as one (sounds: the sounds alone; a query: a search; else the whole list in an order), at
// once Loading; a later call replaces it.
void Browse(const char *exe_dir, const std::string &query, GbSort sort, int page, bool sounds);
GbListing Listing();

// A mod's or a sound's page: asked for (at once Loading); kept for the next ones, apart for each section.
void Open(const char *exe_dir, GbKind kind, int mod);
GbDetail Detail(GbKind kind, int mod);

// A download into <game>/mods/.downloads, one at a time.
struct Download {
    enum State : uint8_t { Idle, Running, Finished, Failed } state = Idle;
    long long done = 0, size = 0;
    std::string path, error, file;
};
void StartDownload(const char *exe_dir, GbKind kind, int mod, int file, const std::string &file_name);
Download CurrentDownload();
void CancelDownload();
void ClearDownload();

// gamebanana.py once with these arguments (after its --cache), each line of its stdout to on_line, then its exit code;
// -1 when it cannot start. It blocks: for a thread of the caller's (the audio preview's, get_mods_audio.cpp).
int RunScript(const char *exe_dir, const std::vector<std::string> &args, const std::function<void(const std::string &)> &on_line);

// A preview picture's texture: 0 until decoded and uploaded; w, h its size. blur: decoded as a dozen pixels, drawn
// large, so the sharp picture is never in memory. Asked for on the first call.
ImTextureID Picture(const std::string &url, bool blur, float *w, float *h);
// A picture already on the disk (a mod's own, from its .gamebanana folder), by the same service: 0 until decoded.
ImTextureID LocalPicture(const std::string &path, float *w, float *h);
// Every frame of the page: decodes what came, starts the fetch of what is wanted, lets go of what is not shown.
void PicturesTick(const char *exe_dir);
// The page left: the textures go, the files stay in the cache.
void PicturesDrop();

} // namespace gb
} // namespace pages
