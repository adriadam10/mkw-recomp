// Tinted controller artwork textures for the native HDrumble page (hdrumble_art.cpp).
#pragma once

#include "imgui.h"
#include "kit_theme.h"

namespace pages {

// Returns the texture for layer ("base", "grips", "triggers", "speaker") of family ("ds", "xb", "sw"),
// tinted to theme.pal.accent for highlight layers. Recreates the cache when scheme, contrast, or accent changes.
// in_game selects the Vulkan overlay texture table; otherwise the start screen's SDL texture table is used.
ImTextureID hdrumble_art_tex(const char *family, const char *layer, const kit::Theme &theme, bool in_game);

// Drops all cached artwork textures (call before the Vulkan device or renderer goes away).
void hdrumble_art_reset();

} // namespace pages
