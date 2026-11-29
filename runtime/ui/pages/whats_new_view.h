// The "whats_new" page's drawing (whats_new_view.cpp): the version in use, the update on offer, and the release notes,
// which the runtime keeps on the project's web page (the start screen's What's new button opened it too). It reads a
// snapshot the glue (whats_new.cpp) refreshes every frame and answers with what the player asked for; it calls nothing
// of the runtime, so a test can fill the snapshot and rasterise it.
#ifndef MKW_UI_WHATS_NEW_VIEW_H
#define MKW_UI_WHATS_NEW_VIEW_H

#include <string>

#include "pages.h"
#include "ui/launcher/launcher_update.h"

namespace pages {

struct WhatsNewView {
    std::string version;   // the version in use
    UpdateState u = {};
};

struct WhatsNewOut {
    bool notes_running = false;   // the notes of the version in use
    bool notes_offered = false;   // the notes of the release on offer
    bool all = false;             // every release
    bool update = false;          // the update page
};

WhatsNewOut whats_new_view(kit::Ui &ui, WhatsNewView &v, const PageRect &r);

}  // namespace pages

#endif
