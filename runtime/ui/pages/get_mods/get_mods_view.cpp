// The Get Mods page's drawing (get_mods_view.h): GameBanana's Mario Kart World mods as a grid of cards (a tile with the
// mod's picture, its name, its author and category, its likes), a search field (the kit's on-screen keyboard), the
// orders as chips (most downloaded, newest, most liked), the categories of the page shown as chips, the NSFW mods'
// choice, and pages. A opens a mod's page in a drawer at the right: its author, license and rating, its screenshots
// (A enlarges one), its files with Install behind a question, a link to GameBanana and its description. An install
// shows a card with the download's progress, then the import's; a result is a toast, and the Mods page's import takes
// over when the archive holds several mods. Pictures of a mod GameBanana rates mature are blurred unless the player
// chose to see them (the source decodes them blurred: the sharp picture is never in memory).
//
// GameBanana's Sounds (music and voices) are listed with its Mods as one list, and the categories end with a Sounds one
// that lists only them (GameBanana's own list of sounds: in the pool they may be pages away). A sound has no pictures, only an audio preview, so the preview is heard where a mod's pictures are seen: a
// sound's card that keeps the focus (or the pointer) kGbPreviewDelayMs plays it, leaving the card stops it, X pauses
// and plays it on (the X of the page is free: the search field's X clears its text, as before), and its page in the
// drawer says what it does.
//
// After MKWMP's launcher (github.com/anarqz/mkwmp, launcher/src/Mkwmp.App/Views/Mods/ModBrowserPage.xaml and
// ModStorePage.xaml, ViewModels/ModBrowserViewModel.cs, commit 77bbef6), released under MIT in this repo by its author,
// and the fork's older tab (ui/launcher/mods_browse.cpp), which stays as it is.
#include "get_mods_view.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

using namespace kit;

namespace pages {
namespace {

const char *const kDrawer = "gm.drawer";
const char *const kViewer = "gm.viewer";
const char *const kConfirm = "gm.confirm";
const char *const kProgress = "gm.progress";
constexpr float kPageWidth = 1360, kDrawerWidth = 1020, kCardSize = 316, kCardGap = 32;

// fmt with its first `token` replaced by arg (a translation without one keeps its text).
std::string Subst(const std::string &fmt, const char *token, const std::string &arg) {
    const size_t at = fmt.find(token);
    if (at == std::string::npos) return fmt;
    return fmt.substr(0, at) + arg + fmt.substr(at + 2);
}

ButtonSpec Small(const std::string &id, const std::string &label, ButtonKind kind, float height = 54, float pad = 24, float em = 22) {
    ButtonSpec b;
    b.id = id, b.label = label, b.kind = kind;
    b.height = height, b.pad = pad, b.em = em, b.min_width = 0;
    return b;
}

// A picture cropped to fill a box, or the card's plain art until it is on the screen's side.
void Picture(Ui &ui, const Rect &box, ImTextureID tex, float pw, float ph, float radius) {
    const Palette &p = ui.theme.pal;
    if (!tex || pw <= 0 || ph <= 0) {
        ui.RectFill(box.x0, box.y0, box.x1, box.y1, p.track, radius);
        ui.Icon("package", (box.x0 + box.x1) / 2 - 32, (box.y0 + box.y1) / 2 - 32, 64, p.text_muted, 1.8f);
        return;
    }
    const float want = box.W() / box.H(), have = pw / ph;
    ImVec2 uv0(0, 0), uv1(1, 1);
    if (have > want) uv0.x = (1 - want / have) / 2, uv1.x = 1 - uv0.x;
    else if (have < want) uv0.y = (1 - have / want) / 2, uv1.y = 1 - uv0.y;
    ui.DrawList()->AddImageRounded(tex, ui.P(box.x0, box.y0), ui.P(box.x1, box.y1), uv0, uv1, ui.C(0xFFFFFFFF), radius * ui.Scale());
}

struct View {
    Ui &ui;
    const ShellCtx &ctx;
    PageRect r;
    GetModsSource &src;
    const GetModsText &text;
    GetModsState &st;
    GbListing list;
    bool show_mature = false;
    const GbCard *focused_card = nullptr, *hovered_card = nullptr; // this frame's, among list's cards

    bool Blur(bool mature) const { return mature && !show_mature; }

