// The native UI's theme and fonts from the settings (shell_look.h), for the start screen and the in-game overlay.
#include "shell_look.h"

#include "shell_themes.h"

#include <algorithm>
#include <cstring>
#include <iterator>
#include <limits>

extern "C" {
#include "cfg.h"
#include "platform/platform.h"
#include "ui_text.h"
}

// Noto Sans Arabic Medium and the Devanagari syllables (SIL OFL 1.1, ui/fonts/LICENSE-NotoSansArabic.txt and
// LICENSE-NotoSansDevanagari.txt), as ui/menu/menu_look.cpp merges them into the menu's font: the Arabic and Hindi
// catalogs are written with these glyphs (tools/i18n/arabic.py, devanagari.py), and every language list names both in
// their own script. The path is relative to this file: #embed does not search the -I directories.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wc23-extensions" // #embed in C++
static const unsigned char kArabicTtf[] = {
#embed "../../fonts/NotoSansArabic-Medium.ttf"
};
static const unsigned char kDevanagariTtf[] = {
#embed "../../fonts/NotoSansDevanagari-Syllables-Medium.ttf"
};
#pragma clang diagnostic pop
static_assert(sizeof kArabicTtf > 10000, "NotoSansArabic-Medium.ttf not embedded");
static_assert(sizeof kDevanagariTtf > 10000, "NotoSansDevanagari-Syllables-Medium.ttf not embedded");

