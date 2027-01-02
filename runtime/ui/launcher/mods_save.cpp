// A saved game picked or downloaded on the Mods page (mods_save.h). Nothing here knows the archive: import.py said it
// holds a save, and saves.py import takes the same pick, as the Tools page's Import a save does with a folder.
#include <stdio.h>
#include <string.h>

#include "ui/launcher/launcher_players.h"
#include "ui/launcher/launcher_tools.h"
#include "ui/launcher/mods.h"
#include "ui/launcher/mods_save.h"

extern "C" {
#include "core/base/cfg.h"
#include "platform/platform.h"
#include "ui_text.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

static bool g_started;   // the job in tool_state is this pick's, not one of the Tools page before it

int mods_save_step(char *note, size_t cap) {
    const ModsState ms = mods_state();
    if (cap) note[0] = 0;
    if (ms.running || ms.finished >= 0 || strcmp(ms.code, "save")) {
        g_started = false;
        return MODS_SAVE_NONE;
    }
    if (!g_started) {
        snprintf(note, cap, menu_text(UI_MOD_SAVE), launcher_player_name());
        return MODS_SAVE_ASK;
    }
    const ToolState job = tool_state();
    if (job.phase == TOOL_RUNNING) return MODS_SAVE_RUNNING;
    bool bad = false;
    save_import_note(job, launcher_player_name(), note, cap, &bad);
    return bad ? MODS_SAVE_FAILED : MODS_SAVE_DONE;
}

void mods_save_import(const char *exe_dir) {
    char player[PLAT_PATH_MAX * 2], backups[PLAT_PATH_MAX + 16];
    launcher_player_dir(player, sizeof player);
    snprintf(backups, sizeof backups, "%s/backups", cfg_game_dir());
    g_started = save_import_from(mods_pick_path(), exe_dir, player, backups, launcher_player_name()) != 0;
    if (!g_started) rt_log("mods: the save could not be imported: no player folder, no Python or another job running");
}