    std::string MatureLabel() const { return text.mature + ": " + (show_mature ? text.mature_show : text.mature_blur); }

    // ---- the list's header: search, orders, the NSFW choice, categories; its height
    float Header(float x0, float y, float x1) {
        const float y0 = y;
        TextSpec search;
        search.id = "gm.search", search.label = text.search, search.placeholder = text.search, search.max_length = 60, search.field_width = 760;
        if (ui.TextRow(search, &st.query, x0, y, x1).changed) st.page = st.pool_page = 1, ClearCategory(), st.focus_first = true;
        y += ui.theme.m.row + 14;

        ui.BeginGroup("gm.filters");
        // the NSFW choice at the right
        ButtonSpec mature = Small("gm.mature", MatureLabel(), ButtonKind::Secondary);
        mature.icon = "eye";
        const float mw = ui.ButtonWidth(mature);
        if (ui.Button(mature, x1 - mw, y).activated) src.SetShowMature(!show_mature);
        // the orders (a search has none)
        if (st.query.empty()) {
            float x = x0;
            const struct {
                GbSort sort;
                const std::string &label;
            } sorts[] = {{GbSort::Downloads, text.sort_downloads}, {GbSort::New, text.sort_new}, {GbSort::Likes, text.sort_likes}};
            for (const auto &s : sorts) {
                ButtonSpec b = Small("gm.sort:" + std::to_string(static_cast<int>(s.sort)), s.label, s.sort == st.sort ? ButtonKind::Primary : ButtonKind::Secondary);
                if (ui.Button(b, x, y).activated && s.sort != st.sort) st.sort = s.sort, st.page = st.pool_page = 1, ClearCategory(), st.focus_first = true;
                x += ui.ButtonWidth(b) + 10;
            }
        }
        y += 54 + 14;
        // the categories this page has, then the sounds' (always: it asks for a list of its own); under Sounds, those of
        // the page of mods and sounds it left, so that every category stays offered
        const bool sounds = st.category == kGbSounds;
        if (!sounds && list.state == GbListing::Ready) st.pool_categories = GbCategories(list.cards);
        std::vector<std::string> cats = st.pool_categories;
        if (std::find(cats.begin(), cats.end(), kGbSounds) == cats.end()) cats.push_back(kGbSounds);
        if (!list.cards.empty() || sounds) {
            float x = x0;
            std::vector<std::string> all{""};
            all.insert(all.end(), cats.begin(), cats.end());
            for (size_t i = 0; i < all.size(); ++i) {
                const std::string &label = all[i].empty() ? text.all : all[i] == kGbSounds ? text.kind_sounds : all[i];
                ButtonSpec b = Small("gm.cat:" + std::to_string(i), label, all[i] == st.category ? ButtonKind::Primary : ButtonKind::Ghost, 48, 20, 21);
                const float w = ui.ButtonWidth(b);
                if (x + w > x1) x = x0, y += 48 + 8;
                if (ui.Button(b, x, y).activated) SetCategory(all[i]);
                x += w + 8;
            }
            y += 48 + 14;
        }
        ui.EndGroup();
        return y - y0;
    }

