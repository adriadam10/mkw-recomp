// HDrumble subpage opened from the Controls tab.
// Draws a layered controller picture in the right description pane highlighting the part for the focused/hovered row,
// and renders the exact row list produced by the pure C table hdrumble_rows() (runtime/ui/menu/hdrumble_rows.c).
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "imgui.h"
#include "ui/menu/hdrumble_page.h"
#include "ui/menu/hdrumble_rows.h"
#include "ui/menu/option_rows.h"
#include "ui/menu/settings_tabs.h"

extern "C" {
#include "cfg.h"
#include "input.h"
#include "platform/platform.h"
#include "plugin/plugin.h"
#include "renhdrum_host.h"
#include "ui/overlay/overlay.h"
#include "ui_text.h"
}

#ifdef _WIN32
#include <zstd.h>
#include "renhdrum.h"
#include "hd_pad_art.inc"   // build/obj*/rt, drawn by tools/build/pad_art.py

static int g_hd_view;         // 0 = Controls tab, 1 = HDrumble main, 2 = HDrumble Advanced
static int g_hl_part;         // highlighted part from previous frame
static int g_hl_hover;        // hovered row highlight collected this frame
static bool g_hl_hover_seen;
static int g_hl_focus;        // focused row highlight collected this frame
static bool g_hl_focus_seen;
static int g_side_pad = -1;   // pad kind for opt_side callback
static int g_side_part;       // highlighted part for opt_side callback
static bool g_reset_popup;    // confirmation popup is currently open
static int g_reset_closed = -1;   // the frame it closed in: the key that closed it is not also the page's Back

static struct {
    bool active;
    char page;
    int pad;
    char code[32];
} g_test_hd;

enum { kHdPadArtCount = (int)(sizeof(kHdPadArt) / sizeof(kHdPadArt[0])) };
static struct {
    uint32_t handle;
    bool tried;
} g_pad_tex[kHdPadArtCount];

uint8_t *hd_pad_art_decode(const char *name, int *w_out, int *h_out) {
    if (!name || !name[0]) return nullptr;
    int idx = -1;
    for (int i = 0; i < kHdPadArtCount; i++) {
        if (!strcmp(kHdPadArt[i].name, name)) {
            idx = i;
            break;
        }
    }
    if (idx < 0) return nullptr;
    const HdPadArt &art = kHdPadArt[idx];
    size_t raw_n = (size_t)art.w * (size_t)art.h * 4u;
    uint8_t *px = (uint8_t *)malloc(raw_n);
    if (!px) return nullptr;
    size_t got = ZSTD_decompress(px, raw_n, art.z, art.z_n);
    if (got != raw_n) {
        free(px);
        return nullptr;
    }
    if (w_out) *w_out = (int)art.w;
    if (h_out) *h_out = (int)art.h;
    return px;
}

ImTextureID hd_pad_tex(const char *name) {
    if (!name || !name[0]) return (ImTextureID)0;
    int idx = -1;
    for (int i = 0; i < kHdPadArtCount; i++) {
        if (!strcmp(kHdPadArt[i].name, name)) {
            idx = i;
            break;
        }
    }
    if (idx < 0) return (ImTextureID)0;
    if (!g_pad_tex[idx].tried) {
        g_pad_tex[idx].tried = true;
        int w = 0, h = 0;
        uint8_t *px = hd_pad_art_decode(kHdPadArt[idx].name, &w, &h);
        if (!px) return (ImTextureID)0;
        g_pad_tex[idx].handle = plugin_texture_create(w, h, px, w * 4, 0);
        free(px);
    }
    if (!g_pad_tex[idx].handle) return (ImTextureID)0;
    return (ImTextureID)plugins_overlay_texture_id(g_pad_tex[idx].handle);
}

void hdrumble_tex_reset(void) {
    for (int i = 0; i < kHdPadArtCount; i++) {
        if (g_pad_tex[i].handle) plugin_texture_destroy(g_pad_tex[i].handle);
        g_pad_tex[i].handle = 0;
        g_pad_tex[i].tried = false;
    }
}

enum {
    HL_NONE = 0,
    HL_GRIPS,
    HL_TRIGGERS,
    HL_SPEAKER,
    HL_ALL,
};

bool hdrumble_subpage_open(void) { return g_hd_view != 0; }

void hdrumble_subpage_close(void) {
    g_hd_view = 0;
    g_hl_part = HL_NONE;
    g_hl_hover = HL_NONE;
    g_hl_hover_seen = false;
    g_hl_focus = HL_NONE;
    g_hl_focus_seen = false;
    g_reset_popup = false;
}

void hdrumble_subpage_show(int view) {
    g_hd_view = (view == 1 || view == 2) ? view : 0;
    g_hl_part = HL_NONE;
    g_hl_hover = HL_NONE;
    g_hl_hover_seen = false;
    g_hl_focus = HL_NONE;
    g_hl_focus_seen = false;
    g_reset_popup = false;
    if (g_hd_view) opt_focus_first();
}

bool hdrumble_subpage_back(void) {
    if (g_reset_popup || g_reset_closed == ImGui::GetFrameCount()) return true;
    if (g_hd_view == 2) {
        g_hd_view = 1;
        g_hl_part = HL_NONE;
        opt_focus_key("##hdr_advanced");
        return true;
    }
    if (g_hd_view == 1) {
        g_hd_view = 0;
        g_hl_part = HL_NONE;
        opt_focus_key("##open_hdrumble");
        return true;
    }
    return false;
}

bool hdrumble_modal(void) { return g_hd_view != 0 || g_reset_popup; }

static int hd_part_of(const char *code) {
    if (!code) return HL_NONE;
    if (!strcmp(code, "vibration") || !strcmp(code, "strength") || !strcmp(code, "low_boost")) return HL_GRIPS;
    if (!strcmp(code, "trigger") || !strcmp(code, "sensitivity")) return HL_TRIGGERS;
    if (!strcmp(code, "speaker") || !strcmp(code, "volume")) return HL_SPEAKER;
    if (!strcmp(code, "hd") || !strcmp(code, "test")) return HL_ALL;
    return HL_NONE;
}

