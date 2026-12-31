// mkw-recomp plugin extension "presence", version 1: a plugin that shows a Discord status of its own (a richer one, an
// online mod's) asks the runtime's to step aside, so the two do not take turns on the same profile. A plugin includes
// this header (it brings mkw_plugin.h) and links against nothing of mkw-recomp.
//
// How a plugin gets the table: mkw_presence_get(api) from mkw_plugin_init or later, which asks
// MkwPluginApi.extension("presence", 1). A named extension and not a new MKW_PLUGIN_API_VERSION, as "ui" (mkw_ui.h).
// NULL on a runtime without it: the plugin's own status then shares the profile with the runtime's while the player
// has MKW_DISCORD on.
//
// Why not settings_set("MKW_DISCORD", "0"): that writes the player's mkw.ini, and the runtime's status would stay off
// after the mod is gone. A hold changes nothing the player set and ends with the process.
//
// Growing: the table carries its size and only grows at its end.
#ifndef MKW_PRESENCE_H
#define MKW_PRESENCE_H

#include "mkw_plugin.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MKW_PRESENCE_EXT_NAME "presence"
#define MKW_PRESENCE_VERSION 1

typedef struct MkwPresenceApi {
    uint32_t size;   // sizeof at its version; only grows at the end
    // The runtime's own Discord status (Settings > General, MKW_DISCORD) steps aside while any plugin holds it: within
    // about a second it clears its activity and closes its connection to Discord, and it comes back, as MKW_DISCORD
    // then says, once every plugin let go. The player's MKW_DISCORD setting is never changed. hold 1 holds, 0 lets go
    // (twice is the same as once, per plugin: one plugin cannot let go of another's hold). Returns how many plugins
    // hold it now. A plugin that declines in mkw_plugin_init lets go with it. Any thread, from mkw_plugin_init on; it
    // does not wait.
    int (*step_aside)(int hold);
} MkwPresenceApi;

// The table from the plugin API's, NULL on a runtime without the extension (its table ends before extension) or
// without this version of it.
static inline const MkwPresenceApi *mkw_presence_get(const MkwPluginApi *api) {
    if (!api || api->size < offsetof(MkwPluginApi, extension) + sizeof api->extension || !api->extension) return NULL;
    return (const MkwPresenceApi *)api->extension(MKW_PRESENCE_EXT_NAME, MKW_PRESENCE_VERSION);
}

#ifdef __cplusplus
}
#endif

#endif
