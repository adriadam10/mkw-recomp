// Test of the native start screen's shell (runtime/ui/shell) and its home (runtime/ui/pages/home.cpp) with no window,
// GPU, SDL or runtime: shell_stack.cpp, shell_view.cpp, shell_modpage.cpp, home.cpp and the real UI registry
// (registry.c) are built with the kit, and the rest of the runtime is the stubs below (the other core pages, the
// state the home reads, the platform's lock and guard).
//   1. the page ids' routes and the stack: push, back, replace, the depth limit, the transition's slide and fade;
//   2. the view on a headless context: pages opened and left with their argument and "entered", the focus given
//      back, Back taken by a page, Play (start, or the setup first) and Quit, and a fake mod in the registry: its
//      home items activated, its [sidebar | content] page built, a toggle's event answered by the next build, Back
//      from the content to the sidebar, its pages closed under the player, its toast and its fault notice;
//   3. golden pictures at 960 x 540: the home with the mod's items (light and dark), the mod's page, a core page.
// Usage: t_ui_shell GOLDEN_DIR OUT_DIR     (UPDATE_GOLDEN=1 rewrites the goldens)
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "golden.h"
#include "raster.h"

#include "kit.h"
#include "pages.h"
#include "registry.h"
#include "shell.h"
#include "shell_stack.h"
#include "shell_view.h"
#include "ui/launcher/launcher_lastrun.h"
#include "ui/launcher/launcher_players.h"
#include "ui/launcher/launcher_setup.h"
#include "ui/launcher/launcher_update.h"

extern "C" {
#include "platform/platform.h"
}

using namespace kit;
using namespace shell;

static int g_fails = 0;
#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            g_fails++;                                                       \
        }                                                                    \
    } while (0)

// ---------------------------------------------------------------- the runtime around the shell
static struct World {
    int game_present = 1;
    const char *gone = nullptr;
    int gpu_bad = 0, fullscreen = 0;
    SetupState setup = {};
    UpdateState update = {};
    LastRun last = {};
    shell::Play play_answer = shell::Play::Start;
    int plays = 0, syncs = 0;
    // what the stub pages saw
    std::string page, arg;
    int entered = 0, frames = 0;
    bool take_back = false, ask_back = false;
    std::string ask_open;
} W;

extern "C" {
void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
uint64_t plat_now_ns(void) {
    static uint64_t t;
    return t += 1000;
}
int plat_guard_run(void (*fn)(void *arg), void *arg, PlatCrash *why) {
    (void)why;
    fn(arg);
    return 1;
}
uint8_t *plat_file_read(const char *path, uint64_t *size) {
    (void)path, (void)size;
    return nullptr;
}
void rt_log(const char *fmt, ...) { (void)fmt; }
extern const char rt_port_version[];
const char rt_port_version[] = "0.0.0-test";
const char *menu_lang(void) { return "en"; }
const char *cfg_game_dir(void) { return "game"; }
int rt_game_present(void) { return W.game_present; }
const char *shell_files_gone(void) { return W.gone; }
int shell_gpu_bad(void) { return W.gpu_bad; }
int shell_fullscreen(int set) {
    if (set >= 0) W.fullscreen = set;
    return W.fullscreen;
}
}
SetupState setup_state(void) { return W.setup; }
UpdateState update_state(void) { return W.update; }
LastRun lastrun_state(void) { return W.last; }
const char *launcher_player_name(void) { return "Tester"; }
bool settings_modal(void) { return false; }