static void hd_note_highlight_part(int p) {
    if (ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled)) {
        g_hl_hover_seen = true;
        g_hl_hover = p;
    }
    if (ImGui::IsItemFocused()) {
        g_hl_focus_seen = true;
        g_hl_focus = p;
    }
}

static void hd_note_highlight(const char *code) { hd_note_highlight_part(hd_part_of(code)); }

static int hd_part_of_opt_key(const char *key) {
    if (!key) return HL_NONE;
    if (!strncmp(key, "dualsense_speaker_", 18)) return HL_SPEAKER;
    if (strstr(key, "trigger")) return HL_TRIGGERS;
    return HL_GRIPS;
}

static const char *hd_part_name(int p) {
    switch (p) {
    case HL_GRIPS: return "grips";
    case HL_TRIGGERS: return "triggers";
    case HL_SPEAKER: return "speaker";
    case HL_ALL: return "all";
    default: return "";
    }
}

const char *hdrumble_row_part(const char *id) {
    if (!id || !id[0]) return "";
    if (!strcmp(id, "##hdr_vibration")) return hd_part_name(hd_part_of("vibration"));
    if (!strcmp(id, "##hdr_hd_plus")) return hd_part_name(hd_part_of("hd"));
    if (!strcmp(id, "##hdr_test")) return hd_part_name(hd_part_of("test"));
    if (!strcmp(id, "##hdr_advanced")) return hd_part_name(hd_part_of("advanced"));
    if (!strcmp(id, "##hdr_reset")) return hd_part_name(hd_part_of("reset"));
    if (!strncmp(id, "##hdr_opt_", 10)) return hd_part_name(hd_part_of_opt_key(id + 10));
    return "";
}

enum {
    HD_DEV_SWITCH = 1u,
    HD_DEV_DUALSENSE = 2u,
    HD_DEV_XBOX = 4u,
    HD_DEV_STEAM = 8u,
    HD_DEV_DS4 = 16u,
    HD_DEV_FLYDIGI = 32u,
    HD_LINK_USB = 1,
    HD_LINK_BT = 2,
};

static uint32_t hd_dev_for_pad(int pad) {
    switch (pad) {
    case HDR_PAD_SWITCH: return HD_DEV_SWITCH;
    case HDR_PAD_DUALSENSE: return HD_DEV_DUALSENSE;
    case HDR_PAD_XBOX:
    case HDR_PAD_XBOX360: return HD_DEV_XBOX;
    case HDR_PAD_STEAM: return HD_DEV_STEAM;
    case HDR_PAD_DS4: return HD_DEV_DS4;
    case HDR_PAD_FLYDIGI: return HD_DEV_FLYDIGI;
    default: return 0;
    }
}

static const char *hd_art_family(int pad) {
    switch (pad) {
    case HDR_PAD_DUALSENSE:
    case HDR_PAD_DS4: return "ds";
    case HDR_PAD_XBOX:
    case HDR_PAD_XBOX360:
    case HDR_PAD_FLYDIGI: return "xb";
    default: return "sw";
    }
}

static const char *hd_pad_short_name(int pad, const char *sdl_name) {
    switch (pad) {
    case HDR_PAD_DUALSENSE: return "DualSense";
    case HDR_PAD_XBOX:
    case HDR_PAD_XBOX360: return "Xbox controller";
    case HDR_PAD_FLYDIGI: return "Flydigi Apex 5";
    case HDR_PAD_SWITCH:
        if (sdl_name && *sdl_name && !strstr(sdl_name, "Pro Controller")) return sdl_name;
        return "Switch Pro Controller";
    case HDR_PAD_DS4: return "DualShock 4";
    case HDR_PAD_STEAM: return "Steam Controller";
    default: return (sdl_name && *sdl_name) ? sdl_name : "Controller";
    }
}

static void hd_format_status(int pad, int link, const char *sdl_name, char *out, size_t cap, bool *ok_out) {
    if (pad < 0) {
        snprintf(out, cap, "%s", menu_text(UI_MENU_HD_NO_CONTROLLER));
        if (ok_out) *ok_out = false;
        return;
    }
    const char *name = hd_pad_short_name(pad, sdl_name);
    if (link == HD_LINK_USB)
        snprintf(out, cap, "%s \xC2\xB7 %s", name, menu_text(UI_MENU_HD_USB));
    else if (link == HD_LINK_BT)
        snprintf(out, cap, "%s \xC2\xB7 %s", name, menu_text(UI_MENU_HD_BT));
    else
        snprintf(out, cap, "%s", name);
    if (ok_out) *ok_out = true;
}

const char *hdrumble_code_row_id(int pad, const char *code) {
    if (!code || !*code) return "";
    if (!strcmp(code, "vibration")) return "##hdr_vibration";
    if (!strcmp(code, "strength")) {
        static char id[48];
        snprintf(id, sizeof id, "##hdr_opt_%s", hdrumble_strength_key(pad));
        return id;
    }
    if (!strcmp(code, "hd")) return "##hdr_hd_plus";
    if (!strcmp(code, "trigger")) return "##hdr_opt_trigger_strength";
    if (!strcmp(code, "speaker")) return "##hdr_opt_dualsense_speaker_taps";
    if (!strcmp(code, "volume")) return "##hdr_opt_dualsense_speaker_taps_volume";
    if (!strcmp(code, "test")) return "##hdr_test";
    if (!strcmp(code, "advanced")) return "##hdr_advanced";
    if (!strcmp(code, "sensitivity")) return "##hdr_opt_trigger_sensitivity";
    if (!strcmp(code, "low_boost")) return "##hdr_opt_low_boost";
    if (!strcmp(code, "reset")) return "##hdr_reset";
    return "";
}

static void hd_focus_code(int pad, const char *code) {
    const char *id = hdrumble_code_row_id(pad, code);
    if (id[0]) opt_focus_key(id);
}

