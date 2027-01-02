// The program test_launcher_back.py builds: a page with a question, a list and an enlarged picture over it, on ImGui itself.
#include <stdio.h>
#include <string.h>

#include "imgui.h"
#include "ui/launcher/launcher_back.h"

static bool ask, list, picture, left;

static void frame(ImGuiKey key) {
    ImGuiIO &io = ImGui::GetIO();
    io.DisplaySize = ImVec2(640, 480), io.DeltaTime = 1.0f / 60;
    if (key != ImGuiKey_None) io.AddKeyEvent(key, true);
    ImGui::NewFrame();
    ImGui::Begin("page");
    if (ask) ImGui::OpenPopup("##ask"), ask = false;
    bool question = ImGui::BeginPopupModal("##ask");
    if (question) {
        if (launcher_back_pressed()) ImGui::CloseCurrentPopup();
        ImGui::EndPopup();
    }
    if (list) ImGui::OpenPopup("##list"), list = false;
    if (ImGui::BeginPopup("##list")) ImGui::TextUnformatted("row"), ImGui::EndPopup();
    if (picture && launcher_back_pressed()) picture = false;
    if (launcher_page_back()) left = true;
    ImGui::End();
    launcher_over_note(picture);
    ImGui::Render();
    if (key != ImGuiKey_None) io.AddKeyEvent(key, false);
}

int main(int argc, char **argv) {   // question | picture | list | nothing, b | esc
    if (argc < 3) return 2;
    ImGui::CreateContext();
    ImGuiIO &io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableGamepad | ImGuiConfigFlags_NavEnableKeyboard;
    io.BackendFlags |= ImGuiBackendFlags_HasGamepad;
    io.Fonts->Build();
    ImGuiKey key = argv[2][0] == 'b' ? ImGuiKey_GamepadFaceRight : ImGuiKey_Escape;
    ask = !strcmp(argv[1], "question"), picture = !strcmp(argv[1], "picture"), list = !strcmp(argv[1], "list");
    for (int i = 0; i < 4; i++) frame(ImGuiKey_None);
    bool over = g_launcher_over;
    for (int press = 0; press < 2; press++) {
        left = false;
        frame(key), frame(ImGuiKey_None), frame(ImGuiKey_None);
        printf("%s %s\n", press ? "then" : over ? "over" : "page", left ? "left" : "stays");
    }
    ImGui::DestroyContext();
    return 0;
}
