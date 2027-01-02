// B or Esc on the classic start screen: they close what lies over a page (a question, an enlarged picture, a list) and only
// with nothing over it do they leave the page. What lay over it is noted at the end of each frame (launcher_over_note), as
// ImGui or the question itself has already closed it when the page asks in the next one.
#pragma once
#include "imgui.h"

inline bool g_launcher_over;   // something lay over the page when the last frame ended

static inline bool launcher_back_pressed(void) {
    return ImGui::IsKeyPressed(ImGuiKey_Escape, false) || ImGui::IsKeyPressed(ImGuiKey_GamepadFaceRight, false);
}

static inline void launcher_over_note(bool picture) {
    g_launcher_over = picture || ImGui::IsPopupOpen("", ImGuiPopupFlags_AnyPopupId | ImGuiPopupFlags_AnyPopupLevel);
}

// The page itself is left: nothing was over it and no text was being typed.
static inline bool launcher_page_back(void) {
    return !g_launcher_over && !ImGui::GetIO().WantTextInput && launcher_back_pressed();
}
