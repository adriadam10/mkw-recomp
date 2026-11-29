// The "whats_new" page: the version in use, the update on offer with its notes, and the links to the release notes.
// The runtime keeps no changelog of its own (the packages carry none), so the notes open on the project's releases page,
// as the start screen's What's new button did (ui/launcher/launcher.cpp update_card, page_tools).
#include "whats_new_view.h"

#include "pages_layout.h"

extern "C" {
#include "ui_text.h"
}

using namespace kit;

namespace pages {

namespace {
std::string T(UiTextId id) { return menu_text(id); }
}  // namespace

WhatsNewOut whats_new_view(Ui &ui, WhatsNewView &v, const PageRect &r) {
    WhatsNewOut out;
    const Palette &p = ui.theme.pal;
    const TypeScale &t = ui.theme.type;
    const lay::Column c = lay::column(ui, r, 1100);
    const UpdateState &u = v.u;
    const float off = lay::begin_scroll(ui, "whats_new", r);
    float y = r.y + 16 - off;

    ui.Text(Weight::ExtraBold, t.display, c.x0, y, p.text, "MKW Recomp " + v.version);
    y += t.display * kLine + 6;
    y += lay::para(ui, lay::fmt(menu_text(UI_WHATS_NEW_RUNNING), v.version.c_str()), c.x0, y, c.x1, p.text_muted, t.body, t.body_line) + 28;

    const bool offered = u.tag[0] && (u.phase == UPDATE_OFFER || u.phase == UPDATE_FETCHING || u.phase == UPDATE_READY ||
                                      u.phase == UPDATE_PREPARING || u.phase == UPDATE_PREPARED);
    if (offered) {   // the update on offer, with the way to its page
        const std::string title = lay::fmt(menu_text(UI_LAUNCH_UPDATE_TITLE), u.tag);
        const float pad = 30, lh = t.heading * kLine, h = pad + lh + 24 + 88 + pad;
        lay::card(ui, c.x0, y, c.x1, y + h, lay::Tone::Accent);
        ui.Icon("download", c.x0 + pad, y + pad + (lh - 44) / 2, 44, p.accent);
        ui.TextFit(Weight::SemiBold, t.heading, c.x0 + pad + 70, y + pad, p.accent, title, c.w() - 2 * pad - 70);
        ButtonSpec go;
        go.id = "whats_new.update";
        go.icon = "download";
        go.label = T(UI_TOOLS_UPDATES);
        go.kind = ButtonKind::Primary;
        go.is_default = true;
        if (ui.Button(go, c.x0 + pad, y + pad + lh + 24).activated) out.update = true;
        ButtonSpec notes;
        notes.id = "whats_new.offered";
        notes.label = T(UI_LAUNCH_WHATS_NEW);
        if (ui.Button(notes, c.x0 + pad + ui.ButtonWidth(go) + 24, y + pad + lh + 24).activated) out.notes_offered = true;
        y += h + 28;
    } else if (u.phase == UPDATE_CURRENT) {
        y += lay::state_line(ui, lay::Tone::Good, T(UI_TOOLS_UPDATE_CURRENT), c.x0, y, c.x1) + 24;
    }

    y += ui.Section(T(UI_LAUNCH_WHATS_NEW), c.x0, y, c.x1, 8);
    const struct {
        const char *id, *icon;
        UiTextId label;
        bool *flag;
    } rows[] = {{"whats_new.notes", "star", UI_WHATS_NEW_NOTES, &out.notes_running},
                {"whats_new.all", "globe", UI_WHATS_NEW_ALL, &out.all},
                {"whats_new.updates", "download", UI_TOOLS_UPDATES, &out.update}};
    for (const auto &row : rows) {
        RowSpec s;
        s.id = row.id;
        s.icon = row.icon;
        s.label = T(row.label);
        s.kind = RowKind::Chevron;
        s.is_default = !offered && row.flag == &out.notes_running;
        const Reply a = ui.ActionRow(s, c.x0, y, c.x1);
        if (a.activated) *row.flag = true;
        y += a.h;
    }
    lay::end_scroll(ui, y, off, r);
    return out;
}

}  // namespace pages
