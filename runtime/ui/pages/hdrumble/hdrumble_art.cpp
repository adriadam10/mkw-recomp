// Tinted controller artwork textures for the native HDrumble page (hdrumble_art.h).
// Reuses hd_pad_art_decode() from ui/menu/hdrumble_page.cpp so hd_pad_art.inc is compiled only once,
// tints highlight layers to the active theme's accent colour, and uploads them through plugin_texture_create()
// in-game (ui_reg_textures() is not installed when no mods are enabled) or ui_reg_textures() on the start screen.
#include "hdrumble_art.h"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>

#include "plugin/plugin.h"
#include "registry.h"
#include "shell_textures.h"
#include "ui/menu/hdrumble_page.h"
#include "ui/overlay/overlay.h"

namespace pages {

namespace {

struct Entry {
    uint32_t handle = 0;
    bool tried = false;
};

struct Cache {
    kit::Scheme scheme = kit::Scheme::Light;
    kit::Contrast contrast = kit::Contrast::Normal;
    uint32_t accent = 0;
    bool in_game = false;
    bool valid = false;
    std::map<std::string, Entry> items;
} g_cache;

uint8_t TintChannel(float c, float k) {
    float v;
    if (k <= 1.0f) {
        v = c * k;
    } else {
        float t = (k - 1.0f) / 0.38f;
        if (t > 1.0f) t = 1.0f;
        v = c + (255.0f - c) * t * 0.8f;
    }
    if (v < 0.0f) v = 0.0f;
    if (v > 255.0f) v = 255.0f;
    return static_cast<uint8_t>(v);
}

// Shifts warm gold highlight artwork toward the active accent while preserving luminance and alpha.
void TintPixels(uint8_t *px, int w, int h, uint32_t accent) {
    const float cr = static_cast<float>((accent >> 16) & 0xFF);
    const float cg = static_cast<float>((accent >> 8) & 0xFF);
    const float cb = static_cast<float>(accent & 0xFF);
    const size_t count = static_cast<size_t>(w) * static_cast<size_t>(h);
    for (size_t i = 0; i < count; ++i) {
        uint8_t *p = px + i * 4;
        if (p[3] == 0) continue;
        const float lum = 0.299f * static_cast<float>(p[0]) + 0.587f * static_cast<float>(p[1]) + 0.114f * static_cast<float>(p[2]);
        const float k = lum / 185.0f;
        p[0] = TintChannel(cr, k);
        p[1] = TintChannel(cg, k);
        p[2] = TintChannel(cb, k);
    }
}

} // namespace

void hdrumble_art_reset() {
    if (g_cache.in_game) {
        for (const auto &kv : g_cache.items)
            if (kv.second.handle) plugin_texture_destroy(kv.second.handle);
    } else {
        const UiTextures *t = ui_reg_textures();
        if (t && t->destroy) {
            for (const auto &kv : g_cache.items)
                if (kv.second.handle) t->destroy(kv.second.handle);
        }
    }
    g_cache.items.clear();
    g_cache.valid = false;
}

ImTextureID hdrumble_art_tex(const char *family, const char *layer, const kit::Theme &theme, bool in_game) {
    if (!family || !family[0] || !layer || !layer[0]) return static_cast<ImTextureID>(0);
    if (!g_cache.valid || g_cache.scheme != theme.scheme || g_cache.contrast != theme.contrast ||
        g_cache.accent != theme.pal.accent || g_cache.in_game != in_game) {
        hdrumble_art_reset();
        g_cache.scheme = theme.scheme;
        g_cache.contrast = theme.contrast;
        g_cache.accent = theme.pal.accent;
        g_cache.in_game = in_game;
        g_cache.valid = true;
    }

    char name[48];
    snprintf(name, sizeof name, "hdpad:%s_%s", family, layer);
    Entry &entry = g_cache.items[name];
    if (!entry.tried) {
        const UiTextures *t = in_game ? nullptr : ui_reg_textures();
        if (!in_game && (!t || !t->create)) return static_cast<ImTextureID>(0);
        entry.tried = true;
        int w = 0, h = 0;
        uint8_t *px = hd_pad_art_decode(name, &w, &h);
        if (!px || w <= 0 || h <= 0) {
            free(px);
            return static_cast<ImTextureID>(0);
        }
        if (strcmp(layer, "base") != 0) TintPixels(px, w, h, theme.pal.accent);
        entry.handle = in_game ? plugin_texture_create(w, h, px, w * 4, 0) : t->create(w, h, px, w * 4, 0);
        free(px);
    }
    if (!entry.handle) return static_cast<ImTextureID>(0);
    if (in_game) return static_cast<ImTextureID>(plugins_overlay_texture_id(entry.handle));
    return shell::TextureOf(entry.handle);
}

} // namespace pages
