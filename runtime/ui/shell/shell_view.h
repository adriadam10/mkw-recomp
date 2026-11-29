// The native start screen between the kit's BeginFrame and EndFrame (shell_view.cpp): the page on top of the stack
// with its transition, the header and the hint bar around it, Back, the pages' ShellCtx, the routing of page ids to
// pages::* and to the mods' pages, and what the UI registry sends up (pages a mod asks to open, toasts, the notice
// of a mod that faulted). No window, no SDL, no settings: the window host (shell_host.cpp) owns those and calls
// Frame; a test calls it on a headless context.
#pragma once

#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <vector>

#include "kit.h"
#include "pages.h"
#include "shell_launch.h"
#include "shell_modpage.h"
#include "shell_stack.h"

namespace pages {
// "home": the tiles, the state line and the dock, with the mods' home items (pages/home.cpp). It draws the whole
// stage above the hint bar: the home has no header.
void home(kit::Ui &ui, const ShellCtx &ctx, PageRect r);
} // namespace pages

namespace shell {

// What the host does for the view; a test gives its own. Each may stay unset.
struct Services {
    Play (*play)() = nullptr;      // the Play sequence (shell_launch.h LaunchPlay)
    void (*mods_sync)() = nullptr; // the enabled mods changed (plugin/ui_ext.h ui_ext_launcher_sync)
    TextureFn texture = nullptr;   // a mod's texture as the draw list's
};

enum class End : uint8_t { None, Play, Quit };

class View {
  public:
    explicit View(const Services &services);
    ~View();
    View(const View &) = delete;
    View &operator=(const View &) = delete;

    // The home at the bottom and, when first_page names another page, that page over it.
    void Start(const char *first_page, uint64_t now_ms);
    // One frame, between ui.BeginFrame and ui.EndFrame.
    void Frame(kit::Ui &ui);

    // What a page asks through its ShellCtx, done at the start of the next frame.
    void Open(const std::string &page_id);
    void Back();
    void Play();
    void Quit();

    End Ended() const { return end_; }
    void EndWith(End end) { end_ = end; } // the host: the setup Play waited for is done, the window was closed
    const Stack &Pages() const { return stack_; }

    // shell.h's calls of the pages land here.
    void ModsChanged() { mods_changed_ = true; }
    void BackUsed() { back_used_ = true; }
    void Hints(const std::vector<kit::Hint> &hints) { hints_ = hints; }
    static View *Active(); // the one made last and still there, or nullptr

  private:
    struct Ask {
        enum Type : uint8_t { OpenPage, GoBack, StartPlay } type;
        std::string id;
    };
    void Strings(kit::Ui &ui);
    void FromRegistry(kit::Ui &ui);
    void Navigate(kit::Ui &ui);
    void OpenNow(kit::Ui &ui, const std::string &id);
    void BackNow(kit::Ui &ui);
    void LeaveTop();
    bool DrawMod(kit::Ui &ui, const Entry &top, PageRect r);

    Services services_;
    Stack stack_;
    std::vector<Ask> asks_;
    std::map<std::string, std::unique_ptr<ModPage>> mod_pages_; // by the id of the stack entry showing it
    std::vector<kit::Hint> hints_;
    End end_ = End::None;
    bool mods_changed_ = false, back_used_ = false;
    uint32_t toasts_seen_ = 0; // the registry's version when its toasts were last taken
    const char *strings_lang_ = nullptr;
};

} // namespace shell
