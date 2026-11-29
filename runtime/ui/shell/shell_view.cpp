// The native start screen between the kit's BeginFrame and EndFrame (shell_view.h).
// The chrome follows MKWMP's launcher (github.com/anarqz/mkwmp, launcher/src/Mkwmp.App/MainWindow.xaml,
// Controls/PageHost.cs and ViewModels/ShellViewModel.cs, commit 77bbef6), released under MIT in this repo by its
// author.
#include "shell_view.h"

#include <algorithm>
#include <cstdio>

#include "shell.h"
#include "ui/launcher/launcher_setup.h"

extern "C" {
#include "ui_text.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

bool settings_modal(void); // ui/menu/settings_tabs.h (which brings Vulkan's headers along): a capture or question is up

namespace shell {

namespace {

View *g_active;

const char *PageIcon(Route::Kind kind) {
    switch (kind) {
    case Route::Settings: return "settings";
    case Route::Mods: return "package";
    case Route::Setup: return "folder";
    case Route::Update: return "download";
    case Route::Profiles: return "user";
    case Route::WhatsNew: return "bell";
    case Route::About: return "info";
    case Route::Tools: return "program";
    default: return "package";
    }
}

void CtxOpen(void *self, const char *page_id) {
    if (self && page_id) static_cast<View *>(self)->Open(page_id);
}
void CtxBack(void *self) {
    if (self) static_cast<View *>(self)->Back();
}
void CtxPlay(void *self) {
    if (self) static_cast<View *>(self)->Play();
}
void CtxQuit(void *self) {
    if (self) static_cast<View *>(self)->Quit();
}

kit::ToastKind ToastKindOf(uint32_t tone) {
    switch (tone) {
    case MKW_UI_TONE_OK: return kit::ToastKind::Success;
    case MKW_UI_TONE_WARN: return kit::ToastKind::Warning;
    case MKW_UI_TONE_ERROR: return kit::ToastKind::Error;
    default: return kit::ToastKind::Info;
    }
}

} // namespace

View::View(const Services &services) : services_(services) {
    stack_.Reset("home", 0);
    g_active = this;
}

View::~View() {
    if (g_active == this) g_active = nullptr;
}

View *View::Active() { return g_active; }

void View::Start(const char *first_page, uint64_t now_ms) {
    stack_.Reset("home", now_ms);
    asks_.clear();
    mod_pages_.clear();
    end_ = End::None;
    // straight onto the stack: the first frame shows it, with no transition from a home nobody saw
    if (first_page && *first_page && ParseRoute(first_page).kind != Route::Home && stack_.Push(first_page, now_ms)) stack_.Settle();
}

void View::Open(const std::string &page_id) { asks_.push_back({Ask::OpenPage, page_id}); }
void View::Back() { asks_.push_back({Ask::GoBack, ""}); }
void View::Play() { asks_.push_back({Ask::StartPlay, ""}); }
void View::Quit() { end_ = End::Quit; }

void View::Strings(kit::Ui &ui) {
    const char *lang = menu_lang();
    if (lang == strings_lang_) return;
    strings_lang_ = lang;
    ui.strings.ok = menu_text(UI_KEYPAD_OK);
    ui.strings.back = menu_text(UI_LAUNCH_BACK);
    ui.strings.cancel = menu_text(UI_LAUNCH_CANCEL);
}

// What the registry holds for the shell: pages the mods asked to show, toasts, and the notice of a mod that
// faulted (its registrations are gone already).
void View::FromRegistry(kit::Ui &ui) {
    uint32_t owner = 0;
    char id[UI_ID_MAX];
    while (ui_reg_nav_take(&owner, id)) {
        const std::string mod = OwnerName(owner);
        if (!id[0]) Back();
        else if (!mod.empty()) Open("mod:" + mod + "/" + id);
    }
    UiNotice notice;
    while (ui_reg_notice_take(&notice)) {
        rt_log("launcher: mod %s: %s", notice.mod, notice.detail);
        if (notice.kind != UI_NOTICE_FAULT) continue; // a declined mkw_ui_init is the log's: the mod chose it
        kit::ToastSpec t;
        t.id = std::string("fault:") + notice.mod;
        t.title = notice.mod;
        t.body = menu_text(UI_SHELL_MOD_FAULT);
        t.kind = kit::ToastKind::Error;
        t.stay_ms = 9000;
        ui.Toast(t);
    }
    const uint32_t version = ui_reg_version();
    if (version == toasts_seen_) return;
    UiReg toasts[UI_OWNER_TOASTS * 8];
    const int n = ui_reg_list(MKW_UI_TOAST, UI_OWNER_ANY, nullptr, toasts, static_cast<int>(sizeof toasts / sizeof *toasts));
    for (int i = 0; i < n; ++i) {
        const UiReg &r = toasts[i];
        kit::ToastSpec t;
        // the same id of the same mod replaces the card still shown (a download's progress)
        t.id = "mod:" + std::to_string(r.owner) + ":" + r.id;
        t.title = r.title;
        t.body = r.text;
        t.icon = NamedIcon(r.icon_kind, r.icon);
        t.kind = ToastKindOf(r.tone);
        t.stay_ms = r.seconds > 0 ? static_cast<uint32_t>(std::clamp(r.seconds, 1.0f, 60.0f) * 1000) : 5000;
        ui.Toast(t);
        ui_reg_remove_serial(r.serial); // the kit's stack shows it from here on
    }
    toasts_seen_ = ui_reg_version();
}

void View::LeaveTop() {
    const auto it = mod_pages_.find(stack_.Top().route.id);
    if (it != mod_pages_.end()) it->second->Leave();
}

void View::OpenNow(kit::Ui &ui, const std::string &id) {
    const Route route = ParseRoute(id);
    if (route.kind == Route::None) {
        rt_log("launcher: no page \"%.100s\": not opened", id.c_str());
        return;
    }
    if (route.kind == Route::Mod && !FindModPage(route.mod, route.arg, nullptr)) {
        rt_log("launcher: mod %s has no page \"%s\" (the mod is off, or registered none): not opened", route.mod.c_str(), route.arg.c_str());
        return;
    }
    if (route.kind == Route::Home) { // back to the bottom, whatever is open
        while (stack_.Depth() > 1) BackNow(ui);
        return;
    }
    const kit::FocusMemo memo = ui.Remember();
    if (!stack_.Push(id, ui.Now())) return;
    Entry &under = stack_.At(stack_.Depth() - 2);
    under.memo = memo;
    const auto it = mod_pages_.find(under.route.id);
    if (it != mod_pages_.end()) it->second->Leave();
    ui.Restore(kit::FocusMemo()); // the new page starts on its default stop
}

void View::BackNow(kit::Ui &ui) {
    if (stack_.Depth() <= 1) return;
    LeaveTop();
    mod_pages_.erase(stack_.Top().route.id);
    if (stack_.Pop(ui.Now())) ui.Restore(stack_.Top().memo);
}

void View::Navigate(kit::Ui &ui) {
    std::vector<Ask> asks;
    asks.swap(asks_);
    for (const Ask &a : asks) {
        if (a.type == Ask::OpenPage) {
            OpenNow(ui, a.id);
        } else if (a.type == Ask::GoBack) {
            BackNow(ui);
        } else if (end_ == End::None) {
            switch (services_.play ? services_.play() : shell::Play::NotReady) {
            case shell::Play::Start: end_ = End::Play; break;
            // the setup page shows the build of the game code Play waits for, or what is missing
            default: OpenNow(ui, "setup"); break;
            }
        }
    }
}

bool View::DrawMod(kit::Ui &ui, const Entry &top, PageRect r) {
    UiReg reg;
    if (!FindModPage(top.route.mod, top.route.arg, &reg) || (reg.flags & MKW_UI_HIDDEN)) return false; // turned off, faulted, removed
    ui.PageHeader(PageIcon(Route::Mod), reg.title[0] ? reg.title : top.route.mod.c_str());
    std::unique_ptr<ModPage> &page = mod_pages_[top.route.id];
    if (!page) page.reset(new ModPage());
    return page->Draw(ui, reg, r, top.entered, services_.texture);
}

void View::Frame(kit::Ui &ui) {
    Strings(ui);
    FromRegistry(ui);
    Navigate(ui);
    const kit::Metrics &m = ui.theme.m;
    ui.RectFill(0, 0, ui.W(), ui.H(), ui.theme.pal.background);
    hints_.clear();
    back_used_ = false;

    Entry &top = stack_.Top();
    ShellCtx ctx;
    ctx.open = CtxOpen, ctx.back = CtxBack, ctx.play = CtxPlay, ctx.quit = CtxQuit;
    ctx.self = this;
    ctx.arg = top.route.arg.empty() || top.route.kind == Route::Mod ? nullptr : top.route.arg.c_str();
    ctx.entered = top.entered ? 1 : 0;
    const bool home = top.route.kind == Route::Home;
    const float head = home ? 0 : m.header;
    const PageRect r{0, head, ui.W(), ui.H() - m.hint_bar - head};
    const int mark = ui.Mark();
    bool keep = true;
    if (home) {
        pages::home(ui, ctx, r);
    } else if (top.route.kind == Route::Mod) {
        keep = DrawMod(ui, top, r);
    } else {
        ui.PageHeader(PageIcon(top.route.kind), pages::title(top.route.id.c_str()));
        switch (top.route.kind) {
        case Route::Settings: pages::settings(ui, ctx, r); break;
        case Route::Mods: pages::mods(ui, ctx, r); break;
        case Route::Setup: pages::setup(ui, ctx, r); break;
        case Route::Update: pages::update(ui, ctx, r); break;
        case Route::Profiles: pages::profiles(ui, ctx, r); break;
        case Route::WhatsNew: pages::whats_new(ui, ctx, r); break;
        case Route::About: pages::about(ui, ctx, r); break;
        case Route::Tools: pages::tools(ui, ctx, r); break;
        default: break;
        }
    }
    top.entered = false;
    // the page that just came on top slides to its place and fades in; the hint bar stays where it is
    const Slide slide = stack_.SlideAt(ui.Now(), ui.theme.motion);
    if (slide.running) ui.Shift(mark, slide.dx, 0, slide.alpha);

    // while a setup runs its page stays: the player cancels it there, and does not lose sight of it by a stray B
    // nor does Back leave the settings while they capture a key or ask a question of their own (settings_modal)
    const bool held = (top.route.kind == Route::Setup && setup_state().running) || (top.route.kind == Route::Settings && settings_modal());
    std::vector<kit::Hint> hints = hints_;
    if (stack_.Depth() > 1 && !held) hints.push_back({kit::Pad::Back, ui.strings.back});
    hints.push_back({kit::Pad::Accept, ui.strings.ok});
    ui.HintBar(hints);

    if (!keep) {
        Back(); // a mod's page that is gone: the page under it
    } else if (ui.Pressed(kit::Pad::Back) && !back_used_ && !held) {
        const auto it = top.route.kind == Route::Mod ? mod_pages_.find(top.route.id) : mod_pages_.end();
        if (it == mod_pages_.end() || !it->second->Back(ui)) Back();
    }
    if (mods_changed_) {
        mods_changed_ = false;
        if (services_.mods_sync) services_.mods_sync();
    }
}

} // namespace shell

// ---- shell.h, for the pages
void shell_mods_changed(void) {
    if (shell::View *v = shell::View::Active()) v->ModsChanged();
}
void shell_back_used(void) {
    if (shell::View *v = shell::View::Active()) v->BackUsed();
}
void shell_hints(const std::vector<kit::Hint> &hints) {
    if (shell::View *v = shell::View::Active()) v->Hints(hints);
}