// The other core pages: a line saying which, and what the shell told them.
static void StubPage(const char *name, Ui &ui, const ShellCtx &ctx, PageRect r) {
    W.page = name;
    W.arg = ctx.arg ? ctx.arg : "";
    W.entered += ctx.entered;
    W.frames++;
    ui.Text(Weight::Regular, 30, r.x + 160, r.y + 40, ui.theme.pal.text, std::string("The ") + name + " page" + (ctx.arg ? std::string(": ") + ctx.arg : ""));
    RowSpec row;
    row.id = std::string(name) + ".row";
    row.label = "A row of the page";
    row.kind = RowKind::Chevron;
    ui.Row(row, r.x + 160, r.y + 120, r.x + r.w - 160);
    if (W.take_back && ui.Pressed(Pad::Back)) shell_back_used();
    if (W.ask_back) W.ask_back = false, ctx.back(ctx.self);
    if (!W.ask_open.empty()) {
        const std::string id = W.ask_open;
        W.ask_open.clear();
        ctx.open(ctx.self, id.c_str());
    }
    shell_hints({{Pad::X, "Hint"}});
}
namespace pages {
void settings(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("settings", ui, ctx, r); }
void mods(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("mods", ui, ctx, r); }
void get_mods(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("get_mods", ui, ctx, r); }
void setup(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("setup", ui, ctx, r); }
void update(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("update", ui, ctx, r); }
void profiles(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("profiles", ui, ctx, r); }
void whats_new(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("whats_new", ui, ctx, r); }
void about(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("about", ui, ctx, r); }
void tools(Ui &ui, const ShellCtx &ctx, PageRect r) { StubPage("tools", ui, ctx, r); }
} // namespace pages

static shell::Play PlayStub() {
    W.plays++;
    return W.play_answer;
}
static void SyncStub() { W.syncs++; }
static ImTextureID g_white_tex;
static ImVec2 g_white_uv;
static ImTextureID TextureStub(uint32_t handle) { return handle == 7 ? g_white_tex : 0; }

// ---------------------------------------------------------------- a mod in the registry
enum { kMod = 3 };
static struct Mod {
    int sound = 1, quality = 1, builds = 0, opened = 0, toggled = 0, pressed = 0, card = 0, list_action = -1;
    double volume = 40;
    char name[32] = "Tester";
} M;

static void ModCanvas(const MkwUiCanvas *c, void *user) {
    (void)user;
    // two triangles: a bar across the box, in the mod's own colour, sampling a white texel of "its" texture
    const MkwDrawVert v[4] = {{0, 0, g_white_uv.x, g_white_uv.y, 0xFF3A8A2F}, {c->width, 0, g_white_uv.x, g_white_uv.y, 0xFF3A8A2F},
                              {c->width, c->height, g_white_uv.x, g_white_uv.y, 0xFFB86A1E}, {0, c->height, g_white_uv.x, g_white_uv.y, 0xFFB86A1E}};
    const uint16_t idx[6] = {0, 1, 2, 0, 2, 3};
    MkwDrawCmd cmd = {};
    cmd.clip[0] = -50, cmd.clip[1] = -50, cmd.clip[2] = c->width * 0.75f, cmd.clip[3] = c->height + 50; // the registry cuts it to the box
    cmd.texture = 7;
    cmd.idx_count = 6;
    MkwDrawList list = {};
    list.vtx = v, list.idx = idx, list.cmd = &cmd;
    list.n_vtx = 4, list.n_idx = 6, list.n_cmd = 1;
    c->triangles(c, &list, 1);
}

static void BuildGeneral(const MkwUiBuilder *b, void *user) {
    (void)user;
    M.builds++;
    M.opened += b->opened;
    b->section(b, "General");
    if (b->row_toggle(b, "sound", "Sound in menus", "Plays a sound when the focus moves.", &M.sound)) M.toggled++;
    static const char *const kQuality[] = {"Low", "Normal", "High"};
    b->row_choice(b, "quality", "Quality", nullptr, kQuality, 3, &M.quality);
    b->row_range(b, "volume", "Volume", nullptr, 0, 100, 5, "%.0f %%", &M.volume);
    b->row_text(b, "name", "Name", "Type a name", M.name, sizeof M.name, 0);
    if (b->row_action(b, "signin", "Account", "Signed in", nullptr)) M.pressed++;
    b->text(b, MKW_UI_TONE_WARN, "A paragraph in the warning tone, wrapped to the pane.");
    const MkwUiIcon icon = {MKW_UI_ICON_NAMED, 0, "globe"};
    if (b->card(b, "card", "A card", "With a line of text under its title.", &icon, MKW_UI_TONE_INFO)) M.card++;
    b->canvas(b, "cam", 0, 60, ModCanvas, nullptr);
    if (b->button(b, "apply", "Apply", MKW_UI_BUTTON_PRIMARY)) M.pressed++;
}

