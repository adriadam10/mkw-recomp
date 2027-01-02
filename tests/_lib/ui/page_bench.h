// A core page on a headless ImGui context, driven frame by frame through the kit's input: the bench the pages' tests
// (tests/runtime/ui/pages) share. The page is a function of the shell's context and its stage between the header and
// the hint bar, as the shell calls it; what it opens is recorded in `opened`.
#pragma once

#include <cstdint>
#include <functional>
#include <map>
#include <string>
#include <vector>

#include "headless.h"
#include "imgui.h"
#include "kit.h"
#include "pages.h"

using namespace kit;   // test-only header, included by programs that use both namespaces throughout
using namespace pages;

struct PageBench : uitest::Headless {
    int settle_frames = 2; // frames Settle() draws: what a page asks on entering has come back
    uint64_t now = 1000;
    std::function<void(Ui &, const ShellCtx &, PageRect)> page;
    std::vector<std::string> opened;
    std::string arg;
    bool entered = true;

    static void OnOpen(void *self, const char *id) { static_cast<PageBench *>(self)->opened.push_back(id ? id : ""); }
    void Frame(Input in = Input()) {
        ImGui::SetCurrentContext(ctx);
        now += 100;
        in.now_ms = now;
        ImGui::NewFrame();
        ui.BeginFrame(ImGui::GetBackgroundDrawList(), 1920, 1080, in);
        ShellCtx c = {};
        c.open = OnOpen;
        c.self = this;
        c.arg = arg.empty() ? nullptr : arg.c_str();
        c.entered = entered ? 1 : 0;
        entered = false;
        page(ui, c, PageRect{0, ui.theme.m.header, ui.W(), ui.H() - ui.theme.m.header - ui.theme.m.hint_bar});
        ui.EndFrame();
        ImGui::Render();
    }
    void Press(Pad b) {
        Input in;
        in.pressed = Bit(b);
        in.pad_present = true;
        Frame(in);
        Frame(); // what the press did is drawn
    }
    void Key(uint32_t hid) {
        Input in;
        in.keys.push_back({hid, false});
        Frame(in);
    }
    void Focus(const std::string &id) {
        ImGui::SetCurrentContext(ctx);
        ui.SetFocus(id);
        Frame();
    }
    void Settle() {
        for (int i = 0; i < settle_frames; i++) Frame();
    }
};

// A picture of a page between the header and the hint bar the shell draws around it: uitest::Shoot(shot, clear, PageShot::Draw).
// Two frames a second apart: the second has the focus where the picture wants it.
struct PageShot {
    Ui ui;
    int w, h;
    std::string title, icon, focus, arg;
    std::map<std::string, float> scroll; // scroll viewers moved before the second frame
    std::function<void(Ui &, const ShellCtx &, PageRect)> page;
    uint64_t now = 0;
    int frame = 0;

    PageShot(Scheme scheme, int w_, int h_) : w(w_), h(h_) { ui.theme = Theme(scheme, Contrast::Normal); }
    static void Draw(void *user) {
        PageShot &s = *static_cast<PageShot *>(user);
        s.now += 1000;
        Input in;
        in.now_ms = s.now;
        in.pad_present = true;
        Ui &ui = s.ui;
        ui.BeginFrame(ImGui::GetBackgroundDrawList(), static_cast<float>(s.w), static_cast<float>(s.h), in);
        ui.RectFill(0, 0, ui.W(), ui.H(), ui.theme.pal.background);
        ui.PageHeader(s.icon, s.title);
        if (s.frame == 1 && !s.focus.empty()) ui.SetFocus(s.focus);
        if (s.frame == 1 && !s.scroll.empty()) {
            FocusMemo memo = ui.Remember();
            memo.scroll = s.scroll;
            ui.Restore(memo);
        }
        ShellCtx c = {};
        c.arg = s.arg.empty() ? nullptr : s.arg.c_str();
        c.entered = s.frame == 0;
        s.page(ui, c, PageRect{0, ui.theme.m.header, ui.W(), ui.H() - ui.theme.m.header - ui.theme.m.hint_bar});
        ui.HintBar({{Pad::Back, ui.strings.back}, {Pad::Accept, ui.strings.ok}});
        ui.EndFrame();
        s.frame++;
    }
};