namespace shell {

namespace {

// The kit's own ranges with Vietnamese (the horned O and U, Latin Extended Additional): a menu language Nunito has.
const ImWchar kLatin[] = {0x0020, 0x017F, 0x01A0, 0x01B0, 0x0218, 0x021B, 0x0400, 0x045F, 0x0490, 0x0491, 0x1EA0, 0x1EF9, 0x2010, 0x2027,
                          0x2030, 0x203A, 0x20AC, 0x20AC, 0x2122, 0x2122, 0x2190, 0x2193, 0};
const ImWchar kArabic[] = {0x060C, 0x060C, 0x061B, 0x061B, 0x061F, 0x061F, 0x0640, 0x0640, 0x066A, 0x066A, 0xFE70, 0xFEFC, 0};
const ImWchar kDevanagari[] = {0xF100, 0xF7FF, 0};

struct LanguageFont {
    const char *lang;
    UiTextId name;
};
constexpr LanguageFont kSystem[] = {
    {"ja", UI_MENU_LANGNAME_JA}, {"ko", UI_MENU_LANGNAME_KO}, {"zh-Hans", UI_MENU_LANGNAME_ZH_HANS},
    {"zh-Hant", UI_MENU_LANGNAME_ZH_HANT}, {"th", UI_MENU_LANGNAME_TH},
};

const ImWchar *NameRanges(ImVector<ImWchar> &ranges, UiTextId name) {
    ImFontGlyphRangesBuilder builder;
    builder.AddText(menu_text(name));
    ranges.clear();
    builder.BuildRanges(&ranges);
    return ranges.Data;
}

void AddSystemRanges(MenuFonts &keep, const LanguageFont &language, bool active) {
    char path[512];
    if (!plat_font_path(language.lang, path, sizeof path)) return;
    auto font = std::find_if(keep.system_fonts.begin(), keep.system_fonts.end(),
                             [&](const MenuFonts::SystemFont &f) { return f.path == path; });
    // Distros commonly supply the four CJK scripts in a single file. Load it once and collect their ranges together.
    if (font == keep.system_fonts.end()) {
        uint64_t size = 0;
        auto *data = plat_file_read(path, &size);
        if (!data || size < 1024 || size > std::numeric_limits<int>::max()) {
            std::free(data);
            return;
        }
        auto &added = keep.system_fonts.emplace_back();
        added.path = path;
        added.data.reset(data);
        added.size = static_cast<size_t>(size);
        font = keep.system_fonts.end() - 1;
    }
    ImFontGlyphRangesBuilder builder;
    if (!font->ranges.empty()) builder.AddRanges(font->ranges.Data);
    builder.AddText(menu_text(language.name));
    if (active)
        for (int id = 0; id < UI_TEXT_COUNT; id++) builder.AddText(ui_text_in(keep.lang, static_cast<UiTextId>(id)));
    font->ranges.clear();
    builder.BuildRanges(&font->ranges);
}

} // namespace

void ReadTheme(kit::Ui &ui, unsigned *seen) {
    const unsigned version = cfg_version();
    if (version == *seen) return;
    *seen = version;
    const char *theme = cfg_value("MKW_UI_THEME"), *contrast = cfg_value("MKW_UI_CONTRAST");
    const kit::Contrast step = !strcmp(contrast, "low")      ? kit::Contrast::Low
                               : !strcmp(contrast, "high")   ? kit::Contrast::High
                               : !strcmp(contrast, "higher") ? kit::Contrast::Higher
                                                             : kit::Contrast::Normal;
    // a mod's theme ("mod:<folder>", shell_themes.h) over the built-in one it names as its base; read again on every
    // settings change, so a theme edited while the screen is open shows at the next change
    kit::ThemeFile file;
    if (!strncmp(theme, "mod:", 4) && LoadModTheme(theme, &file)) {
        ui.theme = kit::MakeTheme(file, step);
        return;
    }
    const kit::Scheme scheme = !strcmp(theme, "dark") ? kit::Scheme::Dark : kit::Scheme::Light;
    ui.theme = kit::Theme(scheme, step);
}

kit::FontSet *AddMenuFonts(ImFontAtlas *atlas, float scale, bool cjk, MenuFonts *keep, float max_bake_scale) {
    keep->lang = menu_lang();
    keep->merged = false;
    kit::FontSpec spec;
    spec.scale = scale;
    spec.atlas = atlas;
    spec.ranges = kLatin;
    spec.display_text = menu_text(UI_LAUNCH_PLAY);
    if (max_bake_scale > 0) spec.max_bake_scale = max_bake_scale;
    const bool arabic = !strcmp(keep->lang, "ar"), hindi = !strcmp(keep->lang, "hi");
    // A full script is only needed for its own catalog. Baking every Hindi syllable in every kit font cost a
    // 4096 x 8192 atlas even in English. Keep just the name's glyphs for the language picker on other menus.
    const ImWchar *ar_ranges = arabic ? kArabic : NameRanges(keep->arabic_name, UI_MENU_LANGNAME_AR);
    const ImWchar *hi_ranges = hindi ? kDevanagari : NameRanges(keep->devanagari_name, UI_MENU_LANGNAME_HI);
    spec.fallbacks.push_back({{kArabicTtf, sizeof kArabicTtf}, ar_ranges, 1.3f, 0.12f});
    spec.fallbacks.push_back({{kDevanagariTtf, sizeof kDevanagariTtf}, hi_ranges, 1.15f, 0.12f});
    if (hindi) spec.max_bake_scale = std::min(spec.max_bake_scale, 1.0f);

    keep->system_fonts.clear();
    if (cjk) {
        const LanguageFont *active = std::find_if(std::begin(kSystem), std::end(kSystem),
                                                  [&](const LanguageFont &language) { return !strcmp(language.lang, keep->lang); });
        if (active != std::end(kSystem)) {
            // Merge the active catalog first so the other names' fonts cannot replace its glyphs.
            AddSystemRanges(*keep, *active, true);
            spec.max_bake_scale = std::min(spec.max_bake_scale, 1.0f);
        }
        for (const LanguageFont &language : kSystem)
            if (&language != active) AddSystemRanges(*keep, language, false);
        for (const auto &font : keep->system_fonts)
            spec.fallbacks.push_back({{font.data.get(), font.size}, font.ranges.Data});
        keep->merged = !keep->system_fonts.empty();
    }
    return kit::BuildFonts(spec);
}

void ReleaseFontFiles(MenuFonts *keep) {
    keep->system_fonts.clear();
    keep->system_fonts.shrink_to_fit();
}

} // namespace shell