    // ---- the grid of cards; its height
    float Grid(float x0, float y, float x1) {
        const float w = x1 - x0;
        const int cols = std::max(1, static_cast<int>((w + kCardGap) / (kCardSize + kCardGap)));
        const float gx = x0 + (w - (static_cast<float>(cols) * kCardSize + static_cast<float>(cols - 1) * kCardGap)) / 2;
        const std::vector<int> shown = GbFiltered(list.cards, st.category);
        ui.BeginGroup("gm.grid");
        float bottom = y;
        for (size_t i = 0; i < shown.size(); ++i) {
            const GbCard &c = list.cards[static_cast<size_t>(shown[i])];
            const float cx = gx + static_cast<float>(i % static_cast<size_t>(cols)) * (kCardSize + kCardGap);
            const float cy = y + 14 + static_cast<float>(i / static_cast<size_t>(cols)) * (kCardSize + kCardGap);
            TileSpec t;
            const bool sound = c.kind == GbKind::Sound;
            t.id = "gm.card:" + std::to_string(c.Key()), t.title = c.name; // no icon: a card is too small for its art and its name
            t.subtitle = c.author + (c.category.empty() ? "" : "  \xC2\xB7  " + c.category);
            t.seed = "#" + std::to_string(c.id % 8);
            if (c.likes > 0) t.badge = std::to_string(c.likes);
            t.width = t.height = kCardSize;
            t.is_default = i == 0;
            // a sound has no pictures: the generated art, with what its preview does in the pill while it is heard
            // (the tile's own icon and bottom pill would cover its name and author: a small mark in the corner instead)
            const std::string heard = sound ? PreviewLabel(src.PreviewOf(c.audio), false) : "";
            if (!heard.empty()) t.badge = heard;
            if (!sound) t.image = src.Picture(c.thumb, Blur(c.Mature()), &t.image_w, &t.image_h);
            const Reply reply = ui.Tile(t, cx, cy);
            if (sound) ui.Icon("volume", cx + 28, cy + 26, 44, 0xFFFFFFFF, 2.2f);
            if (reply.activated) Open(c);
            if (reply.focused) focused_card = &c;
            else if (reply.hovered && !hovered_card) hovered_card = &c;
            bottom = cy + kCardSize;
        }
        ui.EndGroup();
        if (st.focus_first && !shown.empty()) {
            ui.SetFocus("gm.card:" + std::to_string(list.cards[static_cast<size_t>(shown[0])].Key()));
            st.focus_first = false;
        }
        return shown.empty() ? 0 : bottom - y + 14;
    }

    void Open(const GbCard &c) {
        st.drawer = c.id, st.drawer_kind = c.kind;
        st.viewer = -1;
    }

    // ---- a sound's preview
    // What a preview does, for a card's pill (list) or the drawer's line; "" when there is nothing to say.
    std::string PreviewLabel(GbPreview p, bool drawer) const {
        switch (p) {
        case GbPreview::Loading: return text.preview_loading;
        case GbPreview::Playing: return text.preview_playing;
        case GbPreview::Paused: return text.preview_paused;
        case GbPreview::Failed: return drawer ? text.preview_failed : "";
        default: return "";
        }
    }

    // The card the preview follows: the focused one, else the one under the pointer (the focus follows a mouse, not a
    // finger). A new card stops the last one's; a card kept kGbPreviewDelayMs plays its own, once per stay.
    void PreviewFollow() {
        const GbCard *c = focused_card ? focused_card : hovered_card;
        const int id = c ? c->Key() : 0;
        if (id != st.preview_card) {
            if (!st.preview_audio.empty()) src.PreviewStop();
            st.preview_card = id, st.preview_since = src.Now(), st.preview_done = 0;
            st.preview_audio = c ? c->audio : "";
            if (id) st.preview_done = id == st.preview_hold ? id : 0, st.preview_hold = 0;
        }
        if (id && !st.preview_audio.empty() && st.preview_done != id && src.Now() - st.preview_since >= kGbPreviewDelayMs) {
            src.PreviewPlay(st.preview_audio);
            st.preview_done = id;
        }
    }

    // X on a sound's card: pause, play on, or play again.
    void PreviewToggle() {
        const std::string &a = st.preview_audio;
        switch (src.PreviewOf(a)) {
        case GbPreview::Playing: src.PreviewPause(true); break;
        case GbPreview::Paused: src.PreviewPause(false); break;
        case GbPreview::Loading: break;
        default: src.PreviewPlay(a); break;
        }
        st.preview_done = st.preview_card;
    }

    void PreviewStop() {
        if (!st.preview_audio.empty()) src.PreviewStop();
        st.preview_card = st.preview_done = st.preview_hold = 0, st.preview_audio.clear();
    }

    void Page(int page) {
        if (page < 1 || page > list.Pages() || page == st.page) return;
        st.page = page, ClearCategory(), st.focus_first = true;
    }

    // A category filters this page's cards; Sounds is a list of its own (its first page), kept across pages, orders and
    // searches until another category is picked, which goes back to the page of mods and sounds Sounds left.
    void SetCategory(const std::string &category) {
        const bool to = category == kGbSounds, from = st.category == kGbSounds;
        if (to && !from) st.pool_page = st.page, st.page = 1, st.focus_first = true;
        if (from && !to) st.page = st.pool_page, st.focus_first = true;
        st.category = category;
    }
    void ClearCategory() {
        if (st.category != kGbSounds) st.category.clear();
    }

