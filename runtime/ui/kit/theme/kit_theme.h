// The UI kit's design tokens: colours (light / dark, four contrast steps), metrics, type scale and motion, in stage
// units (the stage is 1080 units high whatever the window; scale = pixel height / 1080).
// The structure and most sizes are ported from MKWMP (github.com/anarqz/mkwmp, launcher/src/Mkwmp.App/Themes/Palette.cs,
// Typography.xaml, Controls.xaml and Controls/Buttons.cs GeneratedArt, commit 77bbef6), released under MIT in this repo by its
// author. The look is ours: leaning panels with straight corners, and the accent filled in only where the focus is.
#pragma once

#include <cstdint>

namespace kit {

enum class Scheme : uint8_t { Light, Dark };
enum class Contrast : uint8_t { Low, Normal, High, Higher }; // 0.6, 1.0, 1.5, 2.0

// Every colour is 0xAARRGGBB, as the palette files write them.
struct Palette {
    uint32_t background;  // page, sheets, panels
    uint32_t surface;     // cards, text boxes
    uint32_t surface_alt; // quiet cards
    uint32_t modal;       // the modal card
    uint32_t text, text_muted, text_faint;
    uint32_t accent, accent_soft, on_accent;
    uint32_t rule; // 1.5-unit rules
    uint32_t bar;  // the 5 x 34 bar of a section header
    uint32_t good, warn, bad;
    uint32_t dim;        // the scrim behind layers
    uint32_t focus_fill; // the card under the focus ring
    uint32_t track;      // switch, slider and progress tracks
    uint32_t knob;
    uint32_t hover, pressed; // pointer feedback, washes over a surface
    uint32_t glyph, on_glyph; // hint discs and their letters
    uint32_t toast;
    uint32_t outline; // control outlines (2.5 units)
};

// Home's own sizes: the top bar's chips (player, update, mods), the grid (Play's panel and the entries beside it), and the
// status line and the small buttons under it. Icons sit centred in their disc.
struct HomeMetrics {
    float chip = 80, chip_pad = 14, chip_disc = 56, chip_icon = 36, chip_gap = 16, chip_end = 28;
    float grid_top = 156, grid_bottom = 750, grid_split = 0.5f, grid_gap = 24, flag = 76, flag_gap = 34;
    float button = 84, button_gap = 12, button_icon = 46, buttons_top = 852;
    float chip_text = 420, update_text = 520, update_pad = 24; // widest texts; the update chip has an icon and no disc
    float badge = 36, badge_text = 22, badge_pad = 14, dot = 8;
    float status = 62, status_cy = 801, status_text = 27, status_text_max = 1400, status_pad = 18, status_mark = 30, status_chevron = 26;
};

// The face buttons' letters, in the order a pad gives them, on a dark disc and on a light one: the consoles' own colours,
// the same in every palette.
inline constexpr struct PadColours {
    uint32_t xbox[2][4] = {{0xFF7DDB5B, 0xFFFF6A5E, 0xFF5CABFF, 0xFFFFCB3D}, {0xFF1B7A2A, 0xFFC4261C, 0xFF1A5DC2, 0xFF8F5C00}};
    uint32_t ps[2][4] = {{0xFF8FB8FF, 0xFFFF6A5E, 0xFFFF8FE8, 0xFF52DDAE}, {0xFF2F55B8, 0xFFC4261C, 0xFFB02E97, 0xFF0A7A60}};
} kPadColours;

// Sizes in stage units.
struct Metrics {
    float stage_height = 1080, min_stage_width = 1600; // a narrower window scales by its width instead
    float row = 104, header = 126, hint_bar = 112, top_bar = 188, margin = 72;
    float row_pad = 20, row_focus_grow = 10; // the focus card is 10 wider than its row on each side
    float tile = 372, tile_gap = 28, tile_wide = 661;
    float button_height = 88, button_min_width = 280, button_pad = 44;
    float sidebar = 520, sidebar_item = 110, sidebar_edge = 130, sidebar_fade = 120;
    float modal_width = 1080, toast_width = 640, toast_top = 40, toast_right = 48, toast_gap = 14;
    float outline = 2.5f, rule = 1.5f;
    float spinner = 44;
    float radius_control = 3, radius_card = 4, radius_tile = 4, radius_toast = 4, radius_sheet = 0;
    float radius_ring_tile = 6;
    float ring = 5, ring_tile = 6;
    float ring_gradient = 0; // 0: the focus in the accent colour, still (#1147); 1: a turning gradient ring round it
    float slant = 0.18f;     // how far a panel leans, per unit of its height (0: upright)
    float focus_bar = 10;    // the accent's bar at the left of the focused row
    float tap_slop = 10; // a press that stays within it is a tap and acts on release; past it, a drag
};

// Font sizes (the em, in stage units). A line of Nunito is 1.364 em high.
struct TypeScale {
    float display = 56; // ExtraBold
    float title = 42;   // SemiBold (a page header: Regular)
    float heading = 34; // SemiBold
    float body = 30, body_line = 42;
    float caption = 25, caption_line = 36;
    float small = 21; // the smallest allowed
    float row = 32, hint = 34, section = 28, button = 30;
    float toast_title = 28, toast_body = 24, toast_body_line = 32;
    float tile_title = 38, tile_subtitle = 23;
    float huge = 170; // Play on the home (FontSet.display)
};

// Durations in milliseconds.
struct Motion {
    float ring_turn = 5000, ring_in = 140;
    float page_slide = 220, page_fade = 180; // cubic out
    float modal_backdrop = 140, modal_fade = 160, modal_scale = 200;
    float panel_in = 240, panel_out = 180; // cubic out in, cubic in out
    float toast_in = 240, toast_fade = 200, toast_out = 220, toast_gone = 260;
    float tile_pop = 130, switch_knob = 120, spinner_turn = 900;
    float repeat_first = 340, repeat_slow = 95, repeat_fast = 48, repeat_ramp = 1500; // a held direction
    float scroll_glide = 45; // the scroll spring's time constant
};

struct Theme {
    Scheme scheme = Scheme::Light;
    Contrast contrast = Contrast::Normal;
    Palette pal{};
    Metrics m;
    HomeMetrics home;
    TypeScale type;
    Motion motion;