static void BuildPeople(const MkwUiBuilder *b, void *user) {
    (void)user;
    b->section(b, "People");
    b->list_begin(b, "people", "Nobody yet");
    static const char *const kActions[] = {"Invite", "Remove"};
    const MkwUiIcon icon = {MKW_UI_ICON_NAMED, 0, "user"};
    const int a = b->list_item(b, "ana", "Ana", "In a race", &icon, 2, kActions, 2);
    if (a >= 2) M.list_action = a - 2;
    b->list_item(b, "ben", "Ben", "Away", &icon, 0, nullptr, 0);
    b->list_end(b);
    b->busy(b, "Looking for more");
}

static int g_card_pressed;
static void CardPressed(void *user) {
    (void)user;
    g_card_pressed++;
}

static uint32_t Reg(uint32_t kind, uint32_t variant, const char *id, const char *title, const char *text = "", const char *icon = "",
                    const char *page = "", int32_t badge = 0, MkwUiBuildFn build = nullptr, const char *parent = "", int32_t order = 0) {
    UiReg r = {};
    r.owner = kMod, r.kind = kind, r.variant = variant, r.badge = badge, r.order = order;
    snprintf(r.id, sizeof r.id, "%s", id);
    snprintf(r.title, sizeof r.title, "%s", title);
    snprintf(r.text, sizeof r.text, "%s", text);
    snprintf(r.page, sizeof r.page, "%s", page);
    snprintf(r.parent, sizeof r.parent, "%s", parent);
    if (*icon) r.icon_kind = MKW_UI_ICON_NAMED, snprintf(r.icon, sizeof r.icon, "%s", icon);
    r.build = build;
    const char *why = nullptr;
    const uint32_t serial = ui_reg_set(&r, &why);
    if (!serial) std::printf("FAIL registering %s: %s\n", id, why ? why : "?"), g_fails++;
    return serial;
}

static void ModOn() {
    M = Mod();
    g_card_pressed = 0;
    CHECK(ui_reg_owner_open(kMod, "fake"));
    Reg(MKW_UI_PAGE, MKW_UI_LAYOUT_SIDEBAR_CONTENT, "options", "Fake Mod");
    Reg(MKW_UI_NAV_ITEM, 0, "general", "General", "", "settings", "", 0, BuildGeneral, "options", 0);
    Reg(MKW_UI_NAV_ITEM, 0, "people", "People", "", "friends", "", 0, BuildPeople, "options", 1);
    Reg(MKW_UI_HOME_ITEM, MKW_UI_HOME_DOCK, "dock", "Fake Friends", "", "friends", "options", MKW_UI_BADGE_DOT);
    Reg(MKW_UI_HOME_ITEM, MKW_UI_HOME_SIDEBAR, "side", "Friends", "", "friends", "options", 3);
    UiReg card = {};
    card.owner = kMod, card.kind = MKW_UI_HOME_ITEM, card.variant = MKW_UI_HOME_CARD, card.badge = 2;
    snprintf(card.id, sizeof card.id, "card");
    snprintf(card.title, sizeof card.title, "Play Online");
    snprintf(card.text, sizeof card.text, "2 friends racing");
    card.icon_kind = MKW_UI_ICON_NAMED, snprintf(card.icon, sizeof card.icon, "globe");
    card.activate = CardPressed;
    CHECK(ui_reg_set(&card, nullptr) != 0);
}
static void ModOff() { ui_reg_owner_close(kMod); }

