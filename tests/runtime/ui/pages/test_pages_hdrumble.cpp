// Headless test of the native HDrumble page (runtime/ui/pages/hdrumble/hdrumble_view.cpp) over a fake source:
// checks toggle flip, slider bar cap at 2x default with arrow stepping to the real max, speaker toggle,
// opening Advanced, Reset confirmation modal, no-controller view, InitialFocus, and five golden renders.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include "golden.h"
#include "hdrumble_view.h"
#include "page_bench.h"
#include "raster.h"

using namespace kit;
using namespace pages;

static int g_fails = 0;
#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            g_fails++;                                                       \
        }                                                                    \
    } while (0)

namespace {

SetRow MakeToggle(const char *id, const char *label, const char *desc, bool on, int def) {
    SetRow r;
    r.kind = MKW_SET_TOGGLE;
    r.id = id;
    r.label = label;
    r.desc = desc;
    r.value = on ? "1" : "0";
    r.value_text = on ? "On" : "Off";
    r.def = def;
    if ((on ? 1 : 0) == def) r.flags |= MKW_SETF_DEFAULT;
    return r;
}

SetRow MakeSlider(const char *id, const char *label, const char *desc, double val, double lo, double hi, double step,
                  int def, const char *zero_text = nullptr) {
    SetRow r;
    r.kind = MKW_SET_SLIDER;
    r.id = id;
    r.label = label;
    r.desc = desc;
    r.num = val;
    r.lo = lo;
    r.hi = hi;
    r.step = step;
    r.def = def;
    r.value = SetNumber(val, step);
    r.value_text = (zero_text && val == 0) ? zero_text : (r.value + " %");
    if (static_cast<int>(val) == def) r.flags |= MKW_SETF_DEFAULT;
    return r;
}

SetRow MakeChoice(const char *id, const char *label, const char *desc, std::vector<std::string> names, int cur, int def) {
    SetRow r;
    r.kind = MKW_SET_CHOICE;
    r.id = id;
    r.label = label;
    r.desc = desc;
    r.names = std::move(names);
    for (size_t i = 0; i < r.names.size(); ++i) r.values.push_back(std::to_string(i));
    r.current = cur;
    r.def = def;
    r.value = std::to_string(cur);
    r.value_text = r.names[static_cast<size_t>(cur)];
    if (cur == def) r.flags |= MKW_SETF_DEFAULT;
    return r;
}

SetRow MakeButton(const char *id, const char *label, const char *desc, const char *value_text = "") {
    SetRow r;
    r.kind = MKW_SET_BUTTON;
    r.id = id;
    r.label = label;
    r.desc = desc;
    r.value_text = value_text;
    return r;
}

struct FakeHdRumble final : HdRumbleSource {
    bool connected = true;
    std::string family = "ds";
    std::string status = "DualSense \xC2\xB7 USB";
    std::string initial_focus;
    bool in_game = false;

    bool vibration = true;
    bool hd_plus = true;
    double strength = 100;
    double strength_hi = 100;
    double trigger = 100;
    bool speaker = true;
    double volume = 60;
    int sensitivity = 1;
    double low_boost = 0;

    int resets = 0;
    std::vector<std::string> sets;
    std::string last_part;
    float last_art_w = 0, last_art_h = 0;

