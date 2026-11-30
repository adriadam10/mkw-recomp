// A mod's page on screen (shell_modpage.cpp): the descriptors its build callback appended (registry.h UiPass) drawn
// with the kit's widgets, in one column ([content]) or beside the page's sidebar ([sidebar | content]), and what the
// player did with them sent back for the next build (ui_reg_event). Nothing of the mod runs while this draws except
// a canvas's draw callback, inside ui_reg_canvas and its guard.
#pragma once

#include <cstdint>
#include <map>
#include <string>
#include <vector>

#include "kit.h"
#include "pages.h"
#include "registry.h"

namespace shell {

// A mod's texture (UiTextures.create's handle) as the draw list's, 0 when it is not known (yet).
typedef ImTextureID (*TextureFn)(uint32_t handle);

// The registration of the page `page` of a mod (its folder: the name its plugins' owners were opened with). False
// when the mod is off, faulted or has no such page.
bool FindModPage(const std::string &mod, const std::string &page, UiReg *out);
// The name an owner was opened with ("" for the runtime's own and for one never opened).
std::string OwnerName(uint32_t owner);
// An icon of a registration or a descriptor as the kit's name: "" when it has none or names one the kit lacks.
std::string NamedIcon(uint32_t icon_kind, const char *icon);
// The same as a picture, for the kinds that are one (mkw_ui.h MKW_UI_ICON_TEXTURE: the mod's texture, square;
// MKW_UI_ICON_AVATAR: a person's disc, with the texture round over it when there is one): not set for the others,
// and for a texture that cannot be resolved (then an avatar is its disc alone).
kit::Art IconArt(uint32_t icon_kind, const char *name, uint32_t texture_handle, TextureFn texture);

class ModPage {
  public:
    ModPage();
    ~ModPage();
    ModPage(const ModPage &) = delete;
    ModPage &operator=(const ModPage &) = delete;

    // Who draws it, for the builds (MkwUiBuilder.host and profile_name): the start screen with the player of the
    // next start unless the in-game overlay says MKW_UI_HOST_GAME and the player playing.
    void Host(uint32_t host, const std::string &profile_name) { host_ = host, profile_ = profile_name; }
    // false: the page is drawn but takes no input (the overlay on its way back to the game): a question of its build
    // is not put before the player now.
    void Asking(bool on) { asking_ = on; }

    // Draws the page `reg` into r. entered: its first frame on top (again). False when its build faulted or it has
    // nothing to show any more: the caller leaves the page.
    bool Draw(kit::Ui &ui, const UiReg &reg, PageRect r, bool entered, TextureFn texture);
    // Back was pressed while this page is on top: true when the page took it (from its content back to its sidebar).
    bool Back(kit::Ui &ui);
    // The page left the screen: what the player did and no build has seen is forgotten.
    void Leave();

  private:
    struct Held { // a value the player just set, shown until a build reports it back
        double num = 0;
        std::string text;
        int frames = 0;
    };
    // The descriptors of `pass` from y down between x0 and x1; the y under the last. False: stop, the owner is gone.
    bool Items(kit::Ui &ui, UiPass *pass, uint32_t serial, float x0, float x1, float *y, TextureFn texture);
    bool Canvas(kit::Ui &ui, UiPass *pass, int index, const UiItem &it, float x0, float x1, float *y, TextureFn texture);
    void Document(kit::Ui &ui, uint32_t owner, const UiItem &it, float x0, float x1, float *y);
    void Ask(kit::Ui &ui);
    void Send(uint32_t serial, const UiItem &it, uint32_t type, int32_t ivalue, double num, const char *text);
    const Held *HeldFor(uint32_t serial, const char *id) const;

    UiPass *page_pass_ = nullptr, *entry_pass_ = nullptr;
    uint32_t page_serial_ = 0, entry_serial_ = 0; // what each pass was last built for
    std::string selected_;                        // the sidebar entry shown, by id
    std::string built_;                           // the entry the last frame built: another one is opened
    bool sidebar_ = false;
    std::map<std::string, Held> held_;
    uint32_t action_serial_ = 0; // the list item whose actions are asked in a modal
    std::string action_item_;
    // a question of a build (UI_ITEM_ASK): the first one of this frame's passes, and the one the modal shows
    const UiItem *ask_item_ = nullptr;
    uint32_t ask_item_serial_ = 0;
    std::string ask_key_, ask_done_, ask_id_; // "<serial>/<id>" shown; answered and not yet gone from the build
    uint32_t ask_serial_ = 0;
    bool asking_ = true;
    // a document's layout, by "<owner>:<id>": its blocks wrapped for one width, until its text or the width changes
    struct DocBlock {
        uint8_t kind = 0; // 0 a paragraph, 1 and 2 headings, 3 a list item
        std::string text;
        std::vector<std::string> lines;
    };
    struct Doc {
        uint32_t rev = 0;
        float width = 0, scale = 0;
        const void *fonts = nullptr;
        std::vector<DocBlock> blocks;
    };
    std::map<std::string, Doc> docs_;
    float view_y0_ = 0, view_y1_ = 0; // what of the page is on screen, to draw only those lines
    uint32_t host_ = MKW_UI_HOST_LAUNCHER;
    std::string profile_; // with host_ MKW_UI_HOST_GAME
};

} // namespace shell
