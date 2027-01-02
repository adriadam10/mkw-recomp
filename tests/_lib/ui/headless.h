// The kit on a headless ImGui context: what the benches and the pictures of the UI tests share.
#pragma once

#include <map>

#include "imgui.h"
#include "kit.h"
#include "raster.h"

namespace uitest {

// The kit's fonts at a scale (1 is a 1080-line window), made once a program: every context and picture baked its own
// atlas, and that was 60 % of the UI tests' time (02/01/2027). Never freed.
inline kit::FontSet *Fonts(float scale) {
    static std::map<float, kit::FontSet *> made;
    kit::FontSet *&set = made[scale];
    if (!set) {
        kit::FontSpec spec;
        spec.scale = scale;
        spec.atlas = IM_NEW(ImFontAtlas)();
        set = kit::BuildFonts(spec);
        unsigned char *px = nullptr;
        int w = 0, h = 0;
        spec.atlas->GetTexDataAsRGBA32(&px, &w, &h);
    }
    return set;
}

// A context of its own with the kit's Ui on it; the benches derive from it and draw their frames.
struct Headless {
    kit::FontSet *fonts;
    ImGuiContext *ctx;
    kit::Ui ui;

    // 0.5: small bakes, for checks that do not look at pixels
    explicit Headless(int w = 1920, int h = 1080, float scale = 0.5f) : fonts(Fonts(scale)), ctx(ImGui::CreateContext(fonts->atlas)) {
        ImGui::SetCurrentContext(ctx); // CreateContext keeps another current context current
        ImGuiIO &io = ImGui::GetIO();
        io.IniFilename = nullptr;
        io.LogFilename = nullptr;
        io.DisplaySize = ImVec2(static_cast<float>(w), static_cast<float>(h));
        io.DeltaTime = 1.0f / 60.0f;
        ui.SetFonts(fonts);
    }
    ~Headless() { ImGui::DestroyContext(ctx); }
    Headless(const Headless &) = delete;
    Headless &operator=(const Headless &) = delete;
};

// render_frame for a shot: a struct with the kit's `ui` and the picture's size in `w` and `h`, which `draw` receives.
template <typename Shot> Image Shoot(Shot &s, ImU32 clear, void (*draw)(void *)) {
    kit::FontSet *fonts = Fonts(static_cast<float>(s.h) / 1080.0f);
    s.ui.SetFonts(fonts);
    return render_frame(s.w, s.h, clear, draw, &s, nullptr, fonts->atlas);
}

} // namespace uitest
