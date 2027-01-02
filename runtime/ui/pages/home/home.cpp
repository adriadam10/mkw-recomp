// The native start screen's home ("home"), a starting grid: the player, the update on offer and the mods' cards and side
// entries at the top; Play's panel over the left half with the chequered flag at its edge; Mods, Get Mods, Settings and Game files
// as leaning panels beside it; under them the state line and the small buttons (the mods' icons, What's new, Tools, Fullscreen,
// Quit); and the mods' shortcuts in the hint bar (a mod's Y or X). Only the focused one is filled in the accent. Everything a
// mod shows here comes from the UI registry (plugin/mkw_ui.h home items): nothing about any mod or any online service is
// written in this file.
// What it offers and the mods' items follow MKWMP's launcher (github.com/anarqz/mkwmp, launcher/src/Mkwmp.App/ViewModels/
// HomeViewModel.cs, commit 77bbef6), released under MIT in this repo by its author; the layout is ours.
#include <algorithm>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "kit.h"
#include "pages.h"
#include "player_picture.h"
#include "registry.h"
#include "shell.h"
#include "shell_modpage.h"
#include "shell_view.h"
#include "ui/launcher/launcher_lastrun.h"
#include "ui/launcher/launcher_players.h"
#include "ui/launcher/launcher_setup.h"
#include "ui/launcher/launcher_update.h"
#include "ui/launcher/mods.h"

extern "C" {
#include "benchmark.h"
#include "cfg.h"
#include "gamelib.h"
#include "platform/platform.h"
#include "ui_text.h"
extern const char rt_port_version[];
}

