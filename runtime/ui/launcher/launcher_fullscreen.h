// The start screen's own fullscreen, kept between starts and shared by the classic launcher and the native shell.
#pragma once

// Whether the start screen's window opens fullscreen. HELD: a window an agent or a test opens (in the background, or
// for a screenshot), which never covers the screen because of what the player chose.
bool launcher_opens_fullscreen(bool held);
// The player changed it (F11 or the dock's button): the next start opens like this. Not from Steam's Big Picture or
// Gaming Mode, which always open it fullscreen: leaving it there says nothing about the desktop.
void launcher_keep_fullscreen(bool on);
