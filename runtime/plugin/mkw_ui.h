// mkw-recomp plugin extension "ui", version 1: a mod's pages, tabs, home-screen items and toasts, drawn by the runtime
// in its own look. A plugin includes this header instead of mkw_plugin.h (it brings it along) and links against
// nothing of mkw-recomp.
//
// How a plugin gets the table (MkwUiApi):
//   - in the game: mkw_ui_get(api) from mkw_plugin_init or later, which asks MkwPluginApi.extension("ui", 1). A named
//     extension and not a new MKW_PLUGIN_API_VERSION, so this surface does not depend on the API's number;
//   - in both processes: the optional export mkw_ui_init below. The start screen is its own process, before any game:
//     mkw_plugin_init is not called there and no game entry exists, which is why the export gets MkwUiApi and not
//     MkwPluginApi (most of that table could only be NULL there). The start screen loads the library of a mod the
//     player has enabled only when its file exports mkw_ui_init; in the game it is called after mkw_plugin_init
//     returned 0, with the same table extension("ui", 1) gives.
//
// Declarative: the plugin registers pages, tabs and items by id, and each page has a build callback that only appends
// descriptors (rows, buttons, lists, cards, text, images, a canvas) through MkwUiBuilder. The runtime lays them out
// and draws them with its theme, focus, controller, touch and DPI handling; no UI library object crosses the boundary.
// What the player did comes back by id in the next build: a row function returns 1 and updates the value it was
// given, was_activated(id) says a button was pressed. One frame later than an immediate-mode widget would say it,
// and for that: nothing of the plugin runs while the runtime draws, a build that faults leaves nothing half open, and
// the plugin needs no callback per widget whose user pointer could outlive what it points to.
//
// Threads: every MkwUiApi entry may be called from any thread, at any time after the table was handed out; the
// runtime copies every string before the call returns. build, a canvas's draw and activate run on the runtime's UI
// thread (the start screen's, the present thread in the game): they must not wait, and they run no guest code.
//
// Faults: every callback of a plugin runs guarded (platform.h plat_guard_run). An access violation, an illegal
// instruction or a division by zero inside one ends that callback, removes everything the plugin registered, refuses
// what it registers afterwards until the next start, tells the player once and calls on_fault's callback. Not covered,
// as for an overlay drawing (mkw_plugin.h overlay_on_fault): a stack overflow, a wait that never ends, a C++ exception
// that leaves the callback, memory spoiled before the fault, and the plugin's own threads.
//
// Text is UTF-8, translated by the plugin (MkwUiApi.language); i18n(ctx, key) gives the runtime's own text for a key
// of its catalog ("back", "ok"...) where a plugin wants the exact wording of the runtime. Sizes (spacer, image,
// canvas) are in units of a picture 1080 lines high: the runtime scales them (MkwUiBuilder.scale).
//
// Limits (a call past one is refused and logged, never fatal): ids 1 to 63 of letters, digits and . _ - : /; a
// title 127 bytes, a subtitle or toast text 255, a builder string 1023 (longer text is cut at a character). Per
// plugin 16 pages, 48 sidebar entries, 4 tabs, 8 home items, 4 toasts shown at once (a fifth replaces the oldest).
// Per build 512 descriptors and 64 KiB of text, 64 choices in a row, 4 actions in a list item, 8 canvases; a canvas
// 32768 vertices, 98304 indices and 256 commands per frame.
#ifndef MKW_UI_H
#define MKW_UI_H

#include "mkw_plugin.h"

