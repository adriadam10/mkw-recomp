// HDR output, as the console does it: Mario Kart World draws its own HDR picture when nn::vi says the display is in
// HDR10 (ov_gfx.c answers its queries from here), and the present hands that picture to an HDR10 swapchain.
// Why: players with HDR screens (#168) and Adrià's decisions of 12/11/2026: MKW_HDR auto (the default: HDR when the
// display is in HDR, as the console turns it on by itself) or off; peak and paper white from the system; followed live
// (the window's HDR event and the setting rebuild the swapchain, and the game asks again every frame).
// The display is in HDR when SDL says so (Windows, Wayland with colour management); where SDL cannot tell (X11, inside
// gamescope) when the surface offers HDR10, as gamescope does only with its HDR on.
// MKW_HDR_FAKE=1 answers HDR10 to the game on an SDR swapchain, to see what the game draws then on a machine without
// an HDR screen; the picture is then wrong.
// References: Hookshot and nx2navi (Switch 2 recompilations) answer nn::vi the same way for their games (format 1,
// HDR10) and pick the swapchain by its colour space; no code of them is taken.
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "gfx.h"
#include "gfx_wsys.h"
#include "host.h"
#include "platform/platform.h"
#include "vr/vr.h"
#include "vk.h"

enum { NITS_SCRGB_ONE = 80, WHITE_DEFAULT = 203, PEAK_DEFAULT = 1000 };   // scRGB 1.0; BT.2408 paper white
enum { PQ_RANGE = 9990 };   // PQ ends at 10000 nits, less what the headroom's rounding takes
enum { LATE_LOOKS = 10 };   // gfx_hdr_late

static volatile int32_t g_on;              // the swapchain is HDR10
static volatile uint32_t g_peak, g_white;  // nits, as told to the game
static char g_cfg[8];                      // the MKW_HDR the swapchain was made with

// Shader modules keep their tone mapper and headroom until restart. Take one snapshot of the
// player's overrides for the shaders, game, metadata and UI after the start screen. Auto still
// follows the display. Reading settings on the start screen must not lock in the choices.
static int renodx;
static uint32_t peak_override, white_override;

static uint32_t nits_setting(const char *key, int lo, int hi) {
    const char *s = cfg_value(key);
    if (!strcmp(s, "auto")) return 0;
    char *end;
    long v = strtol(s, &end, 10);
    if (s != end && !*end && v >= lo && v <= hi) return (uint32_t)v;
    rt_log("HDR: invalid %s=%s, using auto", key, s);
    return 0;
}

static void read_settings(void *param) {
    (void)param;
    renodx = !strcmp(cfg_value("MKW_HDR_TONEMAP"), "psychov");
    if (!renodx) return;
    peak_override = nits_setting("MKW_HDR_PEAK", 100, 10000);
    white_override = nits_setting("MKW_HDR_WHITE", 40, 1000);
}

int gfx_hdr_renodx(void) {
    static PlatOnce once = PLAT_ONCE_INIT;
    plat_once(&once, read_settings, NULL);
    return renodx;
}

static void effective_of(uint32_t sys_peak, uint32_t sys_white, uint32_t *peak, uint32_t *white) {
    int active = gfx_hdr_renodx();
    uint32_t w = active && white_override ? white_override : sys_white;
    uint32_t p = active && peak_override ? peak_override : sys_peak;
    *white = w, *peak = p < w ? w : p;
}

static void effective(uint32_t *peak, uint32_t *white) { effective_of(g_peak, g_white, peak, white); }

// MKW_HDR_SYSTEM: the system's values, for gfx_hdr_headroom at the next start (the tone mapper's programs load before
// the window). Only with the tone mapper on: from the swapchain, and from the menu's reads once the player picks it,
// so the first restart after picking it already has them.
static void remember_system(void) {
    if (!__atomic_load_n(&g_on, __ATOMIC_ACQUIRE) || strcmp(cfg_value("MKW_HDR_TONEMAP"), "psychov")) return;
    char seen[24];
    snprintf(seen, sizeof seen, "%u/%u", g_peak, g_white);
    if (strcmp(cfg_value("MKW_HDR_SYSTEM"), seen)) cfg_set("MKW_HDR_SYSTEM", seen), cfg_save();
}

int gfx_hdr_output(uint16_t *peak, uint16_t *white) {
    static int fake = -1;
    if (fake < 0) fake = rt_knob("HDR_FAKE", "0");
    int on = __atomic_load_n(&g_on, __ATOMIC_ACQUIRE);
    if (!on && RT_KNOB_ON(fake)) {
        *peak = PEAK_DEFAULT, *white = WHITE_DEFAULT;
        return 1;
    }
    if (!on) {
        *peak = 0, *white = WHITE_DEFAULT;
        return 0;
    }
    uint32_t p, w;
    effective(&p, &w);
    remember_system();
    static uint32_t logged_p, logged_w;
    if ((p != logged_p || w != logged_w) && (p != g_peak || w != g_white)) {
        logged_p = p, logged_w = w;
        rt_log("gfx: HDR to the game: peak %u nits, paper white %u (system %u, %u)", p, w, g_peak, g_white);
    }
    *peak = (uint16_t)p, *white = (uint16_t)w;
    return 1;
}