void hdrumble_test_apply(char page, int pad, const char *code) {
    g_test_hd.active = true;
    g_test_hd.page = page;
    g_test_hd.pad = pad;
    snprintf(g_test_hd.code, sizeof g_test_hd.code, "%s", code ? code : "");
    g_hl_part = HL_NONE;
    g_hl_hover = HL_NONE;
    g_hl_hover_seen = false;
    g_hl_focus = HL_NONE;
    g_hl_focus_seen = false;
    g_reset_popup = false;
    if (page == 'e') {
        g_hd_view = 0;
        opt_focus_key("##open_hdrumble");
    } else if (page == 'm') {
        g_hd_view = 1;
        hd_focus_code(pad, code);
    } else if (page == 'a') {
        g_hd_view = 2;
        hd_focus_code(pad, code);
    }
}

void hdrumble_test_clear(void) {
    g_test_hd.active = false;
    g_test_hd.page = 0;
    g_test_hd.pad = -1;
    g_test_hd.code[0] = 0;
}

const char *hdrumble_test_row_id(void) {
    if (!g_test_hd.active) return "";
    if (g_test_hd.page == 'e') return "##open_hdrumble";
    return hdrumble_code_row_id(g_test_hd.pad, g_test_hd.code);
}

void hdrumble_status_info(int *pad_kind, const char **art_family, char *status_out, size_t status_cap,
                          bool *connected) {
    int pk = -1, is_bt = 0;
    char pad_name[128] = "";
    int active_link = 0;
    if (g_test_hd.active) {
        pk = g_test_hd.pad;
        active_link = pk >= 0 ? HD_LINK_USB : 0;
    } else {
        input_hd_pad_info(&pk, &is_bt, pad_name, sizeof pad_name);
        active_link = pk >= 0 ? (is_bt ? HD_LINK_BT : HD_LINK_USB) : 0;
    }
    bool ok = false;
    if (status_out && status_cap > 0)
        hd_format_status(pk, active_link, pad_name, status_out, status_cap, &ok);
    else
        ok = pk >= 0;
    if (pad_kind) *pad_kind = pk;
    if (art_family) *art_family = pk >= 0 ? hd_art_family(pk) : "sw";
    if (connected) *connected = ok;
}

static void hd_draw_side(float width, float max_h) {
    if (g_side_pad < 0 || width <= 0.0f || max_h <= 0.0f) return;
    float w = width;
    float h = w * (480.0f / 690.0f);
    if (h > max_h) {
        h = max_h;
        w = h * (690.0f / 480.0f);
    }
    ImVec2 p = ImGui::GetCursorScreenPos();
    float ox = p.x + (width - w) * 0.5f;
    float oy = p.y;
    ImGui::Dummy(ImVec2(width, h));

    ImDrawList *dl = ImGui::GetWindowDrawList();
    const char *fam = hd_art_family(g_side_pad);
    auto draw_layer = [&](const char *suffix) {
        char name[48];
        snprintf(name, sizeof name, "hdpad:%s_%s", fam, suffix);
        ImTextureID tex = hd_pad_tex(name);
        if (tex) dl->AddImage(tex, ImVec2(ox, oy), ImVec2(ox + w, oy + h));
    };
    draw_layer("base");
    if (g_side_part == HL_GRIPS || g_side_part == HL_ALL) draw_layer("grips");
    if (g_side_part == HL_TRIGGERS || g_side_part == HL_ALL) draw_layer("triggers");
    if (g_side_part == HL_SPEAKER || g_side_part == HL_ALL) draw_layer("speaker");
}

// A slider's new value waits here while it still moves: RenHDrum writes renhdrum.ini on every change of an option. It goes
// out with the menu's own delayed save (opt_save_tick calls hdrumble_save): a moment after the last step, or as the menu closes.
struct PendOpt {
    char key[48];   // "" none
    int value;
};
static PendOpt g_pend_opt;
static PlatMutex g_pend_lock = PLAT_MUTEX_INIT;   // opt_save_tick also runs on the thread that hides a plugin's overlay

static PendOpt hd_pend_take(void) {
    plat_mutex_lock(&g_pend_lock);
    PendOpt p = g_pend_opt;
    g_pend_opt.key[0] = 0;
    plat_mutex_unlock(&g_pend_lock);
    return p;
}

void hdrumble_save(void) {
    PendOpt p = hd_pend_take();
    if (p.key[0]) renhdrum_option_set(p.key, p.value);
}

static void hd_option_get(const char *key, int *out) {
    plat_mutex_lock(&g_pend_lock);
    bool waits = !strcmp(g_pend_opt.key, key);
    if (waits) *out = g_pend_opt.value;
    plat_mutex_unlock(&g_pend_lock);
    if (!waits) renhdrum_option_get(key, out);
}

static void hd_option_slide(const char *key, int value) {
    PendOpt p = hd_pend_take();
    if (p.key[0] && strcmp(p.key, key)) renhdrum_option_set(p.key, p.value);   // another slider's goes out first
    snprintf(p.key, sizeof p.key, "%s", key);
    p.value = value;
    plat_mutex_lock(&g_pend_lock);
    g_pend_opt = p;
    plat_mutex_unlock(&g_pend_lock);
    opt_save_soon();
}

// MKW_RENHDRUM was changed: at once when renhdrum.dll is loaded, and the start screen loads it
static void hd_vibration_apply(void) {
    int on = cfg_bool("MKW_RENHDRUM") != 0;
    if (renhdrum_loaded()) renhdrum_set_enabled(on);
    else if (on && opt_start_screen()) input_hd_start_now();
}

static bool hd_is_core_option_key(const char *key) {
    if (!key) return false;
    return strcmp(key, "enable_hd_rumble") != 0 &&
           strcmp(key, "dualsense_haptics") != 0 &&
           strcmp(key, "dualsense_hd_haptics") != 0 &&
           strcmp(key, "dualsense_hd_triggers") != 0 &&
           strcmp(key, "dualsense_volume") != 0 &&
           strcmp(key, "dualsense_speaker_taps") != 0 &&
           strcmp(key, "dualsense_speaker_taps_volume") != 0 &&
           strcmp(key, "dualsense_trigger_strength") != 0 &&
           strcmp(key, "flydigi_triggers") != 0 &&
           strcmp(key, "trigger_strength") != 0 &&
           strcmp(key, "trigger_sensitivity") != 0 &&
           strcmp(key, "low_boost") != 0 &&
           strcmp(key, "gain") != 0 &&
           strcmp(key, "xbox_strength") != 0 &&
           strcmp(key, "ds4_strength") != 0;
}