// ---------------------------------------------------------------- logic, no drawing
static void test_routes() {
    Route r = ParseRoute("home");
    CHECK(r.kind == Route::Home && r.base == "home" && r.arg.empty());
    r = ParseRoute("settings/graphics");
    CHECK(r.kind == Route::Settings && r.base == "settings" && r.arg == "graphics" && r.id == "settings/graphics");
    CHECK(ParseRoute("mods/mkwmp").kind == Route::Mods && ParseRoute("mods/mkwmp").arg == "mkwmp");
    CHECK(ParseRoute("setup").kind == Route::Setup && ParseRoute("update").kind == Route::Update);
    CHECK(ParseRoute("profiles").kind == Route::Profiles && ParseRoute("whats_new").kind == Route::WhatsNew);
    CHECK(ParseRoute("about").kind == Route::About && ParseRoute("tools").kind == Route::Tools);
    r = ParseRoute("mod:mkwmp/options");
    CHECK(r.kind == Route::Mod && r.mod == "mkwmp" && r.arg == "options" && r.base == "mod:mkwmp");
    CHECK(ParseRoute("mod:mkwmp/online/lobby").arg == "online/lobby"); // a page id may hold a '/'
    // what names no page
    for (const char *bad : {"", "nope", "settings/", "home/x", "tools/x", "mod:", "mod:mkwmp", "mod:/options", "mod:mkwmp/", "Settings"})
        CHECK(ParseRoute(bad).kind == Route::None);
    CHECK(ParseRoute(std::string(200, 'a')).kind == Route::None);
}

static void test_stack() {
    const kit::Motion motion;
    Stack s;
    CHECK(s.Reset("home", 1000) && s.Depth() == 1 && s.Top().route.kind == Route::Home && s.Top().entered);
    CHECK(!s.SlideAt(1000, motion).running); // the first page is just there
    CHECK(!s.Pop(1000));                     // nothing under the root
    CHECK(!s.Push("nope", 1000) && s.Depth() == 1);
    s.Top().entered = false;

    CHECK(s.Push("settings", 2000) && s.Depth() == 2 && s.Last() == Nav::Forward && s.Top().entered);
    CHECK(!s.Push("settings", 2000) && s.Depth() == 2); // the page on top already
    Slide a = s.SlideAt(2000, motion);
    CHECK(a.running && a.dx == 56 && a.alpha == 0); // from 56 units to the right, transparent
    a = s.SlideAt(2090, motion);
    CHECK(a.running && a.dx > 0 && a.dx < 28 && std::fabs(a.alpha - 0.5f) < 0.01f); // cubic out: past half way; the fade is linear
    a = s.SlideAt(2200, motion);
    CHECK(a.running && a.alpha == 1 && a.dx > 0); // opaque at 180 ms, still arriving
    a = s.SlideAt(2220, motion);
    CHECK(!a.running && a.dx == 0 && a.alpha == 1);

    CHECK(s.Push("settings/graphics", 3000) && s.Depth() == 3 && s.Top().route.arg == "graphics");
    s.Top().entered = false;
    s.At(1).entered = false;
    CHECK(s.Pop(4000) && s.Depth() == 2 && s.Last() == Nav::Back);
    CHECK(s.Top().route.id == "settings" && s.Top().entered); // on top again: "entered" once more
    a = s.SlideAt(4000, motion);
    CHECK(a.running && a.dx == -56); // back: from the left
    CHECK(s.Replace("mods", 5000) && s.Depth() == 2 && s.Top().route.kind == Route::Mods && s.Last() == Nav::Forward);
    CHECK(!s.Replace("nope", 5000) && s.Top().route.kind == Route::Mods);

    // the depth has a limit
    CHECK(s.Reset("home", 0));
    int pushed = 0;
    for (int i = 0; i < 40; ++i) pushed += s.Push(i % 2 ? "settings" : "mods", 0) ? 1 : 0;
    CHECK(pushed == Stack::kMaxDepth - 1 && s.Depth() == Stack::kMaxDepth);
    CHECK(!s.Reset("nope", 0) && s.Depth() == 1 && s.Top().route.kind == Route::Home); // an unknown root: the home
    s.Push("settings", 100);
    s.Settle();
    CHECK(!s.SlideAt(100, motion).running);
}

