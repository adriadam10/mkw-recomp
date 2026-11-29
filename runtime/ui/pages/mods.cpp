// The native Mods page (pages.h pages::mods): mods_view.cpp's page over the runtime's own mods logic
// (ui/launcher/mods.h: the scan of <game>/mods, MODS in mkw.ini, import.py and merge.py, the conflicts), exactly the
// calls upstream's Mods page makes (ui/launcher/launcher.cpp page_mods), which stays as it is.
//
// Options: a mod that registered a page "options" through mkw_ui.h opens it as the shell's page
// "mod:<folder>/options" (shell_modpage.h); any other mod with a plugin gets the older page (mkw_plugin.h MkwPage,
// its mkw_mod_page export), which ui/launcher/mod_page.cpp loads and draws with Dear ImGui's own widgets: here in a
// window of the host's context over the page's area, so it takes the pointer and the keys the host hands to Dear
// ImGui, not the kit's focus.
//
// Not here: GameBanana's tab (ui/launcher/mods_browse.cpp draws with Dear ImGui and an SDL_Renderer of the old start
// screen; it needs its logic split from its drawing first), installing from a link, and updates of a mod (the
// runtime's logic knows none: ModItem.has_update stays false, the Updates filter and the Update button never show).
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "imgui.h"

#include "launcher_browse.h"
#include "mod_page.h"
#include "mods.h"
#include "mods_view.h"
#include "pages.h"
#include "shell.h"
#include "shell_modpage.h"

extern "C" {
#include "cfg.h"
#include "ui_text.h"
int rt_game_present(void); // core/boot/gamelib.h
}

namespace {

using namespace pages;

void SDLCALL PickedZip(void *, const char *const *files, int) {
    if (files && files[0]) mods_pick(files[0], 1);
}

void SDLCALL PickedFolder(void *, const char *const *files, int) {
    if (files && files[0]) mods_pick(files[0], 0);
}

// text with its one printf argument put in; a translation that lost the argument keeps its words.
std::string Format1(const char *text, const char *arg) {
    char out[900];
    if (strstr(text, "%s")) snprintf(out, sizeof out, text, arg);
    else snprintf(out, sizeof out, "%s", text);
    return out;
}

std::string FormatN(const char *text, int n) {
    char out[300];
    if (strstr(text, "%d")) snprintf(out, sizeof out, text, n);
    else snprintf(out, sizeof out, "%s", text);
    return out;
}

// What the mod ships, in one line: its game files, its code (launcher.cpp page_mods's line).
std::string Detail(const Mod &m) {
    std::string out;
    if (m.has_romfs) out = m.romfs_files == 1 ? std::string(menu_text(UI_MOD_ROMFS_1)) : FormatN(menu_text(UI_MOD_ROMFS), m.romfs_files);
    if (m.has_exefs) {
        if (!out.empty()) out += "  -  ";
        if (m.nswitches == 1) out += menu_text(UI_MOD_CODE_SWITCH_1);
        else if (m.nswitches > 1) out += FormatN(menu_text(UI_MOD_CODE_SWITCHES), m.nswitches);
        else if (m.code) out += menu_text(UI_MOD_CODE_REBUILD);
        else if (m.exefs_match) out += menu_text(UI_MOD_CODE_PORT);
        else out += Format1(menu_text(UI_MOD_CODE_BUILD), m.exefs_build);
    }
    return out;
}

// import.py's "error <code> <detail>" in the menu language (launcher.cpp mods_error_text): a text with %s takes the
// detail, another gets it after a colon; an unknown code shows the detail alone.
std::string ImportError(const ::ModsState &st) {
    static const struct {
        const char *code;
        UiTextId text;
    } kWhy[] = {{"layout", UI_MOD_ERR_LAYOUT}, {"name", UI_MOD_ERR_NAME},       {"io", UI_MOD_ERR_IO},   {"notported", UI_MOD_ERR_NOPORT},
                {"nogame", UI_MOD_ERR_NOGAME}, {"no_setup", UI_SETUP_ERR_NO_SETUP}, {"big", UI_MOD_ERR_BIG}, {"unpack", UI_MOD_ERR_UNPACK}};
    for (const auto &w : kWhy) {
        if (strcmp(st.code, w.code)) continue;
        const char *text = menu_text(w.text);
        if (strstr(text, "%s")) return Format1(text, st.error);
        return st.error[0] ? std::string(text) + ": " + st.error : std::string(text);
    }
    return st.error;
}

class RuntimeMods final : public ModsSource {
  public:
    void Enter() override {
        mods_refresh(shell_exe_dir());
        if (!getenv("MKW_LAUNCHER_NO_MERGE")) mods_merge_start(shell_exe_dir()); // (tests: a tree merged beforehand)
    }