static void hd_draw_core_opt(const RenHdcOption *opt, uint32_t active_dev, int active_link,
                             bool master_off, const char *master_note, const char *label_override = nullptr,
                             const char *help_override = nullptr, const char *zero_text = nullptr,
                             int max_override = -1, int def_override = -1, int step_override = -1) {
    if (!opt || !opt->key) return;
    int opt_min = opt->min;
    int opt_max = max_override >= 0 ? max_override : opt->max;
    int opt_def = def_override >= 0 ? def_override : opt->def;
    int opt_step = step_override > 0 ? step_override : (opt->step > 0 ? opt->step : 1);
    int val = opt_def;
    if (!g_test_hd.active) hd_option_get(opt->key, &val);
    if (val < opt_min) val = opt_min;
    if (val > opt_max) val = opt_max;

    const bool slider = opt->kind != 0 && !(opt->kind == 2 && opt->choices && *opt->choices);
    bool disabled = master_off;
    const char *dnote = master_off ? master_note : nullptr;
    if (!disabled && active_dev != 0 && (opt->devices & active_dev) != 0 &&
        opt->link != 0 && opt->link != active_link) {
        disabled = true;
        dnote = menu_text(active_link == HD_LINK_USB ? UI_MENU_HD_WRONG_LINK_USB : UI_MENU_HD_WRONG_LINK_BT);
    }

    char vbuf[96] = "";
    char def_buf[128] = "";
    const char *choice_ptrs[16] = {};
    int n_choices = 0;
    char choice_buf[256] = "";
    OptRowLook look;
    if (opt->kind == 0) {
        snprintf(vbuf, sizeof vbuf, "%s", menu_text(val ? UI_MENU_ON : UI_MENU_OFF));
        look.toggle = val ? 1 : 0;
        snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT),
                 menu_text(opt_def ? UI_MENU_ON : UI_MENU_OFF));
        look.def_text = def_buf;
    } else if (opt->kind == 2 && opt->choices && *opt->choices) {
        snprintf(choice_buf, sizeof choice_buf, "%s", opt->choices);
        for (char *p = choice_buf; *p && n_choices < 16;) {
            choice_ptrs[n_choices++] = p;
            char *bar = strchr(p, '|');
            if (!bar) break;
            *bar = 0;
            p = bar + 1;
        }
        int ci = (val >= 0 && val < n_choices) ? val : 0;
        snprintf(vbuf, sizeof vbuf, "%s", n_choices > 0 ? choice_ptrs[ci] : "");
        look.arrows = true;
        if (n_choices > 0 && opt_def >= 0 && opt_def < n_choices) {
            snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT), choice_ptrs[opt_def]);
            look.def_text = def_buf;
        }
    } else {
        if (zero_text && val == 0) snprintf(vbuf, sizeof vbuf, "%s", zero_text);
        else snprintf(vbuf, sizeof vbuf, "%d %%", val);
        look.arrows = true;
        if (opt_max > 0) {
            // A range far beyond the default (gain goes to 1000 %) would leave the bar almost empty at 100 %: the bar
            // then ends at twice the default and stays full above it; the number still tells the value.
            int top = opt_def > 0 && opt_max > opt_def * 2 ? opt_def * 2 : opt_max;
            float f = (float)val / (float)top;
            float t = (float)opt_def / (float)top;
            look.frac = f < 0.0f ? 0.0f : (f > 1.0f ? 1.0f : f);
            look.tick = t < 0.0f ? 0.0f : (t > 1.0f ? 1.0f : t);
        }
        if (zero_text && opt_def == 0) {
            snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT), zero_text);
        } else {
            char pct[32];
            snprintf(pct, sizeof pct, "%d %%", opt_def);
            snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT), pct);
        }
        look.def_text = def_buf;
    }

    char id[96];
    snprintf(id, sizeof id, "##hdr_opt_%s", opt->key);
    if (disabled) opt_disable_next_text(dnote ? dnote : menu_text(UI_MENU_OFF));
    bool held = false;
    const char *label = label_override ? label_override : (opt->label && *opt->label ? opt->label : opt->key);
    const char *desc = help_override ? help_override : (opt->help && *opt->help ? opt->help : label);
    if (opt_sinking()) {
        MkwSettingRow mr;
        char idx_vals[16][12];
        const char *idx_ptrs[16] = {};
        char num_val[24] = "";
        if (opt->kind == 0) {
            opt_sink_blank(mr, MKW_SET_TOGGLE);
            mr.value = val ? "1" : "0";
            mr.def = opt_def ? 1 : 0;
            if ((val ? 1 : 0) == mr.def) mr.flags |= MKW_SETF_DEFAULT;
        } else if (opt->kind == 2 && n_choices > 0) {
            opt_sink_blank(mr, MKW_SET_CHOICE);
            for (int i = 0; i < n_choices; i++) {
                snprintf(idx_vals[i], sizeof idx_vals[i], "%d", i);
                idx_ptrs[i] = idx_vals[i];
            }
            int ci = (val >= 0 && val < n_choices) ? val : 0;
            mr.value = idx_vals[ci];
            mr.n_choices = n_choices;
            mr.current = ci;
            mr.def = (opt_def >= 0 && opt_def < n_choices) ? opt_def : -1;
            mr.choice_values = idx_ptrs;
            mr.choice_names = choice_ptrs;
            if (ci == mr.def) mr.flags |= MKW_SETF_DEFAULT;
        } else {
            opt_sink_blank(mr, MKW_SET_SLIDER);
            snprintf(num_val, sizeof num_val, "%d", val);
            mr.value = num_val;
            mr.num = (double)val;
            mr.lo = (double)opt_min;
            mr.hi = (double)opt_max;
            mr.step = (double)opt_step;
            mr.def = opt_def;
            mr.auto_start = (double)opt_min;
            mr.fmt = "%.0f %%";
            if (val == opt_def) mr.flags |= MKW_SETF_DEFAULT;
        }
        mr.id = id;
        mr.label = label;
        mr.desc = desc;
        mr.value_text = vbuf;
        const char *in = opt_sink_row(mr);
        if (!in || g_test_hd.active) return;
        int nv = val;
        if (opt->kind == 0) {
            if (!strcmp(in, "0")) nv = 0;
            else if (!strcmp(in, "1")) nv = 1;
            else { opt_sink_refuse(); return; }
        } else if (opt->kind == 2 && n_choices > 0) {
            char *end = nullptr;
            long x = strtol(in, &end, 10);
            if (!*in || *end || x < 0 || x >= n_choices) { opt_sink_refuse(); return; }
            nv = (int)x;
        } else {
            char *end = nullptr;
            double x = strtod(in, &end);
            if (!*in || *end || !isfinite(x)) { opt_sink_refuse(); return; }
            double stepped = round(x / opt_step) * opt_step;
            if (stepped < opt_min) stepped = opt_min;
            if (stepped > opt_max) stepped = opt_max;
            nv = (int)lround(stepped);
        }
        if (nv != val) {
            if (slider) hd_option_slide(opt->key, nv);
            else renhdrum_option_set(opt->key, nv);
            opt_sink_changed();
        }
        return;
    }
    int step = opt_look_row(id, label, vbuf, desc, look, &held);
    if (step == 0 || disabled || g_test_hd.active) return;

    int nv = val;
    if (opt->kind == 0) {
        nv = val ? 0 : 1;
    } else if (opt->kind == 2 && n_choices > 0) {
        if (step == 2) nv = (val + 1) % n_choices;
        else if (step < 0) nv = val > 0 ? val - 1 : 0;
        else nv = val + 1 < n_choices ? val + 1 : n_choices - 1;
    } else {
        int mult = (held && (opt_max - opt_min) > 40 * opt_step) ? 10 : 1;
        if (step == 2) nv = val + opt_step > opt_max ? opt_min : val + opt_step;
        else nv = val + step * opt_step * mult;
        if (nv < opt_min) nv = opt_min;
        if (nv > opt_max) nv = opt_max;
    }
    if (nv == val) return;
    if (slider) hd_option_slide(opt->key, nv);
    else renhdrum_option_set(opt->key, nv);
}