    float Pager(float x0, float y, float x1) {
        ui.BeginGroup("gm.pager");
        ButtonSpec prev = Small("gm.prev", text.prev, ButtonKind::Secondary, 66, 28, 24), next = Small("gm.next", text.next, ButtonKind::Secondary, 66, 28, 24);
        prev.enabled = st.page > 1, next.enabled = st.page < list.Pages();
        const float mid = (x0 + x1) / 2;
        const std::string label = Subst(Subst(text.page, "%d", std::to_string(st.page)), "%d", std::to_string(list.Pages()));
        const float lw = ui.TextWidth(Weight::SemiBold, 26, label);
        ui.Text(Weight::SemiBold, 26, mid - lw / 2, y + (66 - 26 * kLine) / 2, ui.theme.pal.text_muted, label);
        if (ui.Button(prev, mid - lw / 2 - 28 - ui.ButtonWidth(prev), y).activated) Page(st.page - 1);
        if (ui.Button(next, mid + lw / 2 + 28, y).activated) Page(st.page + 1);
        ui.EndGroup();
        return 66;
    }

    // ---- the list: the page itself
    void List() {
        const Palette &p = ui.theme.pal;
        const float top = r.y, bottom = r.y + r.h;
        const float w = std::min(kPageWidth, r.w - 2 * ui.theme.m.margin);
        const float x0 = r.x + (r.w - w) / 2, x1 = r.x + (r.w + w) / 2;
        ScrollSpec scroll;
        scroll.edge = 120;
        const std::string key = "gm.list:" + std::to_string(static_cast<int>(st.sort)) + ":" + std::to_string(st.page);
        const float off = ui.BeginScroll(key, Rect{x0 - 40, top, x1 + 40, bottom}, scroll);
        float y = top + 20 - off;
        const std::string blocked = src.Blocked();
        if (!blocked.empty()) {
            y += ui.Note(blocked, x0, y, x1, p.warn) + 10;
        } else {
            y += Header(x0, y, x1);
            if (list.state == GbListing::Loading) {
                ui.Spinner((x0 + x1) / 2, y + 120, 64);
                ui.Text(Weight::Regular, ui.theme.type.caption, (x0 + x1) / 2 - ui.TextWidth(Weight::Regular, ui.theme.type.caption, text.loading) / 2, y + 190, p.text_muted, text.loading);
                y += 260;
            } else if (list.state == GbListing::Failed) {
                y += ui.Note(Subst(text.error, "%s", list.error), x0, y, x1, p.bad) + 14;
                RowSpec again;
                again.id = "gm.retry", again.label = text.retry, again.icon = "download", again.kind = RowKind::Chevron, again.is_default = true;
                const Reply reply = ui.ActionRow(again, x0, y, x1);
                if (reply.activated) st.asked = false;
                y += reply.h;
            } else if (list.state == GbListing::Ready) {
                if (list.cards.empty()) y += ui.Note(text.none, x0, y + 10, x1) + 20;
                else y += Grid(x0, y, x1);
                if (list.Pages() > 1) y += 20 + Pager(x0, y + 20, x1);
            }
        }
        y += 34 + ui.Note(text.note, x0, y + 34, x1);
        ui.EndScroll(y + off - top + 50);
    }

    // ---- the install: the question, the progress, the result
    void AskInstall(const GbDetail &d, const GbFile &f) {
        ModalSpec q;
        q.id = kConfirm;
        q.title = Subst(Subst(text.confirm, "%s", f.name), "%s", d.author);
        if (!src.RiskAcked() && !text.risk.empty()) q.paras.push_back({text.risk, ModalPara::Warning});
        q.actions.push_back({src.RiskAcked() ? Subst(text.install, "%s", f.name) : text.risk_ack, ButtonKind::Primary, true, ""});
        q.bottom = text.cancel;
        ui.OpenModal(q);
        st.confirm_mod = d.id, st.confirm_file = f.id;
    }

