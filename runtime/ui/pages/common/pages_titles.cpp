// pages::title: the header title of every page id of pages.h, translated, for the shell. A mod's own page
// ("mod:<folder>/<page>") has none here: NULL, so the shell uses the title the mod registered; so does an unknown id.
#include <stdio.h>
#include <string.h>

#include "pages.h"

extern "C" {
#include "ui_text.h"
}

namespace pages {

namespace {

// id is the page, or "<page>/<rest>": the part before the first '/'.
bool is(const char *id, const char *page) {
    const size_t n = strlen(page);
    return !strncmp(id, page, n) && (id[n] == 0 || id[n] == '/');
}

}  // namespace

const char *title(const char *page_id) {
    if (!page_id || !strncmp(page_id, "mod:", 4)) return nullptr;
    if (is(page_id, "home")) return "Mario Kart World";   // the game's name, as the start screen's main page shows it
    if (is(page_id, "settings")) return menu_text(UI_LAUNCH_SETTINGS);
    if (is(page_id, "hdrumble")) {
        const char *slash = strchr(page_id, '/');
        if (slash && !strcmp(slash + 1, "advanced")) {
            static char adv_title[192];
            snprintf(adv_title, sizeof adv_title, "%s \xE2\x80\xBA %s",
                     menu_text(UI_MENU_HD_RUMBLE), menu_text(UI_MENU_HD_ADVANCED));
            return adv_title;
        }
        return menu_text(UI_MENU_HD_RUMBLE);
    }
    if (is(page_id, "mods")) return menu_text(UI_LAUNCH_MODS);
    if (is(page_id, "get_mods")) return menu_text(UI_HOME_GET_MODS);
    if (is(page_id, "setup")) return menu_text(UI_LAUNCH_FILES);
    if (is(page_id, "update")) return menu_text(UI_TOOLS_UPDATES);
    if (is(page_id, "profiles")) return menu_text(UI_LAUNCH_PLAYERS);
    if (is(page_id, "whats_new")) return menu_text(UI_LAUNCH_WHATS_NEW);
    if (is(page_id, "about")) return menu_text(UI_PAGE_ABOUT);
    if (is(page_id, "tools")) return menu_text(UI_LAUNCH_TOOLS);
    return nullptr;
}

}  // namespace pages
