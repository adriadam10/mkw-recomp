// The Tools page's shortcuts (launcher_shortcuts.cpp), for both start screens: the desktop shortcut and Add to Steam
// with its library images. The UI thread only.
#pragma once
#include <SDL3/SDL.h>
#include <stddef.h>

#include "ui/launcher/launcher_tools.h"

// The program the shortcuts start: the AppImage on Linux (its AppRun's copy of mkw needs the AppImage's libraries).
bool shortcut_target(char *exe, size_t cap);
// The desktop shortcut to it, the system's own kind (platform.h plat_desktop_shortcut); note: the result in the menu
// language, left alone when the program's path is unknown.
void shortcut_desktop(const char *exe_dir, char *note, size_t cap);

// Add to Steam: tools/prepare/steam.py adds this program as a non-Steam game, with its library images, so Big Picture
// and Gaming Mode (Bazzite, a Steam Deck) start it. Asked here; steam_add_tick does it.
void steam_add(void);
// Every frame, outside an ImGui frame: after steam_add, draws the images with ren into <game>/steam-art and starts the
// job (TOOL_JOB_STEAM). MKW_LAUNCHER_STEAM_ART=1 (test): on the second frame, as if the button had been pressed.
void steam_add_tick(SDL_Renderer *ren, const char *exe_dir);
// The job's result in words ("" while it has none): added, or why it failed (*failed).
void steam_add_note(const ToolState &job, char *note, size_t cap, bool *failed);