    void InstallFlow(const GbDetail *shown) {
        const ModalResult asked = ui.PollModal(kConfirm);
        if (asked.state == ModalResult::Action && asked.index == 0 && shown && shown->id == st.confirm_mod) {
            for (const GbFile &f : shown->files)
                if (f.id == st.confirm_file) {
                    if (!src.RiskAcked()) src.AckRisk();
                    src.Install(st.drawer_kind, shown->id, f);
                }
        }
        if (asked.state != ModalResult::Open && asked.state != ModalResult::None) st.confirm_mod = st.confirm_file = 0;

        const ModalResult prog = ui.PollModal(kProgress); // before the card is shown again: a cancel is its Dismissed
        if (prog.state == ModalResult::Dismissed) src.CancelInstall();

        const GbInstall in = src.InstallState();
        if (in.state == GbInstall::Downloading || in.state == GbInstall::Importing) {
            ModalSpec m;
            m.id = kProgress;
            m.busy = true, m.dismissable = false;
            m.title = in.state == GbInstall::Downloading ? text.downloading : text.installing;
            if (in.state == GbInstall::Downloading) {
                char mb[64];
                snprintf(mb, sizeof mb, "%.1f / %.1f MB", static_cast<double>(in.done) / 1048576.0, static_cast<double>(in.size) / 1048576.0);
                m.body = in.file + (in.size > 0 ? "\n" + std::string(mb) : "");
            } else {
                m.body = in.file;
            }
            m.bottom = text.cancel;
            ui.OpenModal(m);
            st.installing = true;
        } else if (st.installing || ui.ModalOpen(kProgress)) {
            ui.CloseModal(kProgress);
            st.installing = false;
        }
        const bool asks = in.state == GbInstall::Variants || in.state == GbInstall::Save;
        if (in.state == GbInstall::Done || in.state == GbInstall::Failed || asks) {
            ToastSpec t;
            if (in.state == GbInstall::Done) t.kind = ToastKind::Success, t.title = text.installed, t.body = in.message;
            else if (in.state == GbInstall::Failed) t.kind = ToastKind::Error, t.title = text.failed, t.body = in.message;
            else t.kind = ToastKind::Info, t.title = text.installing, t.body = in.state == GbInstall::Save ? in.message : text.variants;
            ui.Toast(t);
            src.ClearInstall();
            if (asks && ctx.open) ctx.open(ctx.self, "mods"); // the Mods page asks: which one, or whether to import the save
        }
    }

    // ---- a mod's page: the drawer
    void Shots(const GbDetail &d, float x0, float& y, float x1) {
        const Palette &p = ui.theme.pal;
        const int cols = 3;
        const float gap = 16, w = (x1 - x0 - gap * (cols - 1)) / cols, h = w * 0.6f;
        const bool blur = Blur(d.Mature());
        ui.BeginGroup("gm.shots");
        for (size_t i = 0; i < d.shots.size(); ++i) {
            const float x = x0 + static_cast<float>(i % cols) * (w + gap), yy = y + static_cast<float>(i / cols) * (h + gap);
            const Rect box{x, yy, x + w, yy + h};
            float pw = 0, ph = 0;
            const ImTextureID tex = src.Picture(d.shots[i], blur, &pw, &ph);
            const std::string id = "gm.shot:" + std::to_string(i);
            // the ring first, the picture over its fill (drawn after it, the fill hid the focused picture)
            if (ui.Focused(id)) ui.FocusRing(box.x0 - 6, box.y0 - 6, box.x1 + 6, box.y1 + 6, ui.theme.m.radius_control, p.focus_fill, ui.theme.m.ring);
            Picture(ui, box, tex, pw, ph, ui.theme.m.radius_control);
            if (ui.Stop(id, box).activated) st.viewer = static_cast<int>(i);
        }
        ui.EndGroup();
        y += static_cast<float>((d.shots.size() + cols - 1) / cols) * (h + gap);
    }