static const RenHdcOption *hd_find_opt(int count, const char *key) {
    for (int i = 0; i < count; i++) {
        const RenHdcOption *o = renhdrum_option_at(i);
        if (o && o->key && strcmp(o->key, key) == 0) return o;
    }
    return nullptr;
}

static const RenHdcOption *hd_opt_or_test(int count, const char *key, const HdrRow *r, RenHdcOption *scratch) {
    const RenHdcOption *o = hd_find_opt(count, key);
    if (o || !g_test_hd.active || !r) return o;
    memset(scratch, 0, sizeof *scratch);
    scratch->key = key;
    bool choice = !strcmp(key, "trigger_sensitivity");
    scratch->kind = choice ? 2 : r->max > 1 ? 1 : 0;
    scratch->choices = choice ? "Low|Normal|High" : "";   // as the DLL lists them
    scratch->def = r->def;
    scratch->min = r->min;
    scratch->max = r->max;
    scratch->step = r->step;
    scratch->label = menu_text(r->label);
    scratch->help = menu_text(r->help);
    return scratch;
}

static HdrState hd_current_state(int pad, int is_bt) {
    HdrState s = {};
    s.pad = pad >= 0 ? pad : HDR_PAD_DUALSENSE;
    s.vibration = cfg_bool("MKW_RENHDRUM") != 0;
    int hd_plus = 1, trig_str = 100, speaker = 1;
    renhdrum_option_get("dualsense_hd_haptics", &hd_plus);
    hd_option_get("trigger_strength", &trig_str);
    s.hd_plus = hd_plus != 0;
    s.trigger_strength = trig_str;
    renhdrum_option_get("dualsense_speaker_taps", &speaker);
    s.speaker = speaker != 0;
    s.bluetooth = is_bt != 0;
    return s;
}

void hdrumble_reset_all(void) {
    hd_pend_take();
    renhdrum_option_reset();
}