// ---------------------------------------------------------------- the view, on a headless context
struct Bench {
    FontSet *fonts = nullptr;
    ImGuiContext *ctx = nullptr;
    Ui ui;
    View *view = nullptr;
    uint64_t now = 1000;

    Bench() {
        FontSpec spec;
        spec.scale = 0.5f; // small bakes: the checks do not look at pixels
        fonts = BuildFonts(spec);
        ctx = ImGui::CreateContext(fonts ? fonts->atlas : nullptr);
        ImGui::SetCurrentContext(ctx); // CreateContext keeps another current context current
        ImGuiIO &io = ImGui::GetIO();
        io.IniFilename = nullptr;
        io.LogFilename = nullptr;
        io.DisplaySize = ImVec2(1920, 1080);
        io.DeltaTime = 1.0f / 60.0f;
        if (fonts) {
            unsigned char *px = nullptr;
            int w = 0, h = 0;
            io.Fonts->GetTexDataAsRGBA32(&px, &w, &h);
        }
        g_white_tex = io.Fonts->TexID ? io.Fonts->TexID : static_cast<ImTextureID>(1);
        g_white_uv = io.Fonts->TexUvWhitePixel;
        ui.SetFonts(fonts);
        Services services;
        services.play = PlayStub, services.mods_sync = SyncStub, services.texture = TextureStub;
        view = new View(services);
        view->Start(nullptr, now);
        W = World();
    }
    ~Bench() {
        delete view;
        ImGui::DestroyContext(ctx);
        FreeFonts(fonts);
    }
    // One frame, `ms` after the last.
    void Frame(Input in = Input(), uint64_t ms = 100) {
        ImGui::SetCurrentContext(ctx);
        now += ms;
        in.now_ms = now;
        in.pad_present = true;
        ImGui::NewFrame();
        ui.BeginFrame(ImGui::GetBackgroundDrawList(), 1920, 1080, in);
        view->Frame(ui);
        ui.EndFrame();
        ImGui::Render();
    }
    void Frames(int n) {
        for (int i = 0; i < n; ++i) Frame();
    }
    void Press(Pad b) {
        Input in;
        in.pressed = Bit(b);
        Frame(in);
        Frames(2); // what the press asked is done at the next frame's start and drawn
    }
    const Route &Top() const { return view->Pages().Top().route; }
};