    std::vector<SetRow> Rows(bool advanced) override {
        std::vector<SetRow> out;
        if (!connected) {
            out.push_back(MakeToggle("##hdr_vibration", "Vibration",
                                     "Plays the game's HD Rumble in full detail on supported controllers.", vibration, 0));
            if (vibration)
                out.push_back(MakeButton("##hdr_test", "Test vibration", "Sends a short test pulse.", "Test"));
            return out;
        }
        if (advanced) {
            out.push_back(MakeChoice("##hdr_opt_trigger_sensitivity", "Trigger sensitivity",
                                     "How hard a hit must be before the trigger reacts.", {"Low", "Normal", "High"},
                                     sensitivity, 1));
            out.push_back(MakeSlider("##hdr_opt_low_boost", "Lift weak rumble",
                                     "Makes faint rumble easier to feel.", low_boost, 0, 100, 5, 0));
            out.push_back(MakeButton("##hdr_reset", "Reset to recommended",
                                     "Restores every HD Rumble option to the recommended defaults.", "Reset"));
            return out;
        }
        out.push_back(MakeToggle("##hdr_vibration", "Vibration",
                                 "Plays the game's HD Rumble in full detail on supported controllers.", vibration, 0));
        out.push_back(MakeSlider("##hdr_opt_strength", "Vibration strength",
                                 "How strongly the controller vibrates.", strength, 10, strength_hi, 5, 100));
        if (family == "ds")
            out.push_back(MakeToggle("##hdr_hd_plus", "HD Haptics+",
                                     "Detailed vibration, trigger feedback and controller speaker sounds.", hd_plus, 1));
        if (family == "ds" || family == "xb")
            out.push_back(MakeSlider("##hdr_opt_trigger_strength", "Trigger strength",
                                     "How hard L2 and R2 push back while you hold them. 0 turns it off.", trigger, 0,
                                     125, 25, 100, "Off"));
        if (family == "ds") {
            out.push_back(MakeToggle("##hdr_opt_dualsense_speaker_taps", "Controller speaker",
                                     "Short click sounds on the DualSense speaker that follow the vibration.", speaker, 1));
            out.push_back(MakeSlider("##hdr_opt_dualsense_speaker_taps_volume", "Speaker volume",
                                     "Volume of the DualSense speaker.", volume, 0, 100, 5, 60));
        }
        out.push_back(MakeButton("##hdr_test", "Test vibration", "Sends a short test pulse.", "Test"));
        out.push_back(MakeButton("##hdr_advanced", "Advanced",
                                 "Trigger sensitivity, weak rumble lift and controller-specific options."));
        return out;
    }

    bool Set(const std::string &id, const std::string &value) override {
        sets.push_back(id + "=" + value);
        if (id == "##hdr_vibration") vibration = value == "1";
        else if (id == "##hdr_hd_plus") hd_plus = value == "1";
        else if (id == "##hdr_opt_strength") strength = atof(value.c_str());
        else if (id == "##hdr_opt_trigger_strength") trigger = atof(value.c_str());
        else if (id == "##hdr_opt_dualsense_speaker_taps") speaker = value == "1";
        else if (id == "##hdr_opt_dualsense_speaker_taps_volume") volume = atof(value.c_str());
        else if (id == "##hdr_opt_trigger_sensitivity") sensitivity = atoi(value.c_str());
        else if (id == "##hdr_opt_low_boost") low_boost = atof(value.c_str());
        return true;
    }

    void ResetAll() override {
        resets++;
        vibration = true;
        strength = 100;
        trigger = 100;
        speaker = true;
        volume = 60;
        sensitivity = 1;
        low_boost = 0;
    }

    bool Connected() const override { return connected; }
    std::string Status() const override { return connected ? status : "No controller connected"; }
    std::string PadFamilyKey() const override { return family; }

    std::string PartOf(const std::string &id) const override {
        if (id == "##hdr_vibration" || id == "##hdr_opt_strength" || id == "##hdr_opt_low_boost") return "grips";
        if (id == "##hdr_opt_trigger_strength" || id == "##hdr_opt_trigger_sensitivity") return "triggers";
        if (id == "##hdr_opt_dualsense_speaker_taps" || id == "##hdr_opt_dualsense_speaker_taps_volume") return "speaker";
        if (id == "##hdr_hd_plus" || id == "##hdr_test") return "all";
        return "";
    }