static void hd_draw_reset_popup(void) {
    if (g_test_hd.active || opt_sinking()) return;
    ImGui::SetNextWindowPos(ImGui::GetMainViewport()->GetCenter(), ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    if (ImGui::BeginPopupModal("##hdr_reset_confirm", nullptr,
                               ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize)) {
        g_reset_popup = true;
        ImGui::TextUnformatted(menu_text(UI_MENU_HD_RESET_CONFIRM));
        ImGui::Spacing();
        const char *yes = menu_text(UI_MENU_HD_RESET_YES), *no = menu_text(UI_MENU_HD_RESET_NO);
        const ImGuiStyle &st = ImGui::GetStyle();
        float bw = fmaxf(ImGui::CalcTextSize(yes).x, ImGui::CalcTextSize(no).x) + st.FramePadding.x * 4;
        bool close = ImGui::Button(no, ImVec2(bw, 0));
        if (ImGui::IsWindowAppearing()) ImGui::SetItemDefaultFocus();
        ImGui::SameLine();
        if (ImGui::Button(yes, ImVec2(bw, 0))) {
            hdrumble_reset_all();
            close = true;
        }
        if (ImGui::IsKeyPressed(ImGuiKey_Escape, false) || ImGui::IsKeyPressed(ImGuiKey_GamepadFaceRight, false))
            close = true;
        if (close) {
            ImGui::CloseCurrentPopup();
            g_reset_popup = false;
            g_reset_closed = ImGui::GetFrameCount();
            opt_focus_key("##hdr_reset");
        }
        ImGui::EndPopup();
    } else {
        g_reset_popup = false;
    }
}

static void hd_draw_table_row(const HdrRow *r, const HdrState &st, int opt_n,
                              uint32_t active_dev, int active_link) {
    if (!r || !r->code) return;
    const char *label = menu_text(r->label), *help = menu_text(r->help);
    bool master_off = !st.vibration;
    const char *master_note = menu_text(UI_MENU_OFF);
    char def_buf[128];
    RenHdcOption scratch;

    if (!strcmp(r->code, "vibration")) {
        bool on = st.vibration != 0;
        bool needs_restart = !g_test_hd.active && !renhdrum_loaded() && !opt_start_screen();
        char desc_buf[512];
        const char *desc = help;
        OptRowLook look;
        look.toggle = on ? 1 : 0;
        snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT), menu_text(UI_MENU_OFF));
        look.def_text = def_buf;
        if (needs_restart) {
            const char *restart = menu_text(UI_MENU_AFTER_RESTART);
            look.sub = restart;
            snprintf(desc_buf, sizeof desc_buf, "%s\n\n%s", help, restart);
            desc = desc_buf;
        }
        if (opt_sinking()) {
            MkwSettingRow mr;
            opt_sink_blank(mr, MKW_SET_TOGGLE);
            mr.id = "##hdr_vibration";
            mr.label = label;
            mr.desc = desc;
            mr.value = on ? "1" : "0";
            mr.value_text = menu_text(on ? UI_MENU_ON : UI_MENU_OFF);
            mr.def = 0;
            if (!on) mr.flags |= MKW_SETF_DEFAULT;
            if (needs_restart) {
                mr.flags |= MKW_SETF_RESTART;
                mr.note = menu_text(UI_MENU_AFTER_RESTART);
            }
            const char *in = opt_sink_row(mr);
            if (!in) return;
            if (strcmp(in, "0") && strcmp(in, "1")) { opt_sink_refuse(); return; }
            if (g_test_hd.active) return;
            int next = *in == '1' ? 1 : 0;
            if (next != (on ? 1 : 0)) {
                cfg_set("MKW_RENHDRUM", next ? "1" : "0");
                hd_vibration_apply();
                opt_save_soon();
                opt_sink_changed();
            }
            return;
        }
        if (opt_look_row("##hdr_vibration", label, menu_text(on ? UI_MENU_ON : UI_MENU_OFF), desc, look) != 0 &&
            !g_test_hd.active) {
            int next = on ? 0 : 1;
            cfg_set("MKW_RENHDRUM", next ? "1" : "0");
            hd_vibration_apply();
            opt_save_soon();
        }
        hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "strength")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, hdrumble_strength_key(st.pad), r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help);
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "hd")) {
        int val = st.hd_plus ? 1 : 0;
        if (master_off) opt_disable_next_text(master_note);
        if (opt_sinking()) {
            MkwSettingRow mr;
            opt_sink_blank(mr, MKW_SET_TOGGLE);
            mr.id = "##hdr_hd_plus";
            mr.label = label;
            mr.desc = help;
            mr.value = val ? "1" : "0";
            mr.value_text = menu_text(val ? UI_MENU_ON : UI_MENU_OFF);
            mr.def = 1;
            if (val) mr.flags |= MKW_SETF_DEFAULT;
            const char *in = opt_sink_row(mr);
            if (!in) return;
            if (strcmp(in, "0") && strcmp(in, "1")) { opt_sink_refuse(); return; }
            if (g_test_hd.active) return;
            int nv = *in == '1' ? 1 : 0;
            if (nv != val) {
                renhdrum_option_set("dualsense_hd_haptics", nv);
                if (nv) renhdrum_option_set("dualsense_haptics", 1);
                opt_sink_changed();
            }
            return;
        }
        OptRowLook look;
        look.toggle = val ? 1 : 0;
        snprintf(def_buf, sizeof def_buf, menu_text(UI_MENU_HD_DEFAULT_FMT), menu_text(UI_MENU_ON));
        look.def_text = def_buf;
        if (opt_look_row("##hdr_hd_plus", label, menu_text(val ? UI_MENU_ON : UI_MENU_OFF), help, look) != 0 &&
            !master_off && !g_test_hd.active) {
            int nv = val ? 0 : 1;
            renhdrum_option_set("dualsense_hd_haptics", nv);
            if (nv) renhdrum_option_set("dualsense_haptics", 1);
        }
        hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "trigger")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, "trigger_strength", r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help,
                                menu_text(UI_MENU_OFF));
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "speaker")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, "dualsense_speaker_taps", r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help);
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "volume")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, "dualsense_speaker_taps_volume", r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help,
                                menu_text(UI_MENU_OFF));
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "test")) {
        if (master_off) opt_disable_next_text(master_note);
        if (opt_sinking()) {
            MkwSettingRow mr;
            opt_sink_blank(mr, MKW_SET_BUTTON);
            mr.id = "##hdr_test";
            mr.label = label;
            mr.desc = help;
            mr.value_text = menu_text(UI_MENU_HD_TEST_BTN);
            const char *in = opt_sink_row(mr);
            if (!in) return;
            if (strcmp(in, "press")) { opt_sink_refuse(); return; }
            if (g_test_hd.active) return;
            hdrumble_save();   // the pulse plays what the sliders show
            input_hd_test_rumble();
            opt_sink_changed();
            return;
        }
        OptRowLook look;
        look.button = menu_text(UI_MENU_HD_TEST_BTN);
        int act = opt_look_row("##hdr_test", label, "", help, look);
        if (act == 2 && !master_off && !g_test_hd.active) {
            hdrumble_save();
            input_hd_test_rumble();
        }
        hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "advanced")) {
        if (master_off) opt_disable_next_text(master_note);
        if (opt_sinking()) {
            MkwSettingRow mr;
            opt_sink_blank(mr, MKW_SET_BUTTON);
            mr.id = "##hdr_advanced";
            mr.label = label;
            mr.desc = help;
            mr.value_text = menu_text(UI_MENU_HD_OPEN);
            if (opt_sink_row(mr)) opt_sink_refuse();
            return;
        }
        OptRowLook look;
        look.button = menu_text(UI_MENU_HD_OPEN);
        look.chevron = true;
        int act = opt_look_row("##hdr_advanced", label, "", help, look);
        if (act == 2 && !master_off && !g_test_hd.active) {
            g_hd_view = 2;
            g_hl_part = HL_NONE;
            opt_focus_first();
        }
        hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "sensitivity")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, "trigger_sensitivity", r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help);
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "low_boost")) {
        const RenHdcOption *o = hd_opt_or_test(opt_n, "low_boost", r, &scratch);
        if (o) hd_draw_core_opt(o, active_dev, active_link, master_off, master_note, label, help);
        if (!opt_sinking()) hd_note_highlight(r->code);
        return;
    }
    if (!strcmp(r->code, "reset")) {
        if (master_off) opt_disable_next_text(master_note);
        if (opt_sinking()) {
            MkwSettingRow mr;
            opt_sink_blank(mr, MKW_SET_BUTTON);
            mr.id = "##hdr_reset";
            mr.label = label;
            mr.desc = help;
            mr.value_text = menu_text(UI_MENU_HD_RESET_BTN);
            if (opt_sink_row(mr)) opt_sink_refuse();
            return;
        }
        OptRowLook look;
        look.button = menu_text(UI_MENU_HD_RESET_BTN);
        int act = opt_look_row("##hdr_reset", label, "", help, look);
        if (act == 2 && !master_off && !g_test_hd.active) {
            ImGui::OpenPopup("##hdr_reset_confirm");
        }
        hd_note_highlight(r->code);
        hd_draw_reset_popup();
        return;
    }
}

