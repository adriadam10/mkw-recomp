// pages::whats_new: what the start screen's What's new button did, as a page: the notes of a release open on the
// project's web page (the repository of env::repo(), tagged vX for a release, "releases" for the list), the update on offer is
// the update page's. The runtime has no release notes of its own to show.
#include <string>

#include "pages_env.h"
#include "update_hooks.h"
#include "whats_new_view.h"

extern "C" {
extern const char rt_port_version[];
}

namespace pages {

namespace {
WhatsNewView g_view;
}

void whats_new(kit::Ui &ui, const ShellCtx &ctx, PageRect r) {
    WhatsNewView &v = g_view;
    v.version = rt_port_version;
    v.u = update_state();

    const WhatsNewOut out = whats_new_view(ui, v, r);

    const std::string base = "https://github.com/" + env::repo() + "/releases";
    if (out.notes_running) env::open_url(base + "/tag/v" + v.version);
    if (out.notes_offered) env::open_url(base + "/tag/" + v.u.tag);
    if (out.all) env::open_url(base);
    if (out.update) ctx.open(ctx.self, "update");
}

}  // namespace pages