    void Poll() override {
        mods_poll();
        const int finished = mods_state().finished;
        if (finished > 0 && last_finished_ <= 0) shell_mods_changed(); // an import turns its mod on
        last_finished_ = finished;
    }

    std::vector<ModItem> Mods() override {
        std::vector<ModItem> out;
        for (int i = 0; i < mods_count(); ++i) {
            const Mod *m = mods_at(i);
            if (!m) continue;
            ModItem item;
            item.name = m->name;
            item.title = m->title;
            item.detail = Detail(*m);
            item.enabled = m->enabled != 0;
            item.code = m->has_plugin || m->code;
            // files the port treats its own way (import.py), and code that runs on the player's computer
            if (m->warn_graphics) item.warnings.push_back(menu_text(UI_MOD_WARN_GRAPHICS));
            if (m->warn_shaders) item.warnings.push_back(menu_text(UI_MOD_WARN_SHADERS));
            if (m->has_plugin) item.warnings.push_back(menu_text(UI_MOD_PLUGIN));
            if (m->has_plugin) {
                if (shell::FindModPage(item.name, "options", nullptr)) item.options_page = "mod:" + item.name + "/options";
                else item.legacy_options = true;
            }
            out.push_back(std::move(item));
        }
        return out;
    }

    void Toggle(const std::string &name, bool on) override {
        mods_toggle(name.c_str(), on ? 1 : 0);
        shell_mods_changed();
    }

    void Remove(const std::string &name) override {
        mods_delete(name.c_str());
        shell_mods_changed();
    }

    ModsImport Import() override {
        ModsImport imp;
        if (!rt_game_present()) imp.blocked = menu_text(UI_LAUNCH_FILES_MISSING);
        else if (!shell_has_tools()) imp.blocked = menu_text(UI_LAUNCH_NO_TOOLS);
        const char *ack = cfg_get("MKW_MODS_ACK");
        imp.risk_acked = ack && !strcmp(ack, "1");
        const ::ModsState ms = mods_state();
        if (ms.running) {
            imp.state = ModsImport::Running;
        } else if (ms.finished > 0) {
            imp.state = ModsImport::Done;
            imp.message = Format1(menu_text(UI_MOD_IMPORTED), ms.done);
        } else if (ms.finished < 0 && !strcmp(ms.code, "variants")) { // import.py lists the archive's mods, tab-separated
            imp.state = ModsImport::Variants;
            const char *s = ms.error;
            while (*s) {
                const char *end = strchr(s, '\t');
                const size_t n = end ? static_cast<size_t>(end - s) : strlen(s);
                if (n) imp.variants.emplace_back(s, n);
                s += n + (end ? 1 : 0);
            }
        } else if (ms.finished < 0) {
            imp.state = ModsImport::Failed;
            imp.message = ImportError(ms);
        } else if (mods_has_pick()) {
            imp.state = ModsImport::Picked;
            imp.path = mods_pick_path();
        }
        return imp;
    }

    // The system's dialog, or the old start screen's own browser where that cannot open (Steam's Gaming Mode).
    // TODO(native-ui): that browser draws with Dear ImGui (launcher_browse.h browse_active / browse_draw): the shell
    // has to show it, or the kit gets a picker of its own.
    void Pick(bool zip) override {
        SDL_Window *win = static_cast<SDL_Window *>(shell_window());
        if (zip) browse_dialog(win, BROWSE_FILE, menu_text(UI_MOD_IMPORT_ZIP), nullptr, "Mod (.zip, .rar, .7z)", "zip;rar;7z", PickedZip, nullptr);
        else browse_dialog(win, BROWSE_FOLDER, menu_text(UI_MOD_IMPORT_FOLDER), nullptr, nullptr, nullptr, PickedFolder, nullptr);
    }

    void SetImportName(const std::string &name) override { snprintf(mods_name_buf(), MOD_NAME_MAX, "%s", name.c_str()); }

    void AckRisk() override {
        cfg_set("MKW_MODS_ACK", "1");
        cfg_save();
    }

    void StartImport() override { mods_import_start(shell_exe_dir()); }
    void ImportVariant(const std::string &variant) override { mods_import_variant(shell_exe_dir(), variant.c_str()); }
    void CancelImport() override { mods_cancel(); }
    void ClearImport() override {
        mods_clear_pick();
        mods_name_buf()[0] = 0;
    }

    bool Merging() override { return mods_merge_running() != 0; }

    std::vector<ModsConflict> Conflicts() override {
        std::vector<ModsConflict> out;
        for (int i = 0; i < mods_conflict_count(); ++i) {
            const ::ModConflict *c = mods_conflict_at(i);
            if (!c) continue;
            ModsConflict x;
            x.archive = c->archive, x.inner = c->inner, x.resolved = c->resolved != 0;
            for (int k = 0; k < c->nmods; ++k) {
                if (!strcmp(c->winner, c->mods[k])) x.winner = k;
                x.choices.push_back(c->mods[k]);
            }
            if (c->has_original) {
                if (!strcmp(c->winner, "vanilla")) x.winner = c->nmods;
                x.choices.push_back(menu_text(UI_MOD_VANILLA));
            }
            out.push_back(std::move(x));
        }
        return out;
    }

