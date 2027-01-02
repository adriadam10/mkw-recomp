// The Get Mods page's drawing (get_mods_view.cpp): GameBanana's Mario Kart World mods, or its sounds, as a grid of cards
// over a source of mods. The page (get_mods.cpp) gives it the runtime's GameBanana job (get_mods_gb.cpp); the tests
// (tests/runtime/ui/pages)
// give it a fake one, so nothing here knows cfg, a process, the mods' import, a window or a texture upload.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "get_mods_parse.h"
#include "pages.h"

namespace pages {

// What an install is doing: the file downloaded, then handed to the Mods page's import.
struct GbInstall {
    enum State : uint8_t {
        Idle,
        Downloading,
        Importing,
        Done,     // message: what was imported
        Failed,   // message: why
        Variants, // the archive holds several mods: the Mods page asks which
        Save,     // message: it is a saved game, and the Mods page asks whether to import it
    } state = Idle;
    std::string file, message;
    long long done = 0, size = 0;
};

// The words of the page (the page takes them from the runtime's catalog). %s / %d: as the catalog's texts.
struct GetModsText {
    std::string search = "Search", sort = "Sort By", sort_downloads = "Most downloaded", sort_new = "Newest", sort_likes = "Most liked";
    std::string all = "All", loading = "Loading...", none = "No mods found";
    std::string by = "by %s", license = "License: %s", rated = "Content rating: %s", open = "Open its GameBanana page";
    std::string install = "Install %s", confirm = "Download %s by %s from GameBanana and install it?";
    std::string unsafe = "Not offered: GameBanana's virus scan has not marked this file clean";
    std::string page = "Page %d of %d", error = "GameBanana did not answer: %s", retry = "Try again";
    std::string mature = "NSFW mods", mature_blur = "Obfuscate", mature_show = "Show";
    std::string blurred = "The pictures are blurred: GameBanana marks this mod as mature.";
    std::string note = "Mods are made by their authors and downloaded from GameBanana when you install them. This project is not affiliated with GameBanana or the mods' authors, and does not host, review or endorse mods. Each mod has its own license.";
    std::string files = "Files", description = "Description", prev = "Previous", next = "Next";
    std::string downloading = "Downloading", installing = "Installing the Mod", installed = "Mod installed", failed = "The mod was not installed";
    std::string risk, risk_ack = "I understand", cancel = "Cancel", back = "Back", close = "Close", ok = "OK";
    std::string hint_page_prev = "Previous", hint_page_next = "Next", variants = "This archive holds several mods: pick the one to import";
    std::string blocked_title = "Get Mods";
    std::string kind_sounds = "Sounds"; // the category that lists GameBanana's sounds alone
    std::string preview = "Preview", preview_play = "Play", preview_pause = "Pause", preview_playing = "Playing";
    std::string preview_paused = "Paused", preview_loading = "Loading...", preview_failed = "The preview could not be played";
};

class GetModsSource {
  public:
    virtual ~GetModsSource() = default;
    virtual void Enter() {} // the page came on screen
    virtual void Poll() {}  // every frame: what a job left
    // Why nothing can be listed here (no setup tools: the network job is a script); "": it can.
    virtual std::string Blocked() { return ""; }
    // Why nothing can be installed (no game files); "": it can.
    virtual std::string InstallBlocked() { return ""; }

    // The list: asked for again whenever the section, the query, the order or the page differ from the last ask.
    // Mods and sounds as one list; sounds: GameBanana's sounds alone (the Sounds category).
    virtual void Browse(const std::string &query, GbSort sort, int page, bool sounds) = 0;
    virtual GbListing Listing() = 0;
    // A mod's or a sound's page: asked for, then read each frame (a page seen before comes at once).
    virtual void Open(GbKind kind, int mod) = 0;
    virtual GbDetail Detail(GbKind kind, int mod) = 0;
    // A preview picture: its texture (0 until it is on the screen's side), asked for; blur: never sharp.
    virtual ImTextureID Picture(const std::string &url, bool blur, float *w, float *h) {
        (void)url, (void)blur, (void)w, (void)h;
        return 0;
    }

    // NSFW mods (MKW_GB_MATURE): shown, or blurred.
    virtual bool ShowMature() { return false; }
    virtual void SetShowMature(bool) {}
    virtual bool RiskAcked() { return true; }
    virtual void AckRisk() {}

    virtual void Install(GbKind /*kind*/, int /*mod*/, const GbFile & /*file*/) {}
    virtual GbInstall InstallState() { return {}; }
    virtual void CancelInstall() {}
    virtual void ClearInstall() {} // the result is read: back to idle

    // The 1-Click link the program was started with: its mod and file, once (0 mod: none).
    virtual bool TakeLink(int *mod, int *file) {
        (void)mod, (void)file;
        return false;
    }
    virtual void OpenUrl(const std::string &) {}
    // A sound's audio preview (one at a time): from the start, or on from its pause; paused; stopped; what it does.
    virtual void PreviewPlay(const std::string &) {}
    virtual void PreviewPause(bool) {}
    virtual void PreviewStop() {}
    virtual GbPreview PreviewOf(const std::string &) { return GbPreview::Idle; }
    // Milliseconds, for the wait before a sound's card plays (the tests set it).
    virtual uint64_t Now() { return 0; }
    // The shell: this frame's Back was the page's own; the page's hints.
    virtual void BackUsed() {}
    virtual void Hints(const std::vector<kit::Hint> &) {}
};

// How long a sound's card keeps the focus (or the pointer) before its preview plays: long enough that going across the
// grid does not start each card's on the way, short enough to feel at once.
constexpr uint64_t kGbPreviewDelayMs = 400;

struct GetModsState {
    std::string query;        // what the search asks (the field's text)
    GbSort sort = GbSort::Downloads;
    int page = 1;
    std::string category;     // "": every category of this page; kGbSounds: the sounds' own list
    std::vector<std::string> pool_categories; // the last page of mods and sounds' categories: still offered under Sounds
    int pool_page = 1;        // the page of mods and sounds that Sounds left, back when another category is picked
    bool asked = false;       // the list for (asked_*) was asked of the source
    std::string asked_query;
    GbSort asked_sort = GbSort::Downloads;
    int asked_page = 0;
    bool asked_sounds = false;
    int drawer = 0;           // the mod (or sound) whose page is open
    GbKind drawer_kind = GbKind::Mod;
    int opened = 0;           // the page asked of the source: its card's Key()
    bool focus_first = false; // a new page of cards: the focus goes to the first
    int viewer = -1;          // the screenshot enlarged
    int link_file = 0;        // a 1-Click link's file, asked once its page is there
    int confirm_mod = 0, confirm_file = 0; // the install question
    bool installing = false;  // the download and the import, behind the progress card
    std::string last_toast;
    // a sound's preview: the card with the focus (else the pointer), since when, its audio, and the card whose preview
    // was started for this stay (it plays once per stay: X plays it again)
    int preview_card = 0;  // the card's Key()
    uint64_t preview_since = 0;
    std::string preview_audio;
    int preview_done = 0;
    int preview_hold = 0; // a card whose page just closed: back on it, its preview waits for X
};

// The cards a category shows (all of them for ""), as indexes into `cards`.
std::vector<int> GbFiltered(const std::vector<GbCard> &cards, const std::string &category);

// One frame of the page in `r`. ctx.arg ("get_mods/<mod id>") opens that mod's page when the page is entered.
void get_mods_view(kit::Ui &ui, const ShellCtx &ctx, PageRect r, GetModsSource &src, const GetModsText &text, GetModsState &st);

} // namespace pages