    void Drawer(int mod) {
        const Palette &p = ui.theme.pal;
        const GbDetail d = src.Detail(st.drawer_kind, mod);
        std::string title = d.name, audio = d.audio;
        for (const GbCard &c : list.cards)
            if (c.id == mod && c.kind == st.drawer_kind) {
                if (title.empty()) title = c.name;
                if (audio.empty()) audio = c.audio;
            }
        const bool sound = st.drawer_kind == GbKind::Sound;
        const float bottom = r.y + r.h, header = ui.theme.m.header;
        DrawerSpec spec;
        spec.id = kDrawer, spec.icon = sound ? "volume" : "package", spec.title = title.empty() ? text.loading : title;
        spec.width = kDrawerWidth, spec.bottom = bottom;
        const Rect body = ui.BeginDrawer(spec);

        const float x0 = body.x0 + 52, x1 = body.x1 - 56;
        ScrollSpec scroll;
        scroll.edge = 110;
        const float off = ui.BeginScroll("gm.drawer.body:" + std::to_string(mod), Rect{x0 - 30, header, x1 + 30, bottom}, scroll);
        float y = header + 26 - off;
        if (d.state == GbDetail::Loading || d.state == GbDetail::None) {
            ui.Spinner((x0 + x1) / 2, y + 120, 64);
            y += 260;
        } else if (d.state == GbDetail::Failed) {
            y += ui.Note(Subst(text.error, "%s", d.error), x0, y, x1, p.bad) + 14;
            RowSpec again;
            again.id = "gm.d.retry", again.label = text.retry, again.icon = "download", again.kind = RowKind::Chevron, again.is_default = true;
            const Reply reply = ui.ActionRow(again, x0, y, x1);
            if (reply.activated) src.Open(st.drawer_kind, mod);
            y += reply.h;
        } else {
            const float em = ui.theme.type.caption, line = ui.theme.type.caption_line;
            y += ui.TextWrap(Weight::SemiBold, 28, x0, y, p.text_muted, Subst(text.by, "%s", d.author) + (d.version.empty() ? "" : "  \xC2\xB7  " + d.version), x1 - x0, 38) + 4;
            if (!d.license.empty()) y += ui.TextWrap(Weight::Regular, em, x0, y, p.text_muted, Subst(text.license, "%s", d.license), x1 - x0, line);
            if (!d.ratings.empty()) y += ui.TextWrap(Weight::Regular, em, x0, y, p.warn, Subst(text.rated, "%s", d.ratings), x1 - x0, line);
            y += 18;
            if (sound && !audio.empty()) { // where a mod's pictures are: what its preview does (no stop: the focus goes to Files)
                const GbPreview state = src.PreviewOf(audio);
                const std::string said = PreviewLabel(state, true);
                const float size = 34;
                ui.Icon("volume", x0, y + 2, size, state == GbPreview::Playing ? p.accent : p.text_muted, 1.8f);
                const float h = ui.TextWrap(Weight::SemiBold, em, x0 + size + 14, y + (size - line) / 2 + 2, state == GbPreview::Failed ? p.warn : p.text_muted, text.preview + (said.empty() ? "" : ": " + said), x1 - x0 - size - 14, line);
                y += std::max(size + 4, h) + 22;
            }
            if (!d.shots.empty()) {
                Shots(d, x0, y, x1);
                if (Blur(d.Mature())) y += ui.TextWrap(Weight::Regular, em, x0, y, p.text_muted, text.blurred, x1 - x0, line) + 6;
            }
            y += ui.Section(text.files, x0, y, x1, 36) + 8;
            bool first = true;
            for (const GbFile &f : d.files) {
                RowSpec row;
                row.id = "gm.file:" + std::to_string(f.id), row.label = f.name, row.icon = "download", row.kind = RowKind::Chevron;
                row.value = GbSizeText(f.size), row.enabled = f.clean, row.is_default = first && f.clean;
                if (!f.note.empty()) row.captions.push_back({f.note, 0});
                if (!f.clean) row.captions.push_back({text.unsafe, p.warn});
                const Reply reply = ui.ActionRow(row, x0, y, x1);
                if (reply.activated) AskInstall(d, f);
                y += reply.h;
                first = first && !f.clean;
            }
            RowSpec open;
            open.id = "gm.d.open", open.label = text.open, open.icon = "globe", open.kind = RowKind::Chevron, open.is_default = d.files.empty();
            const Reply reply = ui.ActionRow(open, x0, y, x1);
            if (reply.activated) src.OpenUrl(d.url);
            y += reply.h;
            if (!d.text.empty()) {
                y += ui.Section(text.description, x0, y, x1, 40) + 8;
                const float pad = 26, h = static_cast<float>(ui.Lines(Weight::Regular, em, d.text, x1 - x0 - 2 * pad).size()) * line + 2 * pad;
                ui.RectFill(x0, y, x1, y + h, p.surface, ui.theme.m.radius_card);
                ui.TextWrap(Weight::Regular, em, x0 + pad, y + pad, p.text, d.text, x1 - x0 - 2 * pad, line);
                y += h;
            }
        }
        ui.EndScroll(y + off - header + 40);
        ui.EndLayer();
    }

