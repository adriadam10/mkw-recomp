// The native HDrumble page's pure drawing view (hdrumble_view.cpp): two columns (rows on the left, live controller
// status/artwork/description on the right) over an abstract HdRumbleSource. No cfg, RenHDrum, or direct ImGui calls.
#pragma once

#include <string>
#include <vector>

#include "pages.h"
#include "settings_rows.h"

namespace pages {

struct HdRumbleText {
    std::string title = "HDrumble";
    std::string advanced_title = "HDrumble \xE2\x80\xBA Advanced";
    std::string reset_confirm = "Restores every HD Rumble option to the recommended defaults.";
    std::string reset_yes = "Reset";
    std::string reset_no = "Cancel";
    std::string default_fmt = "Default: %s";
    std::string on = "On";
    std::string off = "Off";
    std::string after_restart = "Applies after restarting the game";
};

class HdRumbleSource {
  public:
    virtual ~HdRumbleSource() = default;
    virtual std::vector<SetRow> Rows(bool advanced) = 0;
    virtual bool Set(const std::string &id, const std::string &value) = 0;
    virtual void ResetAll() = 0;
    virtual bool Connected() const = 0;
    virtual std::string Status() const = 0;
    virtual std::string PadFamilyKey() const = 0; // "ds", "xb", "sw"
    virtual std::string PartOf(const std::string &id) const = 0; // "grips", "triggers", "speaker", "all", ""
    virtual void DrawArt(kit::Ui &ui, const std::string &family, const std::string &part,
                         float x, float y, float w, float h) = 0;
    virtual std::string InitialFocus() const { return {}; }
    virtual bool InGame() const { return false; }
};

void hdrumble_view(kit::Ui &ui, const ShellCtx &ctx, PageRect r, HdRumbleSource &src, const HdRumbleText &text);

} // namespace pages