// The start screen has no swapchain, so gfx_hdr_output says SDR there and the menu's HDR rows stayed greyed out: the
// tone mapper could not be picked before the game ran (28/11/2026, Windows with HDR on). Its window's display answers
// as the game's will at Play, through the same query gfx_hdr_pick makes.
int gfx_hdr_expected(void *sdl_window) {
    if (!strcmp(cfg_value("MKW_HDR"), "off")) return 0;
    float white, headroom;
    return wsys_hdr_of(sdl_window, &white, &headroom) != 0;
}

int gfx_hdr_cfg_changed(void) { return strcmp(cfg_value("MKW_HDR"), g_cfg) != 0; }

static const VkSurfaceFormatKHR *hdr10_format(const VkSurfaceFormatKHR *fmts, uint32_t n) {
    for (int pass = 0; pass < 2; pass++)   // A2B10G10R10 first, as the game's RGB10A2 window
        for (uint32_t i = 0; i < n; i++)
            if (fmts[i].colorSpace == VK_COLOR_SPACE_HDR10_ST2084_EXT &&
                fmts[i].format == (pass ? VK_FORMAT_A2R10G10B10_UNORM_PACK32 : VK_FORMAT_A2B10G10R10_UNORM_PACK32))
                return &fmts[i];
    return NULL;
}

static int g_late;   // the looks left for an HDR10 format the surface did not have yet (gfx_hdr_late)

int gfx_hdr_pick(const VkSurfaceFormatKHR *fmts, uint32_t n, VkSurfaceFormatKHR *out) {
    snprintf(g_cfg, sizeof g_cfg, "%s", cfg_value("MKW_HDR"));
    float white = 0, headroom = 0;
    int sys = wsys_hdr(&white, &headroom), found = 0;
    const float sdr_white = white, sdr_headroom = headroom;
    if (sys == 0) white = headroom = 0;   // the window's values on an SDR display are only for the log
    const VkSurfaceFormatKHR *hdr10 = vk_ctx()->has_colorspace ? hdr10_format(fmts, n) : NULL;
    int vr = vr_on();   // the headset takes the window's picture as it is, and it has no HDR10
    if (strcmp(g_cfg, "off") && sys != 0 && hdr10 && !vr) *out = *hdr10, found = 1;
    static int asked;
    if (!asked && !found && sys != 0 && strcmp(g_cfg, "off") && !vr && vk_ctx()->has_colorspace) asked = 1, g_late = LATE_LOOKS;
    if (found) g_late = 0;
    uint32_t w = white > 0 ? (uint32_t)(white * NITS_SCRGB_ONE + 0.5f) : WHITE_DEFAULT;
    uint32_t p = white > 0 && headroom > 1 ? (uint32_t)(white * headroom * NITS_SCRGB_ONE + 0.5f) : PEAK_DEFAULT;
    // All of PQ's range is the format's, not a display's peak: labwc describes its HDR output so (#1240)
    if (p >= PQ_RANGE) p = PEAK_DEFAULT;
    if (p < w) p = w;
    g_white = w, g_peak = p;
    static int logged = -1;
    if (logged != found) {
        logged = found;
        if (found) rt_log("gfx: HDR10 output, peak %u nits, paper white %u (MKW_HDR %s)", p, w, g_cfg);
        else if (!strcmp(g_cfg, "off")) rt_log("gfx: SDR output (MKW_HDR off)");
        else if (vr) rt_log("gfx: SDR output: the picture goes to a VR headset too (MKW_VR)");
        else if (sys == 0)   // labwc's HDR output with SDL calling its window SDR (#1240): what SDL read, what the surface has
            rt_log("gfx: SDR output: the display is not in HDR (SDL: white %.2f, headroom %.2f; %s HDR10 format among %u)",
                   sdr_white, sdr_headroom, hdr10 ? "an" : "no", n);
        else rt_log("gfx: SDR output: the display offers no HDR10 format (%u surface formats)%s", n,
                    vk_ctx()->has_colorspace ? "" : " (no VK_EXT_swapchain_colorspace)");
    }
    __atomic_store_n(&g_on, found, __ATOMIC_RELEASE);
    remember_system();
    return found;
}

// On Wayland NVIDIA's surface lists no HDR10 format until the window is on its output (14 formats, then 24: #1240), and
// then no event may come to make the swapchain again. With the display in HDR, or unknown, and no such format, the list
// is read again once a second for LATE_LOOKS seconds, once a run. 1: HDR10 is there now, make the swapchain again.
int gfx_hdr_late(VkPhysicalDevice phys, VkSurfaceKHR surface, uint64_t now_ns) {
    static uint64_t next;
    if (g_late <= 0) return 0;
    if (!next) next = now_ns + 1000000000ull;
    if (now_ns < next) return 0;
    next = now_ns + 1000000000ull, g_late--;
    uint32_t n = 0;
    vkGetPhysicalDeviceSurfaceFormatsKHR(phys, surface, &n, NULL);
    VkSurfaceFormatKHR *fmts = n ? malloc(n * sizeof *fmts) : NULL;
    if (fmts) vkGetPhysicalDeviceSurfaceFormatsKHR(phys, surface, &n, fmts);
    int found = fmts && hdr10_format(fmts, n);
    free(fmts);
    if (found) g_late = 0;
    return found;
}

