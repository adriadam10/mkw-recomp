#include "ui/launcher/launcher_fullscreen.h"

extern "C" {
#include "cfg.h"
}

bool launcher_opens_fullscreen(bool held) {
    return !held && (cfg_steam_console() || cfg_bool("MKW_LAUNCHER_FULLSCREEN"));
}

void launcher_keep_fullscreen(bool on) {
    if (cfg_steam_console() || on == (cfg_bool("MKW_LAUNCHER_FULLSCREEN") != 0)) return;
    cfg_set("MKW_LAUNCHER_FULLSCREEN", on ? "1" : "0");
    cfg_save();
}
