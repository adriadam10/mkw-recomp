// The native HDrumble page (pages.h pages::hdrumble): connects hdrumble_view to the OptSink recorder
// (ui/menu/hdrumble_page.h) and tinted controller artwork (hdrumble_art.h).
#include <cstring>
#include <string>
#include <vector>

#include "hdrumble_art.h"
#include "hdrumble_view.h"
#include "launcher_look.h"
#include "option_rows.h"
#include "pages.h"
#include "ui/menu/hdrumble_page.h"

extern "C" {
#include "ui_text.h"
}

namespace {

using namespace pages;

void OnRow(const MkwSettingRow *row, void *user) {
    auto *rows = static_cast<std::vector<SetRow> *>(user);
    if (rows->size() >= kMaxSetRows) return;
    SetRow x;
    if (CopySetRow(row, x)) rows->push_back(std::move(x));
}

class RuntimeHdRumble final : public HdRumbleSource {
  public:
    bool advanced = false;

    std::vector<SetRow> Rows(bool adv) override {
        advanced = adv;
        std::vector<SetRow> rows;
        OptSink sink = {};
        sink.cb = OnRow;
        sink.user = &rows;
        hdrumble_record(adv ? 2 : 1, &sink);
        return rows;
    }

    bool Set(const std::string &id, const std::string &value) override {
        if (id.empty()) return false;
        OptSink sink = {};
        sink.inject_id = id.c_str();
        sink.inject_value = value.c_str();
        return hdrumble_record(advanced ? 2 : 1, &sink) == 0 && sink.result > 0;
    }

    void ResetAll() override { hdrumble_reset_all(); }

    bool Connected() const override {
        bool ok = false;
        hdrumble_status_info(nullptr, nullptr, nullptr, 0, &ok);
        return ok;
    }

    std::string Status() const override {
        char buf[160] = "";
        hdrumble_status_info(nullptr, nullptr, buf, sizeof buf, nullptr);
        return buf;
    }

    std::string PadFamilyKey() const override {
        const char *fam = "sw";
        hdrumble_status_info(nullptr, &fam, nullptr, 0, nullptr);
        return fam ? fam : "sw";
    }

    std::string PartOf(const std::string &id) const override {
        const char *p = hdrumble_row_part(id.c_str());
        return p ? p : "";
    }

    void DrawArt(kit::Ui &ui, const std::string &family, const std::string &part,
                 float x, float y, float w, float h) override {
        const bool in_game = settings_is_in_game();
        ImDrawList *dl = ui.DrawList();
        if (!dl) return;
        const ImVec2 p0 = ui.P(x, y);
        const ImVec2 p1 = ui.P(x + w, y + h);
        auto draw = [&](const char *layer) {
            ImTextureID tex = hdrumble_art_tex(family.c_str(), layer, ui.theme, in_game);
            if (tex) dl->AddImage(tex, p0, p1);
        };
        draw("base");
        if (part == "grips" || part == "all") draw("grips");
        if (part == "triggers" || part == "all") draw("triggers");
        if (part == "speaker" || part == "all") draw("speaker");
    }

    std::string InitialFocus() const override {
        const char *id = hdrumble_test_row_id();
        return id ? id : "";
    }

    bool InGame() const override { return settings_is_in_game(); }
};

} // namespace

void pages::hdrumble(kit::Ui &ui, const ShellCtx &ctx, PageRect r) {
    static RuntimeHdRumble source;
    static HdRumbleText text;
    static std::string text_lang = "?";
    // Apply start-screen rules even when opened directly without visiting Settings first.
    if (ctx.entered && !settings_is_in_game()) opt_look(&launcher_look_rows);
    if (text_lang != menu_lang()) {
        text_lang = menu_lang();
        text.title = pages::title("hdrumble");
        text.advanced_title = pages::title("hdrumble/advanced");
        text.reset_confirm = menu_text(UI_MENU_HD_RESET_CONFIRM);
        text.reset_yes = menu_text(UI_MENU_HD_RESET_YES);
        text.reset_no = menu_text(UI_MENU_HD_RESET_NO);
        text.default_fmt = menu_text(UI_MENU_HD_DEFAULT_FMT);
        text.on = menu_text(UI_MENU_ON);
        text.off = menu_text(UI_MENU_OFF);
        text.after_restart = menu_text(UI_MENU_AFTER_RESTART);
    }
    source.advanced = ctx.arg && strcmp(ctx.arg, "advanced") == 0;
    hdrumble_view(ui, ctx, r, source, text);
    opt_save_tick(0);
}