    void DrawArt(Ui &ui, const std::string &, const std::string &part, float x, float y, float w, float h) override {
        last_part = part;
        last_art_w = w;
        last_art_h = h;
        const Palette &p = ui.theme.pal;
        ui.RectFill(x, y, x + w, y + h, p.surface_alt, 20);
        ui.RectLine(x, y, x + w, y + h, part.empty() ? p.rule : p.accent, 20, 3);
        const std::string label = part.empty() ? "base" : part;
        ui.Text(Weight::SemiBold, 26, x + 28, y + h / 2 - 18, p.accent, label);
    }

    std::string InitialFocus() const override { return initial_focus; }
    bool InGame() const override { return in_game; }
};

void test_interactions() {
    FakeHdRumble src;
    HdRumbleText text;
    PageBench b;
    b.page = [&](Ui &ui, const ShellCtx &c, PageRect r) { hdrumble_view(ui, c, r, src, text); };

    // InitialFocus lands on the requested row and highlights its part
    src.initial_focus = "##hdr_opt_trigger_strength";
    b.Settle();
    CHECK(b.ui.Focus() == "hdr:main:##hdr_opt_trigger_strength");
    CHECK(src.last_part == "triggers");
    CHECK(src.last_art_w == 480.0f);

    // Toggle flip on Vibration
    b.Focus("hdr:main:##hdr_vibration");
    b.Press(Pad::Accept);
    CHECK(!src.vibration);
    b.Press(Pad::Accept);
    CHECK(src.vibration);

    // Slider whose hi exceeds 2 * def: bar clamps at 200, arrows still reach the real max (1000)
    src.strength_hi = 1000;
    src.strength = 200;
    b.Focus("hdr:main:##hdr_opt_strength");
    b.Settle();
    b.Press(Pad::Right);
    CHECK(src.strength == 205);
    b.Press(Pad::Left);
    CHECK(src.strength == 200);

    // Speaker toggle
    b.Focus("hdr:main:##hdr_opt_dualsense_speaker_taps");
    b.Press(Pad::Accept);
    CHECK(!b.ui.AnyModal() && !src.speaker);
    b.Press(Pad::Accept);
    CHECK(src.speaker);

    // Advanced row asks shell to open hdrumble/advanced instead of calling Set
    const size_t before_adv = src.sets.size();
    b.Focus("hdr:main:##hdr_advanced");
    b.Press(Pad::Accept);
    CHECK(b.opened.size() == 1 && b.opened[0] == "hdrumble/advanced");
    CHECK(src.sets.size() == before_adv);

    // Advanced view: Reset asks with modal "hdrumble.reset" before calling ResetAll
    b.arg = "advanced";
    src.initial_focus.clear();
    b.Settle();
    b.Focus("hdr:advanced:##hdr_reset");
    b.Press(Pad::Accept);
    CHECK(b.ui.ModalOpen("hdrumble.reset") && src.resets == 0);
    b.Press(Pad::Accept); // Cancel has default focus
    CHECK(!b.ui.AnyModal() && src.resets == 0);
    b.Press(Pad::Accept);
    b.Press(Pad::Up);
    b.Press(Pad::Accept);
    CHECK(!b.ui.AnyModal() && src.resets == 1);

    // Disconnected controller: only Vibration and Test rows exist
    b.arg.clear();
    src.connected = false;
    b.Settle();
    CHECK(src.Rows(false).size() == 2);
}

struct ShotSpec {
    const char *name;
    const char *arg;
    const char *family;
    const char *status;
    const char *focus;
    bool connected;
    Scheme scheme;
};

uitest::Image shoot(const ShotSpec &sp, int w, int h) {
    FakeHdRumble src;
    src.connected = sp.connected;
    src.family = sp.family;
    src.status = sp.status;
    src.initial_focus = sp.focus;
    HdRumbleText text;

    FontSpec fs;
    fs.scale = static_cast<float>(h) / 1080.0f;
    FontSet *fonts = BuildFonts(fs);
    ImGuiContext *ctx = ImGui::CreateContext(fonts ? fonts->atlas : nullptr);
    ImGui::SetCurrentContext(ctx);
    ImGuiIO &io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.LogFilename = nullptr;
    io.DisplaySize = ImVec2(static_cast<float>(w), static_cast<float>(h));
    io.DeltaTime = 1.0f / 60.0f;
    unsigned char *px = nullptr;
    int aw = 0, ah = 0;
    io.Fonts->GetTexDataAsRGBA32(&px, &aw, &ah);

    Ui ui;
    ui.SetFonts(fonts);
    ui.theme = Theme(sp.scheme, Contrast::Normal);
    uint64_t now = 1000;
    const char *header = (sp.arg && !strcmp(sp.arg, "advanced")) ? "HDrumble \xE2\x80\xBA Advanced" : "HDrumble";
    auto frame = [&](int entered) {
        now += 16;
        Input in;
        in.now_ms = now;
        in.pad_present = sp.connected;
        ImGui::NewFrame();
        ui.BeginFrame(ImGui::GetBackgroundDrawList(), static_cast<float>(w), static_cast<float>(h), in);
        ui.RectFill(0, 0, ui.W(), ui.H(), ui.theme.pal.background);
        ui.PageHeader("gamepad", header);
        ShellCtx sctx = {};
        sctx.arg = sp.arg;
        sctx.entered = entered;
        const PageRect r{0, ui.theme.m.header, ui.W(), ui.H() - ui.theme.m.hint_bar - ui.theme.m.header};
        hdrumble_view(ui, sctx, r, src, text);
        ui.HintBar({{Pad::Back, "Back"}, {Pad::Accept, "OK"}});
        ui.EndFrame();
        ImGui::Render();
    };
    frame(1);
    for (int i = 0; i < 6; ++i) frame(0);

    uitest::Image img(w, h);
    uitest::raster_draw_data(ImGui::GetDrawData(), img, IM_COL32(0, 0, 0, 255));
    ImGui::DestroyContext(ctx);
    FreeFonts(fonts);
    return img;
}

} // namespace