    void SetWinner(const ModsConflict &c, int choice) override {
        // the original file is the last choice, and "vanilla" to merge.py whatever the language shows
        const ::ModConflict *found = nullptr;
        for (int i = 0; i < mods_conflict_count() && !found; ++i) {
            const ::ModConflict *k = mods_conflict_at(i);
            if (k && c.archive == k->archive && c.inner == k->inner) found = k;
        }
        if (!found || choice < 0 || choice >= found->nmods + (found->has_original ? 1 : 0)) return;
        char winner[MOD_NAME_MAX];
        snprintf(winner, sizeof winner, "%s", choice < found->nmods ? found->mods[choice] : "vanilla");
        mods_conflict_set(c.archive.c_str(), c.inner.c_str(), winner);
    }

    void KeepWinners() override { mods_conflict_commit(); }

    void LegacyOptions(const ModItem &m, kit::Ui &ui, const kit::Rect &area, bool opened) override {
        if (!ImGui::GetCurrentContext()) return;
        if (opened || legacy_ != m.name || !mod_page_is_open()) {
            mod_page_open(m.name.c_str(), m.title.c_str());
            legacy_ = m.name;
        }
        const float s = ui.Scale();
        ImGui::SetNextWindowPos(ImVec2(area.x0 * s, area.y0 * s));
        ImGui::SetNextWindowSize(ImVec2(area.W() * s, area.H() * s));
        const ImGuiWindowFlags flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoMove | ImGuiWindowFlags_NoSavedSettings |
                                       ImGuiWindowFlags_NoBackground;
        if (ImGui::Begin("##mods_legacy_options", nullptr, flags)) mod_page_draw(s);
        ImGui::End();
    }

    void BackUsed() override { shell_back_used(); }
    void Hints(const std::vector<kit::Hint> &hints) override { shell_hints(hints); }

  private:
    int last_finished_ = 0;
    std::string legacy_;
};

} // namespace

void pages::mods(kit::Ui &ui, const ShellCtx &ctx, PageRect r) {
    static RuntimeMods source;
    static ModsPageState state;
    static ModsText text;
    static std::string text_lang = "?";
    if (text_lang != menu_lang()) {
        text_lang = menu_lang();
        text.installed = menu_text(UI_MOD_TAB_INSTALLED);
        text.all = menu_text(UI_MODS_FILTER_ALL);
        text.on = menu_text(UI_MENU_ON);
        text.off = menu_text(UI_MENU_OFF);
        text.updates = menu_text(UI_MODS_FILTER_UPDATES);
        text.update = menu_text(UI_MODS_UPDATE);
        text.options = menu_text(UI_MOD_OPTIONS);
        text.code = menu_text(UI_MODS_CODE);
        text.empty = menu_text(UI_LAUNCH_MODS_EMPTY);
        text.filter_none = menu_text(UI_MODS_FILTER_NONE);
        text.restart = menu_text(UI_MODS_RESTART);
        text.import_zip = menu_text(UI_MOD_IMPORT_ZIP);
        text.import_folder = menu_text(UI_MOD_IMPORT_FOLDER);
        text.import_go = menu_text(UI_MOD_IMPORT);
        text.name = menu_text(UI_MOD_NAME);
        text.cancel = menu_text(UI_LAUNCH_CANCEL);
        text.back = menu_text(UI_LAUNCH_BACK);
        text.ok = menu_text(UI_MOD_OK);
        text.risk = menu_text(UI_MOD_RISK);
        text.risk_ack = menu_text(UI_MOD_RISK_ACK);
        text.variants = menu_text(UI_MOD_VARIANTS);
        text.merging = menu_text(UI_MOD_MERGING);
        text.resolve = menu_text(UI_MOD_RESOLVE);
        text.conflicts = menu_text(UI_MOD_CONFLICTS);
        text.enabled = menu_text(UI_MODS_ENABLED);
        text.about = menu_text(UI_MODS_ABOUT);
        text.contents = menu_text(UI_MODS_CONTENTS);
        text.remove = menu_text(UI_MOD_DELETE);
        text.remove_ask = menu_text(UI_MOD_CONFIRM);
        text.hint_toggle = menu_text(UI_MODS_HINT_TOGGLE);
        text.all_off = menu_text(UI_MODS_ALL_OFF);
        text.all_on = menu_text(UI_MODS_ALL_ON);
        text.no_options = menu_text(UI_MOD_NO_OPTIONS);
    }
    mods_view(ui, ctx, r, source, text, state);
}