// Whether the option does anything now: Xbox's three Direct mode sliders do not in the other mode.
static bool hd_option_applies(const RenHdcOption *o) {
    const RenHdcOption *needs = o->requires_row >= 0 ? renhdrum_option_at(o->requires_row) : nullptr;
    if (!needs || !needs->key) return true;
    int value = needs->def;
    if (!g_test_hd.active) hd_option_get(needs->key, &value);
    return value != 0;
}

static void hd_draw_extra_advanced(const HdrState &st, int opt_n, uint32_t active_dev, int active_link) {
    bool master_off = !st.vibration;
    const char *master_note = menu_text(UI_MENU_OFF);
    uint32_t dev = hd_dev_for_pad(st.pad);
    for (int i = 0; i < opt_n; i++) {
        const RenHdcOption *o = renhdrum_option_at(i);
        if (!o || !o->key) continue;
        if (o->flags & RENHDRUM_OPT_LEGACY) continue;
        if (!hd_is_core_option_key(o->key)) continue;
        // these want the game's own sounds or events, which this port does not give RenHDrum
        if (o->flags & (RENHDRUM_OPT_NEEDS_GAME_AUDIO | RENHDRUM_OPT_NEEDS_GAME_LAYER)) continue;
        if (o->tier != 1 && strcmp(o->key, "xbox_trigger_rumble") != 0 &&
            strcmp(o->key, "xbox_reactive_triggers") != 0 && strcmp(o->key, "dualsense_crisp_notes") != 0 &&
            strcmp(o->key, "steam_pad_tones") != 0)
            continue;
        if (dev != 0 && (o->devices & dev) == 0) continue;
        if (!hd_option_applies(o)) continue;
        if (o->link != 0 && active_link != 0 && o->link != active_link) continue;
        hd_draw_core_opt(o, active_dev, active_link, master_off, master_note);
        if (!opt_sinking()) hd_note_highlight_part(hd_part_of_opt_key(o->key));
    }
}

void hdrumble_subpage(float scale) {
    bool sinking = opt_sinking();
    if (!sinking) {
        g_hl_hover = HL_NONE;
        g_hl_hover_seen = false;
        g_hl_focus = HL_NONE;
        g_hl_focus_seen = false;
    }

    int pad_kind = -1, is_bt = 0;
    char pad_name[128] = "";
    uint32_t active_dev = 0;
    int active_link = 0;
    if (g_test_hd.active) {
        pad_kind = g_test_hd.pad;
        active_dev = pad_kind >= 0 ? hd_dev_for_pad(pad_kind) : 0;
        active_link = pad_kind >= 0 ? HD_LINK_USB : 0;
    } else {
        input_hd_pad_info(&pad_kind, &is_bt, pad_name, sizeof pad_name);
        active_dev = pad_kind >= 0 ? hd_dev_for_pad(pad_kind) : 0;
        active_link = pad_kind >= 0 ? (is_bt ? HD_LINK_BT : HD_LINK_USB) : 0;
    }
    int opt_n = renhdrum_option_count();
    HdrState st;
    if (g_test_hd.active) {
        st = {};
        st.pad = pad_kind >= 0 ? pad_kind : HDR_PAD_DUALSENSE;
        st.vibration = 1;
        st.hd_plus = 1;
        st.trigger_strength = 100;
        st.speaker = 1;
        st.bluetooth = 0;
    } else {
        st = hd_current_state(pad_kind, is_bt);
    }

    char status_buf[160] = "";
    bool status_ok = false;
    hd_format_status(pad_kind, active_link, pad_name, status_buf, sizeof status_buf, &status_ok);

    opt_begin(g_hd_view == 2 ? "##hdrumble_adv" : "##hdrumble", scale);
    if (!sinking && pad_kind >= 0) {
        g_side_pad = pad_kind;
        g_side_part = g_hl_part;
        opt_side(hd_draw_side);
    }

    if (g_hd_view == 2) {
        if (!sinking && opt_page_header("##hdr_back_main", menu_text(UI_MENU_HD_RUMBLE), menu_text(UI_MENU_HD_ADVANCED),
                                        status_buf, status_ok, menu_text(UI_MENU_HD_RETURN_MAIN_DESC))) {
            g_hd_view = 1;
            g_hl_part = HL_NONE;
            opt_focus_key("##hdr_advanced");
            opt_end();
            return;
        }
        const HdrRow *rows[32];
        int n = hdrumble_rows(&st, 1, rows, 32);
        for (int i = 0; i < n; i++) hd_draw_table_row(rows[i], st, opt_n, active_dev, active_link);
        hd_draw_extra_advanced(st, opt_n, active_dev, active_link);
        opt_end();
        if (!sinking) {
            if (g_hl_hover_seen) g_hl_part = g_hl_hover;
            else if (g_hl_focus_seen) g_hl_part = g_hl_focus;
        }
        return;
    }

    if (!sinking && opt_page_header("##hdr_back_controls", menu_text(UI_MENU_TAB_CONTROLS), menu_text(UI_MENU_HD_RUMBLE),
                                    status_buf, status_ok, menu_text(UI_MENU_HD_RETURN_CONTROLS_DESC))) {
        g_hd_view = 0;
        g_hl_part = HL_NONE;
        opt_focus_key("##open_hdrumble");
        opt_end();
        return;
    }
    if (pad_kind < 0 || (!g_test_hd.active && !renhdrum_loaded())) {   // no controller, or renhdrum.dll is not loaded yet: its options are not there
        if (!sinking && pad_kind < 0) opt_text(UI_MENU_HD_NO_CONTROLLER, false);
        hd_draw_table_row(hdrumble_row("vibration"), st, opt_n, active_dev, active_link);
        if (!g_test_hd.active) settings_renhdrum_note();
        if (st.vibration) hd_draw_table_row(hdrumble_row("test"), st, opt_n, active_dev, active_link);
        opt_end();
        if (!sinking) {
            if (g_hl_hover_seen) g_hl_part = g_hl_hover;
            else if (g_hl_focus_seen) g_hl_part = g_hl_focus;
        }
        return;
    }

    const HdrRow *rows[32];
    int n = hdrumble_rows(&st, 0, rows, 32);
    for (int i = 0; i < n; i++) hd_draw_table_row(rows[i], st, opt_n, active_dev, active_link);
    opt_end();
    if (!sinking) {
        if (g_hl_hover_seen) g_hl_part = g_hl_hover;
        else if (g_hl_focus_seen) g_hl_part = g_hl_focus;
    }
}