static void test_view() {
    Bench b;
    b.Frames(2);
    CHECK(b.Top().kind == Route::Home && b.view->Pages().Depth() == 1);
    CHECK(b.ui.Focus() == "home.play"); // the Play tile has the focus

    // a page opened with its argument; "entered" once
    b.ui.SetFocus("home.dock.settings");
    b.Frame();
    b.view->Open("settings/graphics");
    b.Frames(3);
    CHECK(b.Top().kind == Route::Settings && b.view->Pages().Depth() == 2);
    CHECK(W.page == "settings" && W.arg == "graphics" && W.entered == 1 && W.frames == 3);
    CHECK(b.ui.Focus() == "settings.row"); // the new page's own stop, not the home's
    CHECK(View::Active() == b.view);

    // an id that names no page changes nothing; neither does the page on top again
    b.view->Open("nope");
    b.view->Open("settings/graphics");
    b.Frames(2);
    CHECK(b.view->Pages().Depth() == 2);

    // a page over a page, asked by the page itself; then Back through its ShellCtx
    W.ask_open = "about";
    b.Frames(3);
    CHECK(b.Top().kind == Route::About && b.view->Pages().Depth() == 3 && W.page == "about" && W.arg.empty());
    W.ask_back = true;
    b.Frames(3);
    CHECK(b.Top().kind == Route::Settings && W.entered == 3); // settings, about, settings again

    // Back taken by the page (shell.h shell_back_used): the stack stays
    W.take_back = true;
    b.Press(Pad::Back);
    CHECK(b.view->Pages().Depth() == 2);
    W.take_back = false;
    // Back: the home again, its focus where it was
    b.Press(Pad::Back);
    CHECK(b.Top().kind == Route::Home && b.view->Pages().Depth() == 1);
    CHECK(b.ui.Focus() == "home.dock.settings");
    b.Press(Pad::Back); // on the root: nothing
    CHECK(b.view->Pages().Depth() == 1 && b.view->Ended() == End::None);

    // the dock's own buttons open their pages
    b.Press(Pad::Accept);
    CHECK(b.Top().kind == Route::Settings && W.arg.empty());
    b.view->Open("home"); // "home" from anywhere: back to the bottom
    b.Frames(2);
    CHECK(b.view->Pages().Depth() == 1);

    // Play: not ready (or a code mod to build) shows the setup; ready starts the game
    b.ui.SetFocus("home.play");
    b.Frame();
    W.play_answer = shell::Play::Setup;
    b.Press(Pad::Accept);
    CHECK(W.plays == 1 && b.Top().kind == Route::Setup && b.view->Ended() == End::None);
    b.Press(Pad::Back);
    W.play_answer = shell::Play::NotReady;
    b.view->Play();
    b.Frames(2);
    CHECK(W.plays == 2 && b.Top().kind == Route::Setup);
    b.Press(Pad::Back);
    W.play_answer = shell::Play::Start;
    b.Press(Pad::Accept);
    CHECK(W.plays == 3 && b.view->Ended() == End::Play);

    // Quit from the dock; the fullscreen button asks the host
    Bench q;
    q.Frames(2);
    q.ui.SetFocus("home.dock.fullscreen");
    q.Frame();
    q.Press(Pad::Accept);
    CHECK(W.fullscreen == 1 && q.view->Ended() == End::None);
    q.ui.SetFocus("home.dock.quit");
    q.Frame();
    q.Press(Pad::Accept);
    CHECK(q.view->Ended() == End::Quit);

    // a start on another page: over the home, at once
    Bench s;
    s.view->Start("setup", s.now);
    s.Frame();
    CHECK(s.Top().kind == Route::Setup && s.view->Pages().Depth() == 2 && !s.view->Pages().SlideAt(s.now, s.ui.theme.motion).running);
    s.Press(Pad::Back);
    CHECK(s.Top().kind == Route::Home);

    // the Mods page said the enabled mods changed: the host is told once, at the frame's end
    shell_mods_changed();
    CHECK(W.syncs == 0);
    s.Frame();
    s.Frame();
    CHECK(W.syncs == 1);
}