#ifdef __cplusplus
extern "C" {
#endif

#define MKW_UI_EXT_NAME "ui"
#define MKW_UI_VERSION 1

enum { MKW_UI_HOST_LAUNCHER = 1, MKW_UI_HOST_GAME = 2 };   // MkwUiApi.host: the start screen's process, the game's

enum {   // what a registration is: MkwUiApi.remove's kind
    MKW_UI_ANY,         // remove: whatever has the id
    MKW_UI_PAGE,
    MKW_UI_NAV_ITEM,    // id "page/entry" for remove
    MKW_UI_TAB,
    MKW_UI_HOME_ITEM,
    MKW_UI_TOAST,
};

enum { MKW_UI_TONE_NORMAL, MKW_UI_TONE_DIM, MKW_UI_TONE_INFO, MKW_UI_TONE_OK, MKW_UI_TONE_WARN, MKW_UI_TONE_ERROR };

enum {   // flags of a registration
    MKW_UI_DISABLED = 1,   // shown greyed out, not activated
    MKW_UI_BUSY = 2,       // shown with the runtime's spinner
    MKW_UI_HIDDEN = 4,     // registered but not shown: cheaper to flip than remove and register again
};

enum { MKW_UI_ICON_NONE, MKW_UI_ICON_NAMED, MKW_UI_ICON_TEXTURE };
typedef struct MkwUiIcon {
    uint32_t kind;        // MKW_UI_ICON_*
    uint32_t texture;     // TEXTURE: texture_create's handle, drawn square
    const char *name;     // NAMED: an icon of the runtime's set ("people", "gear"...); unknown names draw no icon
} MkwUiIcon;

enum { MKW_UI_BADGE_NONE = 0, MKW_UI_BADGE_DOT = -1 };   // a badge: a count above 0, a dot, or none

struct MkwUiBuilder;
typedef void (*MkwUiBuildFn)(const struct MkwUiBuilder *b, void *user);

// ---- registrations. Each starts with size (sizeof of the plugin's struct: the runtime reads what is below it) and is
// set again with the same id to change it (a badge's count, a title, HIDDEN): the runtime keeps a copy.

enum {
    MKW_UI_LAYOUT_CONTENT = 1,           // one scrolling column: build's descriptors
    MKW_UI_LAYOUT_SIDEBAR_CONTENT = 2,   // [sidebar | content]: the page's nav items on the left, the selected one's
                                         // descriptors on the right; build may be NULL
};
// A page: the mod's Options page (the runtime opens the plugin's page with the id "options" from Mods > the mod >
// Options), a tab's content, or a page another one opens (MkwUiApi.open).
typedef struct MkwUiPage {
    uint32_t size, layout;      // MKW_UI_LAYOUT_*
    const char *id, *title;
    MkwUiBuildFn build;         // CONTENT: the page. SIDEBAR_CONTENT: optional, drawn above the selected entry's
    void *user;
    uint32_t flags, pad;        // MKW_UI_*
} MkwUiPage;

// An entry of a SIDEBAR_CONTENT page's sidebar, with the content shown while it is selected. The page must exist.
typedef struct MkwUiNavItem {
    uint32_t size, flags;       // MKW_UI_*
    const char *page;           // the page's id
    const char *id, *label;     // id: unique in its page
    MkwUiIcon icon;
    int32_t badge, order;       // order: ascending among the page's entries; equal ones in registration order
    MkwUiBuildFn build;
    void *user;
} MkwUiNavItem;

enum { MKW_UI_TAB_OVERLAY = 1 };   // MkwUiTab.where: the in-game overlay's tab row (0 means the same)
// A tab ("Online"). Its content is a page of the plugin's (page) or, with page NULL, build's descriptors in a
// CONTENT layout.
typedef struct MkwUiTab {
    uint32_t size, where;       // MKW_UI_TAB_*
    const char *id, *title;
    MkwUiIcon icon;
    int32_t badge, order;       // order: among the mods' tabs; the runtime's own tabs keep their places
    uint32_t flags, pad;
    const char *page;
    MkwUiBuildFn build;
    void *user;
} MkwUiTab;

enum { MKW_UI_HOME_DOCK = 1, MKW_UI_HOME_CARD = 2, MKW_UI_HOME_SIDEBAR = 3 };
// Something on the home screen: an icon in the dock, a card, or an entry of the side panel ("Friends" with a count).
// Activated, the runtime opens page (a page of the plugin's) when it is set, then calls activate when it is set.
typedef struct MkwUiHomeItem {
    uint32_t size, kind;        // MKW_UI_HOME_*
    const char *id, *title, *subtitle;
    MkwUiIcon icon;
    int32_t badge, order;
    uint32_t flags, tone;       // MKW_UI_*; MKW_UI_TONE_* of the badge and the subtitle
    const char *page;
    void (*activate)(void *user);
    void *user;
} MkwUiHomeItem;

// A toast. One with the id of a toast still shown replaces it in place (a download's progress, an item that changed);
// id NULL: every call is a new toast. The runtime removes it after seconds (0: its default).
typedef struct MkwUiToast {
    uint32_t size, tone;        // MKW_UI_TONE_*
    const char *id, *title, *text;
    MkwUiIcon icon;
    float seconds;
    uint32_t pad;
    const char *page;           // activated: as a home item
    void (*activate)(void *user);
    void *user;
} MkwUiToast;

// ---- a canvas: a box of a page the plugin fills with its own triangles (a camera picture, a chart), for what the
// descriptors cannot say. draw runs each frame the box is on screen, guarded as every callback.
typedef struct MkwUiCanvas {
    uint32_t size;
    float width, height;    // the box, in pixels; the origin is its top left
    float scale;            // the runtime's UI scale: 1 at 1080 lines
    float dt;               // seconds since this canvas's last frame, 0.0001 to 0.1
    // Draws the lists in order (MkwOverlay.triangles's layout and rules: the runtime copies them before it returns, a
    // command that reaches outside its list or names no texture of the plugin's is left out). Coordinates are the
    // box's; nothing is drawn outside it whatever a command's clip says.
    void (*triangles)(const struct MkwUiCanvas *c, const MkwDrawList *lists, int n);
} MkwUiCanvas;
typedef void (*MkwUiDrawFn)(const MkwUiCanvas *c, void *user);

enum { MKW_UI_BUTTON_NORMAL, MKW_UI_BUTTON_PRIMARY, MKW_UI_BUTTON_DANGER };   // button's style

// ---- the builder: what build gets. Valid during that call only, on its thread; every entry takes b back. The calls
// are the page top to bottom. An id names a descriptor for the player's input: unique within one build (list items
// too), stable between builds. A row function returns 1 in the build after the player changed its row and has then
// written the new value where the plugin's current one was; the plugin stores it (MkwUiApi.setting_set) or acts on it.
typedef struct MkwUiBuilder {
    uint32_t size;          // sizeof(MkwUiBuilder) of the runtime: an entry is there when its offset is below size
    uint32_t host;          // MKW_UI_HOST_*
    float scale;            // the UI scale: 1 at 1080 lines (the runtime applies it; here for a canvas's textures)
    int32_t opened;         // 1 in the first build after the page, tab or entry came on screen, else 0
    const char *language;       // the menu language now ("en", "pt-BR"...)
    const char *profile_name;   // the player now (the start screen's Profiles page may change it between builds)

    // -- text and layout
    void (*section)(const struct MkwUiBuilder *b, const char *title);            // a group heading
    void (*text)(const struct MkwUiBuilder *b, uint32_t tone, const char *text); // a paragraph, wrapped; '\n' breaks
    void (*busy)(const struct MkwUiBuilder *b, const char *text);                // the runtime's spinner and text
    void (*spacer)(const struct MkwUiBuilder *b, float height);
    void (*image)(const struct MkwUiBuilder *b, uint32_t texture, float width, float height);
    // on != 0: what follows is greyed out and inert, until disabled(b, 0) or the build's end. Not nested.
    void (*disabled)(const struct MkwUiBuilder *b, int on);

    // -- rows: label left, value right, desc (may be NULL) in the description pane
    int (*row_toggle)(const struct MkwUiBuilder *b, const char *id, const char *label, const char *desc, int *on);
    // One of n names (1 to 64); *current its index (out of range: none shown).
    int (*row_choice)(const struct MkwUiBuilder *b, const char *id, const char *label, const char *desc,
                      const char *const *names, int n, int *current);
    // *value in lo..hi by step, shown with fmt (printf with one double conversion, "%.0f %%"; NULL: "%g").
    int (*row_range)(const struct MkwUiBuilder *b, const char *id, const char *label, const char *desc, double lo,
                     double hi, double step, const char *fmt, double *value);
    // A one-line text: buf (cap bytes with the NUL, at most 256) holds the current text and gets the player's when
    // they leave the field. flags: MKW_INPUT_PASSWORD, MKW_INPUT_DIGITS. hint shows while it is empty.
    int (*row_text)(const struct MkwUiBuilder *b, const char *id, const char *label, const char *hint, char *buf,
                    int cap, uint32_t flags);
    // A row that does something: value (may be NULL) is shown at its right ("Signed in as ..."). 1: pressed.
    int (*row_action)(const struct MkwUiBuilder *b, const char *id, const char *label, const char *value,
                      const char *desc);

    // -- other widgets
    int (*button)(const struct MkwUiBuilder *b, const char *id, const char *label, uint32_t style);   // 1: pressed
    // A card: title, text, an icon (may be NULL), coloured by tone. 1: pressed.
    int (*card)(const struct MkwUiBuilder *b, const char *id, const char *title, const char *text,
                const MkwUiIcon *icon, uint32_t tone);
    // A list (friends, servers, races): list_item calls between the two. empty_text shows when there is none.
    // list_item returns 0, 1 when the item itself was pressed, 2 + i when its action i (0 to 3) was. Not nested.
    void (*list_begin)(const struct MkwUiBuilder *b, const char *id, const char *empty_text);
    int (*list_item)(const struct MkwUiBuilder *b, const char *id, const char *title, const char *detail,
                     const MkwUiIcon *icon, int32_t badge, const char *const *actions, int n_actions);
    void (*list_end)(const struct MkwUiBuilder *b);
    // The box of MkwUiCanvas above, width x height units (width 0: the page's width).
    void (*canvas)(const struct MkwUiBuilder *b, const char *id, float width, float height, MkwUiDrawFn draw,
                   void *user);
    // 1 when the descriptor with this id was pressed since the last build (what button and row_action return).
    int (*was_activated)(const struct MkwUiBuilder *b, const char *id);
} MkwUiBuilder;

// ---- the table. Every entry takes ctx back: the plugin it is, so the runtime needs no table per plugin.
typedef struct MkwUiApi {
    uint32_t size;          // sizeof(MkwUiApi) of the runtime: an entry is there when its offset is below size
    uint32_t version;       // MKW_UI_VERSION of the runtime
    uint32_t host;          // MKW_UI_HOST_*
    uint32_t pad;
    void *ctx;
    const char *port_version, *mod_dir, *mod_name;   // as MkwPluginApi's
    // The menu language and the player at the time the table was handed out; a build gets the current ones.
    const char *language, *profile_name;

    void (*log)(void *ctx, const char *fmt, ...);   // the process's log (mkw.log, launcher.log), prefixed with the mod
    // This mod's settings for the player playing (the next start's player, in the start screen): the same file as
    // MkwPluginApi.setting_get / setting_set, so what a page stores in the start screen the plugin reads in the game.
    int (*setting_get)(void *ctx, const char *key, char *out, size_t cap);
    int (*setting_set)(void *ctx, const char *key, const char *value);
    // The runtime's text for key in the menu language, NULL when it has none: the runtime's until the language
    // changes, so pass it on at once.
    const char *(*i18n)(void *ctx, const char *key);

    // Each registers or, with an id already there, updates; 1 done, 0 refused (logged with the reason).
    int (*page)(void *ctx, const MkwUiPage *page);
    int (*nav_item)(void *ctx, const MkwUiNavItem *item);
    int (*tab)(void *ctx, const MkwUiTab *tab);
    int (*home_item)(void *ctx, const MkwUiHomeItem *item);
    int (*toast)(void *ctx, const MkwUiToast *toast);
    // Takes away what this plugin registered with the id (kind MKW_UI_*; a page's sidebar entries go with it, one
    // entry is "page/entry"). Returns how many registrations went. A callback of one that went is not called again
    // once remove returned, except one already running.
    int (*remove)(void *ctx, uint32_t kind, const char *id);
    // A thread of the plugin's changed what a build would say: build again soon (the runtime builds a shown page
    // every frame it draws; this wakes one that waits for input).
    void (*invalidate)(void *ctx);
    // Shows a page of the plugin's over the current one (page_id NULL: back to the one before). 1 asked.
    int (*open)(void *ctx, const char *page_id);

    // Images for MkwUiIcon, MkwUiBuilder.image and a canvas's commands, as MkwPluginApi.texture_create (RGBA8,
    // straight alpha, copied; 0 when refused). In the game these are that table's textures.
    uint32_t (*texture_create)(void *ctx, int width, int height, const uint8_t *rgba, int row_bytes, int flags);
    int (*texture_update)(void *ctx, uint32_t texture, const uint8_t *rgba, int row_bytes);
    void (*texture_destroy)(void *ctx, uint32_t texture);

    // cb(user) once, on the UI thread, after a fault in a callback removed the plugin's registrations (cb NULL:
    // nothing is told).
    void (*on_fault)(void *ctx, void (*cb)(void *user), void *user);
    // cb(user) when this host is done with the plugin's UI: the start screen ends (Play or Quit; on Windows its
    // process then waits for the game's with the library still loaded, so stop your threads here), the player
    // disabled the mod on the Mods page, or the game ends. Registrations are gone when it returns. In the start screen
    // mkw_ui_init is called again if the player enables the mod again.
    void (*on_close)(void *ctx, void (*cb)(void *user), void *user);
} MkwUiApi;

// The export, optional: MKW_PLUGIN_EXPORT int mkw_ui_init(const MkwUiApi *ui, uint32_t ui_version, const char **message).
// ui_version is the runtime's MKW_UI_VERSION (ui->version); ui stays valid until the process ends. Return 0 to go on;
// anything else declines (logged with message): the plugin's UI is left out, the plugin itself goes on.
typedef int (*MkwUiInit)(const MkwUiApi *ui, uint32_t ui_version, const char **message);

// In the game: the table from the plugin API's, NULL on a runtime without the extension (its table ends before
// extension) or without this version of it.
static inline const MkwUiApi *mkw_ui_get(const MkwPluginApi *api) {
    if (!api || api->size < offsetof(MkwPluginApi, extension) + sizeof api->extension || !api->extension) return NULL;
    return (const MkwUiApi *)api->extension(MKW_UI_EXT_NAME, MKW_UI_VERSION);
}

#ifdef __cplusplus
}
#endif

#endif