float gfx_hdr_headroom(void) {
    uint32_t p, w;
    if (__atomic_load_n(&g_on, __ATOMIC_ACQUIRE)) {
        effective(&p, &w);
    } else {   // before the swapchain: the system's of the last run, with the player's choices over them
        unsigned sp = 0, sw = 0;
        if (sscanf(cfg_value("MKW_HDR_SYSTEM"), "%u/%u", &sp, &sw) != 2 || !sp || !sw) {
            // On first launch there is no display history. Two explicit values suffice.
            if (!gfx_hdr_renodx() || !peak_override || !white_override) return 0.0f;
            sp = sw = 0;
        }
        effective_of(sp, sw, &p, &w);
    }
    return w ? (float)p / (float)w : 0.0f;
}

void gfx_hdr_metadata(VkSwapchainKHR sc) {
    VkCtx *c = vk_ctx();
    if (!g_on || !c->has_hdr_metadata) return;
    static PFN_vkSetHdrMetadataEXT set;
    if (!set) set = (PFN_vkSetHdrMetadataEXT)vkGetDeviceProcAddr(c->device, "vkSetHdrMetadataEXT");
    if (!set) return;
    // Paper white is a reference level. We do not know the brightest frame's average at swapchain creation,
    // so report unknown (VkHdrMetadataEXT). Gamescope 3.17.2 drops all metadata for zero MaxFALL
    // (src/wlserver.cpp). There, use the target peak as a conservative upper bound on the intended average.
    uint32_t peak, white;
    effective(&peak, &white);
    const char *gamescope = getenv("GAMESCOPE_WAYLAND_DISPLAY");
    float max_fall = gamescope && *gamescope ? (float)peak : 0.0f;
    VkHdrMetadataEXT m = {.sType = VK_STRUCTURE_TYPE_HDR_METADATA_EXT,
                          .displayPrimaryRed = {0.708f, 0.292f}, .displayPrimaryGreen = {0.170f, 0.797f},
                          .displayPrimaryBlue = {0.131f, 0.046f}, .whitePoint = {0.3127f, 0.3290f},
                          .maxLuminance = (float)peak, .minLuminance = 0.0f,
                          .maxContentLightLevel = (float)peak, .maxFrameAverageLightLevel = max_fall};
    set(c->device, 1, &sc, &m);
}

// PQ (SMPTE ST 2084) code value 0..1 to nits
static float pq_nits(float e) {
    const float m1 = 0.1593017578125f, m2 = 78.84375f, c1 = 0.8359375f, c2 = 18.8515625f, c3 = 18.6875f;
    float p = powf(e, 1.0f / m2);
    return 10000.0f * powf(fmaxf(p - c1, 0.0f) / (c2 - c3 * p), 1.0f / m1);
}

// 10-bit PQ Rec. 2020 pixels (A2B10G10R10: R in the low bits; a2r: A2R10G10B10) to sRGB bytes with paper white at 1.0:
// shots, captures and thumbnails of an HDR picture. From totk-pc-recomp runtime/vk_hdr.c vk_hdr_to_srgb8 (MIT).
void gfx_hdr_to_srgb8(const uint8_t *in, uint8_t *out, size_t px, int a2r) {
    uint16_t peak, white;
    gfx_hdr_output(&peak, &white);
    // Rec. 2020 to Rec. 709 (the inverse of ITU-R BT.2087's matrix)
    static const float m[9] = {1.6605f, -0.5876f, -0.0728f, -0.1246f, 1.1329f, -0.0083f, -0.0182f, -0.1006f, 1.1187f};
    for (size_t i = 0; i < px; i++) {
        uint32_t v;
        memcpy(&v, in + 4 * i, 4);
        float c[3] = {(float)(v & 1023), (float)(v >> 10 & 1023), (float)(v >> 20 & 1023)};
        if (a2r) { float t = c[0]; c[0] = c[2]; c[2] = t; }
        for (int k = 0; k < 3; k++) c[k] = pq_nits(c[k] / 1023.0f) / (float)white;
        for (int k = 0; k < 3; k++) {
            float l = fminf(fmaxf(m[3 * k] * c[0] + m[3 * k + 1] * c[1] + m[3 * k + 2] * c[2], 0.0f), 1.0f);
            float s = l <= 0.0031308f ? 12.92f * l : 1.055f * powf(l, 1.0f / 2.4f) - 0.055f;
            out[4 * i + k] = (uint8_t)(s * 255.0f + 0.5f);
        }
        out[4 * i + 3] = 255;
    }
}