static void test_mod() {
    Bench b;
    b.Frames(2);
    // without the mod: none of its pages opens, the home has none of its items
    b.view->Open("mod:fake/options");
    b.Frames(2);
    CHECK(b.view->Pages().Depth() == 1);
    b.ui.SetFocus("home.dock:3:dock");
    b.Frames(2);
    CHECK(b.ui.Focus() != "home.dock:3:dock"); // no such stop: the focus went to a real one

    ModOn();
    b.Frames(2);
    // its card on the home runs its callback (it names no page)
    b.ui.SetFocus("home.card:3:card");
    b.Frame();
    CHECK(b.ui.Focus() == "home.card:3:card");
    b.Press(Pad::Accept);
    CHECK(g_card_pressed == 1 && b.view->Pages().Depth() == 1);
    // its side entry and its dock icon open its page
    b.ui.SetFocus("home.side:3:side");
    b.Frame();
    b.Press(Pad::Accept);
    CHECK(b.Top().kind == Route::Mod && b.Top().mod == "fake" && b.Top().arg == "options");
    b.Press(Pad::Back);
    b.Press(Pad::Back); // from the content to the sidebar first, then the page goes
    CHECK(b.Top().kind == Route::Home);
    b.ui.SetFocus("home.dock:3:dock");
    b.Frame();
    b.Press(Pad::Accept);
    CHECK(b.Top().kind == Route::Mod && b.view->Pages().Depth() == 2);

    // the page: the first sidebar entry is shown and built every frame, "opened" once
    CHECK(M.builds >= 2 && M.opened == 2); // opened twice by now: from the side entry, from the dock
    // a toggle: the press is an event, the next build answers it and holds the new value
    b.ui.SetFocus("mp:sound");
    b.Frame();
    CHECK(b.ui.Focus() == "mp:sound");
    b.Press(Pad::Accept);
    CHECK(M.sound == 0 && M.toggled == 1);
    // a range steps on the mod's own grid
    b.ui.SetFocus("mp:volume");
    b.Frame();
    b.Press(Pad::Right);
    CHECK(M.volume == 45);
    // an action row, a card and a button answer was_activated
    b.ui.SetFocus("mp:signin");
    b.Frame();
    b.Press(Pad::Accept);
    b.ui.SetFocus("mp:apply");
    b.Frame();
    b.Press(Pad::Accept);
    CHECK(M.pressed == 2);
    b.ui.SetFocus("mp:card");
    b.Frame();
    b.Press(Pad::Accept);
    CHECK(M.card == 1);

    // Back from the content: to the sidebar, the page stays; moving down the sidebar shows the other entry
    b.Press(Pad::Back);
    CHECK(b.view->Pages().Depth() == 2 && b.ui.Focus() == "mp.side:general");
    b.Press(Pad::Down);
    CHECK(b.ui.Focus() == "mp.side:people");
    b.Frames(2);
    // a list item's actions are asked in a modal: the second one
    b.ui.SetFocus("mp:ana");
    b.Frame();
    b.Press(Pad::Accept);
    CHECK(b.ui.ModalOpen("mp.actions"));
    b.Press(Pad::Up); // the focus starts on Cancel, under the list
    b.Press(Pad::Accept);
    b.Frames(2);
    CHECK(M.list_action == 1 && !b.ui.AnyModal());

    // the mod asks for a page itself (MkwUiApi.open), and for the page before
    b.Press(Pad::Back);
    b.Press(Pad::Back);
    CHECK(b.Top().kind == Route::Home);
    CHECK(ui_reg_nav_request(kMod, "options"));
    b.Frames(3);
    CHECK(b.Top().kind == Route::Mod);
    CHECK(ui_reg_nav_request(kMod, ""));
    b.Frames(3);
    CHECK(b.Top().kind == Route::Home);

    // a toast of the mod's becomes a card of the kit's and leaves the registry
    b.ui.toasts.Clear();
    Reg(MKW_UI_TOAST, 0, "hello", "Ana is online", "Press to join");
    b.Frames(2);
    CHECK(b.ui.toasts.Cards().size() == 1 && b.ui.toasts.Cards()[0].toast.title == "Ana is online");
    UiReg left[4];
    CHECK(ui_reg_list(MKW_UI_TOAST, UI_OWNER_ANY, nullptr, left, 4) == 0);

    // the mod goes while its page is on top (turned off on the Mods page, or a fault): the page under it is back
    b.view->Open("mod:fake/options");
    b.Frames(3);
    CHECK(b.Top().kind == Route::Mod);
    ui_reg_notice(kMod, UI_NOTICE_FAULT, "its build faulted");
    ModOff();
    b.Frames(4);
    CHECK(b.Top().kind == Route::Home && b.view->Pages().Depth() == 1);
    bool told = false;
    for (const ToastCard &c : b.ui.toasts.Cards()) told = told || (c.toast.kind == ToastKind::Error && c.toast.title == "fake");
    CHECK(told); // the fault's notice, once, under the mod's name
    b.ui.SetFocus("home.card:3:card");
    b.Frames(2);
    CHECK(b.ui.Focus() != "home.card:3:card"); // its home items went with it
}