int hdrumble_record(int view, OptSink *sink) {
    if (!sink || (view != 1 && view != 2) || opt_sinking()) return -1;
    int saved_view = g_hd_view;
    g_hd_view = view;
    opt_sink_begin(sink);
    hdrumble_subpage(1.0f);
    opt_sink_end();
    g_hd_view = saved_view;
    return 0;
}

void hdrumble_entry_row(void) {
    // the classic start screen and a mod's page have no HDrumble page to open: the switch itself
    if (opt_sinking() ? !opt_sink_pages() : opt_start_screen()) {
        if (opt_toggle("MKW_RENHDRUM", UI_MENU_RENHDRUM, UI_MENU_RENHDRUM_DESC) && renhdrum_loaded())
            renhdrum_set_enabled(cfg_bool("MKW_RENHDRUM") != 0);
        return;
    }
    int pad_kind = -1, is_bt = 0;
    char pad_name[128] = "";
    int active_link = 0;
    bool on = false;
    if (g_test_hd.active) {
        pad_kind = g_test_hd.pad;
        active_link = pad_kind >= 0 ? HD_LINK_USB : 0;
        on = true;
    } else {
        input_hd_pad_info(&pad_kind, &is_bt, pad_name, sizeof pad_name);
        active_link = pad_kind >= 0 ? (is_bt ? HD_LINK_BT : HD_LINK_USB) : 0;
        on = cfg_bool("MKW_RENHDRUM") != 0;
    }
    char sub_buf[160] = "";
    bool ok = false;
    hd_format_status(pad_kind, active_link, pad_name, sub_buf, sizeof sub_buf, &ok);
    if (opt_sinking()) {
        MkwSettingRow mr;
        opt_sink_blank(mr, MKW_SET_BUTTON);
        mr.id = "##open_hdrumble";
        mr.label = menu_text(UI_MENU_HD_RUMBLE);
        mr.value = sub_buf;
        mr.value_text = menu_text(on ? UI_MENU_ON : UI_MENU_OFF);
        mr.desc = menu_text(UI_MENU_HD_RUMBLE_DESC);
        if (opt_sink_row(mr)) opt_sink_refuse();
        return;
    }
    char icon_buf[48] = "";
    const char *icon = nullptr;
    if (pad_kind >= 0) {
        snprintf(icon_buf, sizeof icon_buf, "hdpad:%s_icon", hd_art_family(pad_kind));
        icon = icon_buf;
    }
    OptRowLook look;
    look.icon = icon;
    look.sub = sub_buf;
    look.button = menu_text(UI_MENU_HD_OPEN);
    look.chevron = true;
    if (opt_look_row("##open_hdrumble", menu_text(UI_MENU_HD_RUMBLE), menu_text(on ? UI_MENU_ON : UI_MENU_OFF),
                     menu_text(UI_MENU_HD_RUMBLE_DESC), look) == 2 && !g_test_hd.active) {
        g_hd_view = 1;
        g_hl_part = HL_NONE;
        opt_focus_first();
    }
}
#else
bool hdrumble_subpage_open(void) { return false; }
bool hdrumble_subpage_back(void) { return false; }
void hdrumble_subpage_close(void) {}
void hdrumble_subpage_show(int) {}
void hdrumble_test_apply(char, int, const char *) {}
void hdrumble_test_clear(void) {}
void hdrumble_tex_reset(void) {}
ImTextureID hd_pad_tex(const char *) { return (ImTextureID)0; }
uint8_t *hd_pad_art_decode(const char *, int *, int *) { return nullptr; }
bool hdrumble_modal(void) { return false; }
void hdrumble_subpage(float) {}
void hdrumble_entry_row(void) {}
int hdrumble_record(int, OptSink *) { return -1; }
void hdrumble_reset_all(void) {}
void hdrumble_save(void) {}
const char *hdrumble_row_part(const char *) { return ""; }
const char *hdrumble_code_row_id(int, const char *) { return ""; }
const char *hdrumble_test_row_id(void) { return ""; }
void hdrumble_status_info(int *pad_kind, const char **art_family, char *status_out, size_t status_cap,
                          bool *connected) {
    if (pad_kind) *pad_kind = -1;
    if (art_family) *art_family = "sw";
    if (status_out && status_cap > 0) status_out[0] = 0;
    if (connected) *connected = false;
}
#endif