    Theme() : Theme(Scheme::Light, Contrast::Normal) {}
    Theme(Scheme scheme, Contrast contrast);
};

// The palette files' colours (the Normal step).
Palette BasePalette(Scheme scheme);
float ContrastFactor(Contrast contrast);
// The palette at a contrast factor: every raised surface and line stands `factor` times as far from the background
// (the background moves instead where a channel would leave 0..255), the washes' opacity is scaled, and the text
// colours are pushed toward black or white until they reach 4.5:1 (WCAG AA) on every surface. The accent never moves.
Palette DerivePalette(const Palette &base, double factor);
double Luminance(uint32_t argb);                  // WCAG 2 relative luminance
double ContrastRatio(uint32_t a, uint32_t b);     // 1..21

// The stage for a target of `px_w` x `px_h` pixels: 1080 units high, never narrower than 1600 (then it scales by width).
struct Stage {
    float scale = 1;            // pixels per unit
    float w = 1920, h = 1080;   // units
};
Stage FitStage(float px_w, float px_h, const Metrics &m = Metrics());

// Generated art: a tile's gradient (top left to bottom right) and a name's disc colour, stable for a seed.
// "#0".."#7" picks one of the eight gradients directly.
struct Gradient {
    uint32_t from, to;
};
uint32_t Fnv1a(const char *text);
Gradient TileGradient(const char *seed);
uint32_t DiscColour(const char *name);

constexpr uint32_t kTintOrange = 0xFFF08A1A; // the disc under a mod's own icon in the home's top bar

} // namespace kit