namespace {

using kit::Weight;

std::string Fmt(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
std::string Fmt(const char *fmt, ...) {
    char out[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(out, sizeof out, fmt, ap);
    va_end(ap);
    return out;
}

// The game version the last setup installed ("" unknown): the record's compile key is "<build id> <version> ...".
// Read when the home comes on top, not every frame.
std::string SetupGameVersion() {
    char path[PLAT_PATH_MAX * 3];
    snprintf(path, sizeof path, "%s/setup-state.json", cfg_game_dir());
    uint64_t size = 0;
    uint8_t *data = plat_file_read(path, &size);
    if (!data) return "";
    const std::string text(reinterpret_cast<const char *>(data), static_cast<size_t>(std::min<uint64_t>(size, 16383)));
    free(data);
    const size_t at = text.find("\"compile\": \"");
    char version[32] = "";
    if (at != std::string::npos) sscanf(text.c_str() + at + 12, "%*s %31[0-9.]", version);
    return version;
}

struct State {
    std::string game_version;
} g;

// A home item of a mod was pressed: its page opens, then its callback runs (mkw_ui.h MkwUiHomeItem).
void Activate(const UiReg &item, const ShellCtx &ctx) {
    if (item.flags & MKW_UI_DISABLED) return;
    const std::string mod = shell::OwnerName(item.owner);
    const size_t core = sizeof UI_CORE_PREFIX - 1;
    if (!strncmp(item.page, UI_CORE_PREFIX, core)) ctx.open(ctx.self, item.page + core); // a page of the runtime's own
    else if (item.page[0] && !mod.empty()) ctx.open(ctx.self, ("mod:" + mod + "/" + item.page).c_str());
    if (item.activate) ui_reg_activate(item.serial);
}

std::string ItemId(const char *prefix, const UiReg &item) { return std::string(prefix) + std::to_string(item.owner) + ":" + item.id; }

// An item's icon as a picture, when it is one (a texture of the mod's, a person's avatar).
kit::Art ItemArt(const UiReg &item) {
    const shell::View *view = shell::View::Active();
    return shell::IconArt(item.icon_kind, item.icon, item.icon_texture, view ? view->Textures() : nullptr);
}

std::string BadgeText(int32_t badge) { return badge > 0 ? (badge > 99 ? std::string("99+") : std::to_string(badge)) : std::string(); }

// The mods' home items of one kind, shown ones only, in the registry's order.
std::vector<UiReg> HomeItems(uint32_t kind) {
    UiReg all[64];
    const int n = ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, nullptr, all, 64);
    std::vector<UiReg> out;
    for (int i = 0; i < n; ++i)
        if (all[i].variant == kind && !(all[i].flags & MKW_UI_HIDDEN)) out.push_back(all[i]);
    return out;
}

// The top bar: the player (to Profiles), the update on offer (to its page), then the mods' cards and side entries as
// chips, the version at the right.
void TopBar(kit::Ui &ui, const ShellCtx &ctx, const char *update_tag) {
    const kit::Palette &p = ui.theme.pal;
    const kit::HomeMetrics &hm = ui.theme.home;
    const float cy = hm.grid_top / 2, h = hm.chip, icon_y = cy - hm.chip_icon / 2, disc_r = hm.chip_disc / 2;
    const float text_dx = hm.chip_pad + hm.chip_disc + hm.chip_gap;
    float x = ui.theme.m.margin;
    ui.BeginGroup("home.top");
    const auto chip = [&](const std::string &id, const std::string &icon, bool solid, uint32_t disc, const std::string &text, const std::string &badge,
                          bool dot, bool enabled, const kit::Art &art) -> bool {
        const float em = ui.theme.type.body, tw = std::min(hm.chip_text, ui.TextWidth(Weight::SemiBold, em, text));
        const float bw = badge.empty() ? (dot ? 30.0f : 0.0f) : ui.TextWidth(Weight::Bold, hm.badge_text, badge) + 3 * hm.badge_pad;
        const float w = text_dx + tw + bw + hm.chip_end;
        const float icon_x = x + hm.chip_pad + disc_r - hm.chip_icon / 2;
        const float keep = ui.SetAlpha(ui.Alpha() * (enabled ? 1.0f : 0.45f));
        const bool focused = enabled && ui.Focused(id);
        ui.Slab(x, cy - h / 2, x + w, cy + h / 2, focused ? p.accent : p.surface);
        if (art.Set()) ui.DrawArt(art, x + hm.chip_pad, cy - disc_r, hm.chip_disc);
        else ui.Disc(x + hm.chip_pad + disc_r, cy, disc_r, disc);
        if (art.Set()) {
        } else if (solid) ui.IconFill(icon, icon_x, icon_y, hm.chip_icon, 0xFFFFFFFF, disc);
        else if (!icon.empty()) ui.Icon(icon, icon_x, icon_y, hm.chip_icon, 0xFFFFFFFF, 2.0f);
        ui.TextFit(Weight::SemiBold, em, x + text_dx, cy - em * kit::kLine / 2, focused ? p.on_accent : p.text, text, tw);
        float bx = x + text_dx + tw + hm.badge_pad;
        if (!badge.empty()) {
            ui.Slab(bx, cy - hm.badge / 2, bx + bw - hm.badge_pad, cy + hm.badge / 2, focused ? p.on_accent : p.accent);
            ui.Text(Weight::Bold, hm.badge_text, bx + hm.badge_pad, cy - hm.badge_text * kit::kLine / 2, focused ? p.accent : p.on_accent, badge);
        } else if (dot) {
            ui.Disc(bx + hm.dot, cy, hm.dot, focused ? p.on_accent : p.accent);
        }
        ui.SetAlpha(keep);
        const kit::Reply reply = ui.Stop(id, kit::Rect{x, cy - h / 2, x + w, cy + h / 2}, enabled ? 0u : kit::kStopInert);
        x += w + hm.chip_gap;
        return reply.activated && enabled;
    };
    const char *name = launcher_player_name();
    const std::string player = name && *name ? name : menu_text(UI_LAUNCH_PLAYERS);
    kit::Art face;
    char dir[PLAT_PATH_MAX * 2];
    launcher_player_dir(dir, sizeof dir);
    float fw = 0, fh = 0;
    if ((face.image = pages::player_picture_texture(dir, "avatar", &fw, &fh))) face.round = true;
    if (chip("home.profile", "fill.user", true, kit::DiscColour(player.c_str()), player, "", false, true, face)) ctx.open(ctx.self, "profiles");
    if (update_tag && *update_tag) {
        const std::string text = Fmt(menu_text(UI_LAUNCH_UPDATE_TITLE), update_tag);
        const float em = ui.theme.type.body, tw = std::min(hm.update_text, ui.TextWidth(Weight::SemiBold, em, text));
        const float text_at = hm.update_pad + hm.chip_icon + hm.badge_pad, w = text_at + tw + hm.chip_end;
        const bool focused = ui.Focused("home.update_badge");
        ui.Slab(x, cy - h / 2, x + w, cy + h / 2, focused ? p.accent : p.accent_soft);
        ui.Icon("download", x + hm.update_pad, icon_y, hm.chip_icon, focused ? p.on_accent : p.accent, 2.4f);
        ui.TextFit(Weight::SemiBold, em, x + text_at, cy - em * kit::kLine / 2, focused ? p.on_accent : p.accent, text, tw);
        if (ui.Stop("home.update_badge", kit::Rect{x, cy - h / 2, x + w, cy + h / 2}).activated) ctx.open(ctx.self, "update");
        x += w + hm.chip_gap;
    }
    std::vector<UiReg> chips = HomeItems(MKW_UI_HOME_CARD); // a card is a chip too: the home's tiles are the runtime's three
    for (const UiReg &item : HomeItems(MKW_UI_HOME_SIDEBAR)) chips.push_back(item);
    for (const UiReg &item : chips) {
        const std::string icon = shell::NamedIcon(item.icon_kind, item.icon);
        const bool on = !(item.flags & MKW_UI_DISABLED);
        if (x > ui.W() - 760) break; // the room left of the version: the entries past it are in the mod's own page
        if (chip(ItemId(item.variant == MKW_UI_HOME_CARD ? "home.card:" : "home.side:", item), icon.empty() ? "star" : icon, false, kit::kTintOrange, item.title, BadgeText(item.badge),
                 item.badge == MKW_UI_BADGE_DOT, on, ItemArt(item)))
            Activate(item, ctx);
    }
    ui.EndGroup();
    const std::string version = Fmt("MKW Recomp %s", rt_port_version);
    const float em = ui.theme.type.caption, vw = ui.TextWidth(Weight::Regular, em, version);
    ui.Text(Weight::Regular, em, ui.W() - ui.theme.m.margin - vw, cy - em * kit::kLine / 2, p.text_muted, version);
}

// The mods' shortcuts: hints of the hint bar, left of the runtime's own, each with its button's glyph (the first of
// two with the same button has it; the other, and one with none, is a hint for the pointer only), its title and its
// badge. The button, a click or a tap on the hint activates it. Y and X are the mods' here: the home has no use of
// its own for them. While anything is over the home (a modal, the keyboard, a drawer) the kit or the view keeps the
// buttons from it, and its hints are on a layer the pointer does not reach.
void Shortcuts(kit::Ui &ui, const ShellCtx &ctx) {
    const std::vector<UiReg> items = HomeItems(MKW_UI_HOME_SHORTCUT);
    std::vector<kit::Hint> hints;
    std::vector<kit::Pad> bound;
    for (const UiReg &item : items) {
        kit::Pad pad = item.button == MKW_UI_BUTTON_Y ? kit::Pad::Y : item.button == MKW_UI_BUTTON_X ? kit::Pad::X : kit::Pad::Count;
        if (std::find(bound.begin(), bound.end(), pad) != bound.end()) pad = kit::Pad::Count; // its button is taken
        if (pad != kit::Pad::Count) bound.push_back(pad);
        kit::Hint h{pad, item.title};
        h.badge = BadgeText(item.badge), h.dot = item.badge == MKW_UI_BADGE_DOT;
        h.id = ItemId("home.shortcut:", item);
        hints.push_back(h);
    }
    if (hints.empty()) return;
    shell_hints(hints);
    for (size_t i = 0; i < items.size(); ++i) {
        const kit::Hint &h = hints[i];
        if ((h.button != kit::Pad::Count && ui.Pressed(h.button)) || ui.HintPressed(h.id)) Activate(items[i], ctx);
    }
}

// "3 / 12": the mods that are on and those installed; "" without any.
std::string ModsCount() {
    const int n = mods_count();
    int on = 0;
    for (int i = 0; i < n; ++i) on += mods_at(i)->enabled != 0;
    return n ? Fmt("%d / %d", on, n) : std::string();   // no words: it is the same in every language
}

// What the player set the game to start with, when it is a number: "1080p  ·  60 fps"; "" for the game's own.
std::string PlayLine() {
    const char *res = cfg_value("MKW_RESOLUTION"), *fps = cfg_value("MKW_FPS");
    std::string line;
    if (res && *res >= '1' && *res <= '9') line = Fmt("%sp", res);
    if (fps && *fps >= '1' && *fps <= '9') line += Fmt("%s%s fps", line.empty() ? "" : "  \xC2\xB7  ", fps);
    return line;
}

} // namespace

void pages::home(kit::Ui &ui, const ShellCtx &ctx, PageRect r) {
    const kit::Palette &p = ui.theme.pal;
    const kit::Metrics &m = ui.theme.m;
    if (ctx.entered) g.game_version = SetupGameVersion(), mods_refresh(shell_exe_dir());

    const bool present = rt_game_present() != 0;
    const char *gone = shell_files_gone();
    const bool ready = present && !gone;
    const SetupState setup = setup_state();
    const UpdateState update = update_state();
    const LastRun last = lastrun_state();
    const bool update_offered = update.phase == UPDATE_OFFER || update.phase == UPDATE_FETCHING || update.phase == UPDATE_READY ||
                                update.phase == UPDATE_PREPARING || update.phase == UPDATE_PREPARED;

    TopBar(ui, ctx, update_offered ? update.tag : nullptr);
    Shortcuts(ui, ctx);

    // ---- the grid: Play over the left half, the four places to go to beside it
    const kit::HomeMetrics &hm = ui.theme.home;
    // a stage higher than 1080 (4:3, a narrow window) gives its spare height to the grid, and what is under it moves down
    const float spare = std::max(0.0f, r.y + r.h - (1080 - m.hint_bar)), grid_bottom = hm.grid_bottom + spare;
    const float split = ui.W() * hm.grid_split, lean = ui.Lean(hm.grid_top, (hm.grid_top + grid_bottom) / 2);
    ui.BeginGroup("home.play");
    {
        kit::EntrySpec e;
        e.id = "home.play", e.title = menu_text(UI_LAUNCH_PLAY), e.big = e.is_default = true;
        e.subtitle = PlayLine();
        char dir[PLAT_PATH_MAX * 2];
        launcher_player_dir(dir, sizeof dir);
        e.image = pages::player_picture_texture(dir, "play", &e.image_w, &e.image_h);
        // from past the stage's edge, so its left side is never seen leaning
        if (ui.Entry(e, kit::Rect{-2 * lean, hm.grid_top, split, grid_bottom}).activated) bench_ask(0), ctx.play(ctx.self);
    }
    ui.EndGroup();
    ui.BeginGroup("home.entries");
    {
        struct Place {
            const char *id, *icon, *page;
            std::string title, subtitle, badge;
            bool alert = false;
            float progress = -1;
        } places[] = {
            {"home.mods", "package", "mods", menu_text(UI_LAUNCH_MODS), "", ModsCount()},
            {"home.getmods", "download", "get_mods", menu_text(UI_HOME_GET_MODS), "GameBanana", ""},
            {"home.settings", "settings", "settings", menu_text(UI_LAUNCH_SETTINGS),
             Fmt("%s, %s, %s", menu_text(UI_MENU_TAB_GRAPHICS), menu_text(UI_MENU_TAB_CONTROLS), menu_text(UI_MENU_TAB_SOUND)), ""},
            {"home.files", "folder", "setup", menu_text(UI_LAUNCH_FILES), "",
             menu_text(ready ? UI_HOME_READY : present ? UI_HOME_ATTENTION : UI_LAUNCH_SETUP), !ready,
             setup.running && setup.total > 0 ? static_cast<float>(setup.progress) / static_cast<float>(setup.total) : -1.0f},
        };
        const float n = static_cast<float>(std::size(places)), h = (grid_bottom - hm.grid_top - (n - 1) * hm.grid_gap) / n;
        const float cy = (hm.grid_top + grid_bottom) / 2, w = ui.W() - m.margin - lean - split - hm.flag_gap;
        float y = hm.grid_top;
        for (const Place &at : places) { // each further left than the one above, along the flag's edge
            kit::EntrySpec e;
            e.id = at.id, e.icon = at.icon, e.title = at.title, e.subtitle = at.subtitle;
            e.badge = at.badge, e.alert = at.alert, e.progress = at.progress;
            const float x = split + hm.flag_gap + ui.Lean(y + h / 2, cy);
            if (ui.Entry(e, kit::Rect{x, y, x + w, y + h}).activated) ctx.open(ctx.self, at.page);
            y += h + hm.grid_gap;
        }
    }
    ui.EndGroup();

    // ---- the state line: what stands between the player and the game, or that nothing does
    std::string status;
    uint32_t tone = p.good, text_colour = p.good;
    const char *status_page = "setup";
    bool problem = true;
    if (setup.running) {
        status = menu_text(UI_LAUNCH_SETUP);
        tone = 0, text_colour = p.text_muted;
    } else if (gone) {
        status = menu_text(UI_LAUNCH_FILES_GONE);
        tone = text_colour = p.bad;
    } else if (!present) {
        status = menu_text(UI_LAUNCH_FILES_MISSING);
        tone = p.warn, text_colour = p.text;
    } else if (shell_gpu_bad()) {
        status = menu_text(UI_LAUNCH_GPU_NONE);
        tone = p.warn, text_colour = p.text;
    } else if (last.kind != LASTRUN_NONE) {
        status = last.kind == LASTRUN_KNOWN   ? Fmt(menu_text(UI_LAUNCH_LASTRUN_KNOWN), last.issue)
                 : last.kind == LASTRUN_FIXED ? Fmt(menu_text(UI_LAUNCH_LASTRUN_FIXED), last.tag)
                                              : std::string(menu_text(UI_LAUNCH_LASTRUN_CRASH));
        tone = p.warn, text_colour = p.text;
        status_page = "tools";
    } else {
        status = g.game_version.empty() ? std::string(menu_text(UI_LAUNCH_FILES_READY)) : Fmt(menu_text(UI_LAUNCH_FILES_READY_AS), g.game_version.c_str());
        problem = false;
    }
    {
        const float status_cy = hm.status_cy + spare, em = hm.status_text, max_text = std::min(hm.status_text_max, ui.W() - 2 * m.margin - 120);
        const float tw = std::min(max_text, ui.TextWidth(Weight::SemiBold, em, status));
        const float text_at = hm.status_pad + hm.status_mark + 14, chevron = hm.status_chevron;
        const float w = text_at + tw + (problem ? 8 + chevron : 0) + hm.status_pad, x0 = m.margin - hm.status_pad, h = hm.status;
        const float mark_x = x0 + hm.status_pad + hm.status_mark / 2;
        if (ui.Focused("home.status")) ui.RowFocus(x0 - 10, status_cy - h / 2, x0 + w, status_cy + h / 2);
        if (tone) ui.Disc(mark_x, status_cy + 1, hm.dot, tone);
        else ui.Spinner(mark_x, status_cy, hm.status_mark);
        ui.TextFit(Weight::SemiBold, em, x0 + text_at, status_cy - em * kit::kLine / 2, text_colour, status, tw);
        if (problem) ui.Icon("chevronRight", x0 + w - hm.status_pad - chevron, status_cy - 12, chevron, p.text_muted, 2.4f);
        if (ui.Stop("home.status", kit::Rect{x0, status_cy - h / 2, x0 + w, status_cy + h / 2}).activated) ctx.open(ctx.self, status_page);
    }

    // ---- the small buttons
    const std::vector<UiReg> icons = HomeItems(MKW_UI_HOME_DOCK);
    const bool full = shell_fullscreen(-1) != 0;
    std::vector<kit::SmallButton> dock;
    std::vector<const char *> dock_page; // a core page, "" for an action of its own
    const auto add = [&](const char *id, const char *icon, const std::string &label, uint32_t tint, const char *page) -> kit::SmallButton & {
        kit::SmallButton d;
        d.id = id, d.icon = icon, d.label = label, d.tint = tint;
        dock.push_back(d);
        dock_page.push_back(page);
        return dock.back();
    };
    for (const UiReg &item : icons) {
        if (dock.size() >= 8) break;
        const std::string icon = shell::NamedIcon(item.icon_kind, item.icon);
        kit::SmallButton d;
        d.id = ItemId("home.dock:", item), d.icon = icon.empty() ? "star" : icon, d.label = item.title, d.tint = p.accent;
        d.art = ItemArt(item);
        d.dot = item.badge == MKW_UI_BADGE_DOT; // a count shows as the count
        d.badge = BadgeText(item.badge);
        d.badge_colour = item.tone == MKW_UI_TONE_WARN ? p.warn : item.tone == MKW_UI_TONE_ERROR ? p.bad : item.tone == MKW_UI_TONE_OK ? p.good : 0;
        d.enabled = !(item.flags & MKW_UI_DISABLED);
        dock.push_back(d);
        dock_page.push_back("");
    }
    const size_t after_icons = dock.size();
    add("home.dock.news", "bell", menu_text(UI_LAUNCH_WHATS_NEW), 0, "whats_new").dot = update_offered;
    add("home.dock.tools", "program", menu_text(UI_LAUNCH_TOOLS), 0, "tools");
    const size_t fullscreen_at = dock.size();
    add("home.dock.fullscreen", full ? "window" : "fullscreen", menu_text(full ? UI_HOME_WINDOW : UI_MENU_FULLSCREEN), 0, "");
    const size_t quit_at = dock.size();
    add("home.dock.quit", "power", menu_text(UI_LAUNCH_QUIT), 0, "");
    const int pressed = ui.ButtonStrip("home.dock", dock, m.margin, hm.buttons_top + spare);
    if (pressed >= 0) {
        const size_t at = static_cast<size_t>(pressed);
        if (at < after_icons) Activate(icons[at], ctx);
        else if (at == fullscreen_at) shell_fullscreen(full ? 0 : 1);
        else if (at == quit_at) ctx.quit(ctx.self);
        else ctx.open(ctx.self, dock_page[at]);
    }
}