// ---------------------------------------------------------------- the pictures
struct Shot {
    Ui ui;
    View *view = nullptr;
    FontSet *fonts = nullptr;
    int w = 960, h = 540;
    uint64_t now = 0;
    std::string page, focus;
};

static void shot_setup(void *user) {
    Shot &s = *static_cast<Shot *>(user);
    FontSpec spec;
    spec.scale = static_cast<float>(s.h) / 1080.0f;
    spec.atlas = ImGui::GetIO().Fonts; // the harness builds it
    s.fonts = BuildFonts(spec);
    s.ui.SetFonts(s.fonts);
}

// Two frames a second apart: the page's transition has ended by the one that is rasterised.
static void shot_draw(void *user) {
    Shot &s = *static_cast<Shot *>(user);
    g_white_tex = ImGui::GetIO().Fonts->TexID;
    g_white_uv = ImGui::GetIO().Fonts->TexUvWhitePixel;
    if (!s.now) s.view->Start(s.page.empty() ? nullptr : s.page.c_str(), 1000);
    s.now += 1000;
    Input in;
    in.now_ms = s.now;
    in.pad_present = true;
    s.ui.BeginFrame(ImGui::GetBackgroundDrawList(), static_cast<float>(s.w), static_cast<float>(s.h), in);
    s.view->Frame(s.ui);
    if (!s.focus.empty()) s.ui.SetFocus(s.focus);
    s.ui.EndFrame();
}

static uitest::Image shoot(const char *page, const char *focus, Scheme scheme) {
    Shot s;
    s.page = page, s.focus = focus;
    s.ui.theme = Theme(scheme, Contrast::Normal);
    Services services;
    services.play = PlayStub, services.mods_sync = SyncStub, services.texture = TextureStub;
    s.view = new View(services);
    uitest::Image img = uitest::render_frame(s.w, s.h, IM_COL32(0, 0, 0, 255), shot_draw, &s, shot_setup);
    delete s.view;
    FreeFonts(s.fonts);
    return img;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        std::fprintf(stderr, "usage: %s GOLDEN_DIR OUT_DIR\n", argv[0]);
        return 2;
    }
    const std::string gold = argv[1], out = argv[2];

    test_routes();
    test_stack();
    test_view();
    test_mod();
    std::printf(g_fails ? "FAILED %d checks\n" : "ok checks\n", g_fails);

    // Text is rasterised by stb_truetype and the ring's colours go through sin and cos: a C library may round those
    // differently, so a few edge pixels may differ a little between systems (as tests/ui/kit).
    uitest::GoldenOptions opt;
    opt.tolerance = 8;
    opt.max_ratio = 0.004;
    W = World();
    W.update.phase = UPDATE_OFFER;
    snprintf(W.update.tag, sizeof W.update.tag, "v9.9.9");
    ModOn();
    const struct {
        const char *name, *page, *focus;
        Scheme scheme;
    } shots[] = {
        {"shell_home", "", "", Scheme::Light},
        {"shell_home_dark", "", "home.dock:3:dock", Scheme::Dark},
        {"shell_mod_page", "mod:fake/options", "mp:sound", Scheme::Light},
        {"shell_page", "settings/graphics", "", Scheme::Light},
    };
    for (const auto &shot : shots) {
        const uitest::Image img = shoot(shot.page, shot.focus, shot.scheme);
        if (shoot(shot.page, shot.focus, shot.scheme).rgba != img.rgba) {
            std::printf("FAIL %s: two renders differ\n", shot.name);
            g_fails++;
        }
        if (!uitest::golden_check(gold, out, shot.name, img, opt)) g_fails++;
    }
    // the home without any mod, and with the game files missing: nothing of a mod is left on it
    ModOff();
    W.update = UpdateState();
    W.game_present = 0;
    if (!uitest::golden_check(gold, out, "shell_home_plain", shoot("", "home.files", Scheme::Light), opt)) g_fails++;
    std::printf(g_fails ? "FAILED %d\n" : "ok\n", g_fails);
    return g_fails ? 1 : 0;
}