int main(int argc, char **argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: %s GOLDEN_DIR OUT_DIR\n", argv[0]);
        return 2;
    }
    const std::string gold = argv[1], out = argv[2];
    test_interactions();
    std::printf(g_fails ? "FAILED %d checks\n" : "ok checks\n", g_fails);

    uitest::GoldenOptions opt;
    opt.tolerance = 8;
    opt.max_ratio = 0.004;
    const ShotSpec shots[] = {
        {"pages_hdrumble_light", nullptr, "ds", "DualSense \xC2\xB7 USB", "##hdr_opt_trigger_strength", true, Scheme::Light},
        {"pages_hdrumble_dark", nullptr, "ds", "DualSense \xC2\xB7 USB", "##hdr_opt_dualsense_speaker_taps", true, Scheme::Dark},
        {"pages_hdrumble_advanced", "advanced", "ds", "DualSense \xC2\xB7 USB", "##hdr_opt_trigger_sensitivity", true, Scheme::Light},
        {"pages_hdrumble_xbox", nullptr, "xb", "Xbox controller \xC2\xB7 USB", "##hdr_opt_trigger_strength", true, Scheme::Light},
        {"pages_hdrumble_none", nullptr, "sw", "No controller connected", "##hdr_vibration", false, Scheme::Light},
    };
    for (const ShotSpec &sp : shots) {
        const uitest::Image img = shoot(sp, 960, 540);
        if (shoot(sp, 960, 540).rgba != img.rgba) {
            std::printf("FAIL %s: two renders differ\n", sp.name);
            g_fails++;
        }
        if (!uitest::golden_check(gold, out, sp.name, img, opt)) g_fails++;
    }
    std::printf(g_fails ? "FAILED %d\n" : "ok\n", g_fails);
    return g_fails ? 1 : 0;
}
