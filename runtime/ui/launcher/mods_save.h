// A saved game on the Mods page: GameBanana lists some beside the mods, and their archive has no romfs/ but the save's
// folder, which import.py answers with "error save". Both Mods pages (ui/launcher/launcher.cpp, ui/pages/mods) then ask
// whether to put it in place of the player's save, backed up first (#1537).
#pragma once

#include <stddef.h>

enum { MODS_SAVE_NONE, MODS_SAVE_ASK, MODS_SAVE_RUNNING, MODS_SAVE_DONE, MODS_SAVE_FAILED };

// Where the pick is, asked every frame on the UI thread; note: the question, or the result, in the menu language.
int mods_save_step(char *note, size_t cap);
// The player said yes: saves.py import of the pick, for the player the next start plays.
void mods_save_import(const char *exe_dir);
