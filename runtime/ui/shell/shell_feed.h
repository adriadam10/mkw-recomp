// What the UI registry sends up to whichever host is drawing (shell_feed.cpp): the mods' toasts as the kit's cards
// and one notice for a mod whose callback faulted. The start screen's view (shell_view.cpp) and the in-game overlay
// (ui/overlay) both call it once a frame; the pages a mod asks to open are each host's own to route.
#pragma once

#include <cstdint>

#include "kit.h"

namespace shell {

// The registry's toasts become cards of ui's stack and leave the registry; a faulted mod's notice is logged (as
// "<tag>: mod <name>: ...") and shown once, under the mod's name. *seen: the registry's version when the toasts were
// last taken (start it at 0).
void FeedToasts(kit::Ui &ui, uint32_t *seen, const char *tag);

} // namespace shell