    // ---- a screenshot, enlarged
    void Viewer(const GbDetail &d) {
        const int n = static_cast<int>(d.shots.size());
        if (n == 0) {
            st.viewer = -1;
            return;
        }
        st.viewer = std::clamp(st.viewer, 0, n - 1);
        const Rect all{0, 0, ui.W(), ui.H()};
        ui.BeginLayer(kViewer, all, true);
        ui.RectFill(0, 0, ui.W(), ui.H(), 0xF2000000);
        const float margin = 220, top = 120, bottom = ui.H() - 150;
        const bool blur = Blur(d.Mature());
        const size_t at = static_cast<size_t>(st.viewer);
        float pw = 0, ph = 0;
        ImTextureID tex = blur ? 0 : src.Picture(d.full[at], false, &pw, &ph); // the original, unless it is hidden
        if (!tex) tex = src.Picture(d.shots[at], blur, &pw, &ph);                 // the small one until the original has come
        if (tex && pw > 0 && ph > 0) {
            const float k = std::min((ui.W() - 2 * margin) / pw, (bottom - top) / ph), w = pw * k, h = ph * k;
            const float x = (ui.W() - w) / 2, y = top + (bottom - top - h) / 2;
            ui.DrawList()->AddImageRounded(tex, ui.P(x, y), ui.P(x + w, y + h), ImVec2(0, 0), ImVec2(1, 1), ui.C(0xFFFFFFFF), 12 * ui.Scale());
        } else {
            ui.Spinner(ui.W() / 2, (top + bottom) / 2, 64);
        }
        ButtonSpec close = Small("gm.v.close", text.close, ButtonKind::Secondary, 66, 28, 24);
        close.icon = "close";
        close.is_default = true;
        ButtonSpec prev = Small("gm.v.prev", text.prev, ButtonKind::Secondary, 66, 28, 24), next = Small("gm.v.next", text.next, ButtonKind::Secondary, 66, 28, 24);
        prev.enabled = st.viewer > 0, next.enabled = st.viewer < n - 1;
        const float by = ui.H() - 120, mid = ui.W() / 2;
        char count[32];
        snprintf(count, sizeof count, "%d / %d", st.viewer + 1, n);
        const float cw = ui.TextWidth(Weight::SemiBold, 28, count);
        ui.Text(Weight::SemiBold, 28, mid - cw / 2, by + (66 - 28 * kLine) / 2, 0xFFFFFFFF, count);
        if (ui.Button(prev, mid - cw / 2 - 28 - ui.ButtonWidth(prev), by).activated && st.viewer > 0) st.viewer--;
        if (ui.Button(next, mid + cw / 2 + 28, by).activated && st.viewer < n - 1) st.viewer++;
        if (ui.Button(close, ui.W() - 56 - ui.ButtonWidth(close), 36).activated) st.viewer = -1;
        ui.EndLayer();
    }
};

} // namespace

std::vector<int> GbFiltered(const std::vector<GbCard> &cards, const std::string &category) {
    std::vector<int> out;
    for (int i = 0; i < static_cast<int>(cards.size()); ++i) {
        const GbCard &c = cards[static_cast<size_t>(i)];
        const bool sound = c.kind == GbKind::Sound;
        if (category.empty() || (category == kGbSounds ? sound : !sound && c.category == category)) out.push_back(i);
    }
    return out;
}

void get_mods_view(Ui &ui, const ShellCtx &ctx, PageRect r, GetModsSource &src, const GetModsText &text, GetModsState &st) {
    if (ctx.entered) {
        src.Enter();
        int mod = 0, file = 0;
        if (src.TakeLink(&mod, &file)) { // a 1-Click link: the mod's page, then the question about that file
            st.drawer = mod, st.drawer_kind = GbKind::Mod, st.link_file = file, st.viewer = -1;
        } else if (ctx.arg && *ctx.arg && atoi(ctx.arg) > 0) {
            st.drawer = atoi(ctx.arg), st.drawer_kind = GbKind::Mod, st.viewer = -1; // get_mods/<id> names a mod
        }
        if (src.Listing().state == GbListing::Failed) st.asked = false;
    }
    src.Poll();
    View v{ui, ctx, r, src, text, st, {}, src.ShowMature()};
    const bool sounds = st.category == kGbSounds;
    if (src.Blocked().empty() && (!st.asked || st.asked_query != st.query || st.asked_sort != st.sort || st.asked_page != st.page || st.asked_sounds != sounds)) {
        v.PreviewStop(); // another list: the cards are gone
        src.Browse(st.query, st.sort, st.page, sounds);
        st.asked = true, st.asked_query = st.query, st.asked_sort = st.sort, st.asked_page = st.page, st.asked_sounds = sounds;
    }
    v.list = src.Listing();
    if (!st.category.empty() && !sounds && GbFiltered(v.list.cards, st.category).empty() && v.list.state == GbListing::Ready) st.category.clear();

    // a mod's page is asked for when it opens
    const int drawer_key = st.drawer_kind == GbKind::Sound ? -st.drawer : st.drawer;
    if (drawer_key != st.opened) {
        st.opened = drawer_key;
        if (st.drawer > 0) src.Open(st.drawer_kind, st.drawer);
    }
    GbDetail detail;
    if (st.drawer > 0) detail = src.Detail(st.drawer_kind, st.drawer);
    // the 1-Click link's file: asked as soon as the page is there
    if (st.link_file > 0 && detail.id == st.drawer && detail.state == GbDetail::Ready) {
        const GbFile *found = nullptr;
        for (const GbFile &f : detail.files)
            if (f.id == st.link_file && f.clean) found = &f;
        if (found && src.InstallBlocked().empty()) v.AskInstall(detail, *found);
        else if (!found) ui.Toast({"", text.failed, text.unsafe, "", ToastKind::Warning, 5000});
        st.link_file = 0;
    }
    v.InstallFlow(st.drawer > 0 ? &detail : nullptr);

    const bool back = ui.Pressed(Pad::Back);
    if (st.viewer >= 0) {
        if (back || ui.LayerDismissed(kViewer)) {
            st.viewer = -1;
            if (back) src.BackUsed();
        } else if (ui.Pressed(Pad::Left) && st.viewer > 0) {
            st.viewer--;
        } else if (ui.Pressed(Pad::Right) && st.viewer + 1 < static_cast<int>(detail.shots.size())) {
            st.viewer++;
        }
    } else if (st.drawer > 0 && (back || ui.LayerDismissed(kDrawer))) {
        const int was = drawer_key;
        st.drawer = 0;
        if (back) src.BackUsed();
        if (st.drawer_kind == GbKind::Sound) { // back on its card: the preview ends with its page, and X plays it again
            v.PreviewStop();
            st.preview_hold = was;
        }
    }

    const bool list_on_top = st.drawer == 0 && st.viewer < 0;
    if (list_on_top) {
        std::vector<Hint> hints;
        if (v.list.Pages() > 1) {
            if (st.page > 1) hints.push_back({Pad::LB, text.hint_page_prev});
            if (st.page < v.list.Pages()) hints.push_back({Pad::RB, text.hint_page_next});
        }
        // X: a sound's preview, while its card has the focus (the search field keeps its own X, clearing its text)
        const bool can_preview = st.preview_card != 0 && !st.preview_audio.empty(); // only a sound has audio
        if (can_preview) {
            const GbPreview pv = src.PreviewOf(st.preview_audio);
            hints.push_back({Pad::X, pv == GbPreview::Playing || pv == GbPreview::Loading ? text.preview_pause : text.preview_play});
        }
        hints.push_back({Pad::Y, v.MatureLabel()});
        src.Hints(hints);
        if (can_preview && ui.Pressed(Pad::X)) v.PreviewToggle();
        if (ui.Pressed(Pad::Y)) src.SetShowMature(!v.show_mature);
        if (ui.Pressed(Pad::LB)) v.Page(st.page - 1);
        if (ui.Pressed(Pad::RB)) v.Page(st.page + 1);
    }
    const int shown = st.drawer;
    const GbKind shown_kind = st.drawer_kind;
    v.List();
    if (st.drawer == 0 && st.viewer < 0) v.PreviewFollow(); // under a drawer: its card's on
    // a card opened the drawer this frame: it is drawn from the next one, when the list's stops are behind it
    if (shown > 0 && shown == st.drawer && shown_kind == st.drawer_kind) {
        v.Drawer(shown);
        if (st.viewer >= 0) v.Viewer(detail);
    }
}

} // namespace pages
