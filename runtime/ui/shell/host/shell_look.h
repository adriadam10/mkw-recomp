// The look both hosts of the native UI take from the settings (shell_look.cpp): the theme (ui_theme, ui_contrast) and
// the kit's fonts for the menu language. The start screen (shell_host.cpp) puts them in its own atlas, the in-game
// overlay (ui/overlay) in the menu's, beside the menu's own font.
#pragma once

#include <cstdlib>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "imgui.h"
#include "kit.h"

namespace shell {

// The theme of mkw.ini's [ui] (MKW_UI_THEME light | dark, MKW_UI_CONTRAST low | normal | high | higher) into ui, when
// the settings changed since *seen (cfg_version; start it at ~0u).
void ReadTheme(kit::Ui &ui, unsigned *seen);

// What a font set built for a menu language needs alive for as long as its atlas.
struct MenuFonts {
    struct SystemFont {
        std::string path;
        std::unique_ptr<uint8_t, decltype(&std::free)> data{nullptr, std::free};
        size_t size = 0;
        ImVector<ImWchar> ranges;
    };
    const char *lang = nullptr;       // the menu language the bakes were made for (menu_lang()'s pointer)
    ImVector<ImWchar> arabic_name, devanagari_name;
    std::vector<SystemFont> system_fonts;
    bool merged = false;              // system glyphs are in the bakes
};

// Retry an oversized font atlas with bakes for a 540-line stage.
constexpr float kCompactBakeScale = 0.5f;

// Adds the kit's bakes at `scale` for the menu language to `atlas` (the host builds it and makes its texture): Nunito,
// the Arabic or Devanagari glyphs those catalogs are written with, and for a Japanese, Korean, Chinese or Thai menu
// the glyphs of that catalog from the system's font. The language picker includes these languages' names in every
// atlas when their fonts are available. cjk false leaves out the system fonts. max_bake_scale: the
// largest scale the bakes are made at (a larger picture draws them scaled up), 0 the kit's own 1.5. NULL when the
// fonts cannot be made; free the set with kit::FreeFonts.
kit::FontSet *AddMenuFonts(ImFontAtlas *atlas, float scale, bool cjk, MenuFonts *keep, float max_bake_scale = 0);

// Lets the system fonts' files go once the atlas no longer reads them (after its ClearInputData, or with the atlas
// gone): the language names put every CJK font of the system in them, 19 MB on Linux (NotoSansCJK-Regular.ttc) and
// the five files of Windows' fonts, that were otherwise held for the whole game.
void ReleaseFontFiles(MenuFonts *keep);

} // namespace shell
