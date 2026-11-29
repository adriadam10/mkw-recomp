// A mod's page on screen (shell_modpage.h): registry descriptors drawn with the kit.
#include "shell_modpage.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

#include "kit_icons.h"
#include "ui/launcher/launcher_players.h"

extern "C" {
#include "ui_text.h"
}

namespace shell {

namespace {

const char *const kStop = "mp:";         // before a descriptor's id: the kit's stop
const char *const kSide = "mp.side";     // the sidebar list
const char *const kActions = "mp.actions"; // the modal of a list item's actions

uint32_t ToneColour(const kit::Palette &p, uint32_t tone) {
    switch (tone) {
    case MKW_UI_TONE_DIM: return p.text_muted;
    case MKW_UI_TONE_INFO: return p.accent;
    case MKW_UI_TONE_OK: return p.good;
    case MKW_UI_TONE_WARN: return p.warn;
    case MKW_UI_TONE_ERROR: return p.bad;
    default: return p.text;
    }
}

std::vector<kit::Caption> Captions(const char *desc) {
    std::vector<kit::Caption> c;
    if (desc && *desc) c.push_back({desc, 0});
    return c;
}

// A range's value as its row shows it. The format is the registry's to check (registry.c fmt_ok: one double
// conversion and nothing else that reads an argument), so it is safe to hand to snprintf.
std::string RangeText(const char *fmt, double v) {
    char out[96];
#if defined(__clang__) || defined(__GNUC__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wformat-nonliteral"
#endif
    snprintf(out, sizeof out, fmt && *fmt ? fmt : "%g", v);
#if defined(__clang__) || defined(__GNUC__)
#pragma GCC diagnostic pop
#endif
    return out;
}

} // namespace

std::string OwnerName(uint32_t owner) {
    char name[UI_ID_MAX];
    return ui_reg_owner_name(owner, name, sizeof name) ? std::string(name) : std::string();
}

bool FindModPage(const std::string &mod, const std::string &page, UiReg *out) {
    if (mod.empty() || page.empty()) return false;
    // a mod may have several plugin files, each an owner of its own under the mod's name
    for (uint32_t owner = 1; owner < UI_OWNERS; ++owner) {
        if (ui_reg_owner_state(owner) != UI_OWNER_OPEN || OwnerName(owner) != mod) continue;
        if (ui_reg_find(owner, MKW_UI_PAGE, page.c_str(), out)) return true;
    }
    return false;
}

std::string NamedIcon(uint32_t icon_kind, const char *icon) {
    return icon_kind == MKW_UI_ICON_NAMED && icon && *icon && kit::HasIcon(icon) ? std::string(icon) : std::string();
}

ModPage::ModPage() : page_pass_(ui_pass_new()), entry_pass_(ui_pass_new()) {}

ModPage::~ModPage() {
    Leave();
    ui_pass_free(page_pass_);
    ui_pass_free(entry_pass_);
}

void ModPage::Leave() {
    if (page_serial_) ui_reg_events_drop(page_serial_);
    if (entry_serial_) ui_reg_events_drop(entry_serial_);
    page_serial_ = entry_serial_ = 0;
    held_.clear();
    action_serial_ = 0;
}

void ModPage::Send(uint32_t serial, const UiItem &it, uint32_t type, int32_t ivalue, double num, const char *text) {
    ui_reg_event(serial, it.id, type, ivalue, num, text);
    if (type != UI_EV_VALUE) return;
    Held &h = held_[std::to_string(serial) + "/" + it.id];
    h.num = it.kind == UI_ITEM_RANGE ? num : ivalue;
    h.text = text ? text : "";
    h.frames = 3; // this frame's event reaches the next build; its answer is drawn the frame after
}

const ModPage::Held *ModPage::HeldFor(uint32_t serial, const char *id) const {
    const auto it = held_.find(std::to_string(serial) + "/" + id);
    return it == held_.end() ? nullptr : &it->second;
}

bool ModPage::Back(kit::Ui &ui) {
    if (!sidebar_ || selected_.empty()) return false;
    const std::string side = std::string(kSide) + ":";
    if (ui.Focus().compare(0, side.size(), side) == 0) return false; // on the sidebar already: the page goes
    ui.SetFocus(side + selected_);
    return true;
}

bool ModPage::Draw(kit::Ui &ui, const UiReg &reg, PageRect r, bool entered, TextureFn texture) {
    if (!page_pass_ || !entry_pass_) return false;
    for (auto it = held_.begin(); it != held_.end();) it = --it->second.frames <= 0 ? held_.erase(it) : std::next(it);
    const kit::Metrics &m = ui.theme.m;
    UiBuildInfo info;
    info.host = host_;
    info.scale = ui.Scale();
    info.language = menu_lang();
    info.profile_name = host_ == MKW_UI_HOST_GAME ? profile_.c_str() : launcher_player_name();
    sidebar_ = reg.variant == MKW_UI_LAYOUT_SIDEBAR_CONTENT;

    // the sidebar's entries, and the one shown
    UiReg navs[UI_OWNER_NAVS];
    int n_navs = 0, shown = -1;
    std::vector<kit::SidebarItem> entries;
    if (sidebar_) {
        const int all = ui_reg_list(MKW_UI_NAV_ITEM, reg.owner, reg.id, navs, UI_OWNER_NAVS);
        for (int i = 0; i < all; ++i) {
            if (navs[i].flags & MKW_UI_HIDDEN) continue;
            navs[n_navs] = navs[i];
            kit::SidebarItem e;
            e.key = navs[i].id;
            e.title = navs[i].title;
            e.icon = NamedIcon(navs[i].icon_kind, navs[i].icon);
            e.locked = (navs[i].flags & MKW_UI_DISABLED) != 0;
            entries.push_back(e);
            if (selected_ == navs[i].id) shown = n_navs;
            ++n_navs;
        }
        if (shown < 0 && n_navs > 0) shown = 0;
    }
    const std::string now_selected = shown >= 0 ? navs[shown].id : "";
    const bool entry_opened = entered || now_selected != selected_;
    selected_ = now_selected;

    // the builds: the page's own, then the shown entry's
    const auto build = [&](UiPass *pass, uint32_t *last, const UiReg *what, bool opened) -> int {
        const uint32_t serial = what && what->build ? what->serial : 0;
        if (*last && *last != serial) ui_reg_events_drop(*last);
        *last = serial;
        if (!serial) return UI_BUILD_GONE;
        info.opened = opened;
        return ui_reg_build(pass, serial, &info);
    };
    const int page_built = build(page_pass_, &page_serial_, &reg, entered);
    if (page_built == UI_BUILD_FAULT) return false;
    const int entry_built = build(entry_pass_, &entry_serial_, shown >= 0 ? &navs[shown] : nullptr, entry_opened);
    if (entry_built == UI_BUILD_FAULT) return false;
    if (!sidebar_ && page_built != UI_BUILD_OK) return false; // a [content] page without content

    float x0 = 160, x1 = ui.W() - 160;
    const float top = r.y, bottom = r.y + r.h;
    if (sidebar_) {
        const kit::Rect area{m.margin, top, m.margin + m.sidebar, bottom};
        const int picked = ui.Sidebar(kSide, entries, shown, area);
        if (picked >= 0 && picked < n_navs) selected_ = navs[picked].id; // shown from the next frame on
        x0 = area.x1 + m.rule + 62;
        x1 = ui.W() - m.margin - 60;
    }
    ui.BeginGroup("mp.content");
    const float off = ui.BeginScroll("mp.scroll:" + std::string(reg.id) + "/" + now_selected, kit::Rect{x0 - 40, top, x1 + 40, bottom});
    float y = top + 8 - off;
    bool alive = true;
    if (page_built == UI_BUILD_OK) alive = Items(ui, page_pass_, page_serial_, x0, x1, &y, texture);
    if (alive && entry_built == UI_BUILD_OK) alive = Items(ui, entry_pass_, entry_serial_, x0, x1, &y, texture);
    ui.EndScroll(y + off - top + 40);
    ui.EndGroup();

    // the actions of a list item, asked in a modal: the answer is the item's event
    const kit::ModalResult res = ui.PollModal(kActions);
    if (res.state == kit::ModalResult::Choice && action_serial_ && res.index >= 0)
        ui_reg_event(action_serial_, action_item_.c_str(), UI_EV_ACTIVATE, 1 + res.index, 0, nullptr);
    if (res.state != kit::ModalResult::None && res.state != kit::ModalResult::Open) action_serial_ = 0;
    return alive;
}

bool ModPage::Items(kit::Ui &ui, UiPass *pass, uint32_t serial, float x0, float x1, float *py, TextureFn texture) {
    const kit::Palette &p = ui.theme.pal;
    const kit::TypeScale &type = ui.theme.type;
    int n = 0;
    const UiItem *items = ui_pass_items(pass, &n);
    float y = *py;
    for (int i = 0; i < n; ++i) {
        const UiItem &it = items[i];
        const bool enabled = !(it.flags & UI_ITEMF_DISABLED);
        const std::string id = std::string(kStop) + it.id;
        const Held *held = *it.id ? HeldFor(serial, it.id) : nullptr;
        switch (it.kind) {
        case UI_ITEM_SECTION: y += ui.Section(it.label, x0, y, x1) + 8; break;
        case UI_ITEM_TEXT:
            y += 12 + ui.TextWrap(kit::Weight::Regular, type.body, x0 + ui.theme.m.row_pad, y + 12, ToneColour(p, it.style), it.label,
                                  x1 - x0 - 2 * ui.theme.m.row_pad, type.body_line) + 12;
            break;
        case UI_ITEM_BUSY:
            ui.Spinner(x0 + ui.theme.m.row_pad + 22, y + 44);
            ui.TextFit(kit::Weight::Regular, type.body, x0 + ui.theme.m.row_pad + 62, y + 44 - type.body * kit::kLine / 2, p.text_muted, it.label,
                       x1 - x0 - 100);
            y += 88;
            break;
        case UI_ITEM_SPACER: y += std::clamp(it.h, 0.0f, 2000.0f); break;
        case UI_ITEM_IMAGE: {
            const float w = std::clamp(it.w, 0.0f, x1 - x0), h = std::clamp(it.h, 0.0f, 4000.0f);
            const ImTextureID tex = texture ? texture(it.texture) : 0;
            if (tex && w > 0 && h > 0) ui.DrawList()->AddImage(tex, ui.P(x0, y), ui.P(x0 + w, y + h), ImVec2(0, 0), ImVec2(1, 1), ui.C(0xFFFFFFFF));
            y += h;
            break;
        }
        case UI_ITEM_TOGGLE: {
            kit::RowSpec row;
            row.id = id, row.label = it.label, row.enabled = enabled, row.captions = Captions(it.desc);
            bool on = held ? held->num != 0 : it.ivalue != 0;
            const kit::Reply reply = ui.ToggleRow(row, &on, x0, y, x1);
            if (reply.changed && enabled) Send(serial, it, UI_EV_VALUE, on ? 1 : 0, 0, nullptr);
            y += reply.h;
            break;
        }
        case UI_ITEM_CHOICE: {
            kit::RowSpec row;
            row.id = id, row.label = it.label, row.enabled = enabled, row.captions = Captions(it.desc);
            std::vector<std::string> names;
            for (int k = 0; k < it.n_names; ++k) names.push_back(it.names[k]);
            int at = held ? static_cast<int>(held->num) : it.ivalue;
            const kit::Reply reply = enabled ? ui.ChoiceRow(row, names, &at, x0, y, x1) : ui.Row([&] {
                row.kind = kit::RowKind::Value;
                if (at >= 0 && at < it.n_names) row.value = names[static_cast<size_t>(at)];
                return row;
            }(), x0, y, x1);
            if (reply.changed) Send(serial, it, UI_EV_VALUE, at, 0, nullptr);
            y += reply.h;
            break;
        }
        case UI_ITEM_RANGE: {
            kit::RangeSpec range;
            range.id = id, range.label = it.label, range.enabled = enabled, range.captions = Captions(it.desc);
            range.min = static_cast<float>(it.lo), range.max = static_cast<float>(it.hi);
            range.step = static_cast<float>(it.step > 0 ? it.step : 1);
            const double now = held ? held->num : it.num;
            range.value_text = RangeText(it.fmt, now);
            float v = static_cast<float>(now);
            const kit::Reply reply = ui.RangeRow(range, &v, x0, y, x1);
            if (reply.changed) { // back on the mod's own grid: the kit steps in float
                const double step = it.step > 0 ? it.step : 1;
                const double snapped = std::clamp(it.lo + std::round((static_cast<double>(v) - it.lo) / step) * step, std::min(it.lo, it.hi), std::max(it.lo, it.hi));
                Send(serial, it, UI_EV_VALUE, 0, snapped, nullptr);
            }
            y += reply.h;
            break;
        }
        case UI_ITEM_TEXT_FIELD: {
            kit::TextSpec field;
            field.id = id, field.label = it.label, field.placeholder = it.desc, field.enabled = enabled;
            field.max_length = std::clamp(it.ivalue - 1, 1, UI_TEXT_MAX - 1);
            if (it.style & MKW_INPUT_DIGITS) field.charset = kit::Charset::Digits;
            std::string text = held ? held->text : it.value;
            if (!(it.style & MKW_INPUT_PASSWORD)) {
                const kit::Reply reply = ui.TextRow(field, &text, x0, y, x1);
                if (reply.changed) Send(serial, it, UI_EV_VALUE, 0, 0, text.c_str());
                y += reply.h;
                break;
            }
            // a password: dots in the row (the kit's text row would show it), the text itself only in the keyboard
            kit::RowSpec row;
            row.id = id, row.label = it.label, row.enabled = enabled, row.kind = kit::RowKind::Chevron;
            for (size_t k = 0; k < text.size(); ++k)
                if ((static_cast<unsigned char>(text[k]) & 0xC0) != 0x80) row.value += "\xE2\x80\xA2";
            const kit::Reply reply = ui.Row(row, x0, y, x1);
            if (reply.activated && enabled) {
                kit::KeyboardSpec k;
                k.owner = id, k.title = it.label, k.text = text, k.charset = field.charset, k.max_length = field.max_length;
                ui.OpenKeyboard(k);
            }
            const kit::KeyboardResult res = ui.PollKeyboard(id);
            if (res.state == kit::KeyboardResult::Accepted && res.text != text) Send(serial, it, UI_EV_VALUE, 0, 0, res.text.c_str());
            y += reply.h;
            break;
        }
        case UI_ITEM_ACTION: {
            kit::RowSpec row;
            row.id = id, row.label = it.label, row.value = it.value, row.enabled = enabled, row.captions = Captions(it.desc);
            row.kind = kit::RowKind::Chevron;
            const kit::Reply reply = ui.ActionRow(row, x0, y, x1);
            if (reply.activated && enabled) Send(serial, it, UI_EV_ACTIVATE, 0, 0, nullptr);
            y += reply.h;
            break;
        }
        case UI_ITEM_BUTTON: {
            kit::ButtonSpec b;
            b.id = id, b.label = it.label, b.enabled = enabled;
            b.kind = it.style == MKW_UI_BUTTON_PRIMARY ? kit::ButtonKind::Primary : it.style == MKW_UI_BUTTON_DANGER ? kit::ButtonKind::Danger : kit::ButtonKind::Outline;
            const kit::Reply reply = ui.Button(b, x0 + ui.theme.m.row_pad, y + 14);
            if (reply.activated && enabled) Send(serial, it, UI_EV_ACTIVATE, 0, 0, nullptr);
            y += 14 + ui.theme.m.button_height + 14;
            break;
        }
        case UI_ITEM_CARD: {
            // a card: the icon, the title, the text under it, the whole a stop
            const std::string icon = NamedIcon(it.icon_kind, it.icon);
            const float pad = 32, ix = x0 + pad, tx = icon.empty() ? ix : ix + 56 + 24, tw = x1 - pad - tx;
            const auto lines = ui.Lines(kit::Weight::Regular, type.caption, it.value, tw);
            const float text_h = *it.value ? static_cast<float>(lines.size()) * type.caption_line : 0;
            const float h = 26 + type.body_line + text_h + 26, top = y + 10;
            ui.RectFill(x0, top, x1, top + h, p.surface, ui.theme.m.radius_card);
            if (enabled && ui.Focused(id)) ui.FocusRing(x0 - 4, top - 4, x1 + 4, top + h + 4, ui.theme.m.radius_card + 4, p.focus_fill, ui.theme.m.ring);
            const float keep = ui.SetAlpha(ui.Alpha() * (enabled ? 1.0f : 0.45f));
            const uint32_t tone = it.style == MKW_UI_TONE_NORMAL ? p.accent : ToneColour(p, it.style);
            if (!icon.empty()) ui.Icon(icon, ix, top + (h - 56) / 2, 56, tone, 1.8f);
            ui.TextFit(kit::Weight::SemiBold, type.body, tx, top + 26 + (type.body_line - type.body * kit::kLine) / 2, p.text, it.label, tw);
            if (text_h > 0) ui.TextWrap(kit::Weight::Regular, type.caption, tx, top + 26 + type.body_line, p.text_muted, it.value, tw, type.caption_line);
            ui.SetAlpha(keep);
            const kit::Reply reply = ui.Stop(id, kit::Rect{x0, top, x1, top + h}, enabled ? 0u : kit::kStopInert);
            if (reply.activated && enabled) Send(serial, it, UI_EV_ACTIVATE, 0, 0, nullptr);
            y = top + h + 10;
            break;
        }
        case UI_ITEM_LIST_BEGIN:
            if (it.ivalue <= 0 && *it.value) y += 24 + ui.Note(it.value, x0, y + 24, x1) + 24;
            break;
        case UI_ITEM_LIST_ITEM: {
            kit::RowSpec row;
            row.id = id, row.label = it.label, row.enabled = enabled;
            row.icon = NamedIcon(it.icon_kind, it.icon);
            row.value = it.value;
            if (it.ivalue > 0) row.value += (row.value.empty() ? "" : "  \xC2\xB7  ") + std::to_string(it.ivalue);
            row.kind = it.n_names > 0 ? kit::RowKind::Chevron : row.value.empty() ? kit::RowKind::Plain : kit::RowKind::Value;
            row.dot = it.ivalue == MKW_UI_BADGE_DOT;
            const kit::Reply reply = ui.Row(row, x0, y, x1);
            if (reply.activated && enabled) {
                if (it.n_names <= 0) {
                    Send(serial, it, UI_EV_ACTIVATE, 0, 0, nullptr);
                } else { // its actions in a list: one press each with a controller, as a row of buttons is not
                    kit::ModalSpec modal;
                    modal.id = kActions;
                    modal.title = it.label;
                    modal.body = it.value;
                    for (int k = 0; k < it.n_names; ++k) modal.choices.push_back({it.names[k], "", false});
                    modal.bottom = ui.strings.cancel;
                    ui.OpenModal(modal);
                    action_serial_ = serial;
                    action_item_ = it.id;
                }
            }
            y += reply.h;
            break;
        }
        case UI_ITEM_LIST_END: y += 8; break;
        case UI_ITEM_CANVAS:
            if (!Canvas(ui, pass, i, it, x0, x1, &y, texture)) {
                *py = y;
                return false; // its draw faulted: the pass is empty now, `items` with it
            }
            break;
        default: break;
        }
    }
    *py = y;
    return true;
}

// A canvas: the mod's triangles into the page's draw list at the box's place, cut to the box (the registry checked
// every index and command and cut each clip to the box already; here the box is cut to what the scroll viewer shows).
bool ModPage::Canvas(kit::Ui &ui, UiPass *pass, int index, const UiItem &it, float x0, float x1, float *py, TextureFn texture) {
    const float s = ui.Scale();
    const float w = it.w > 0 ? std::min(it.w, x1 - x0) : x1 - x0, h = std::clamp(it.h, 0.0f, 4000.0f);
    const float y = *py;
    *py = y + h;
    if (w <= 0 || h <= 0) return true;
    UiCanvasDraw out;
    const int drawn = ui_reg_canvas(pass, index, w * s, h * s, s, ui.Dt(), &out);
    if (drawn < 0) return false;
    if (drawn == 0 || !out.n_cmd) return true;
    ImDrawList *dl = ui.DrawList();
    const ImVec2 at = ui.P(x0, y);
    const float alpha = ui.Alpha();
    for (uint32_t c = 0; c < out.n_cmd; ++c) {
        const MkwDrawCmd &cmd = out.cmd[c];
        const ImTextureID tex = texture ? texture(cmd.texture) : 0;
        if (!tex || !cmd.idx_count) continue;
        // the vertices this command reaches, to copy only those
        uint32_t lo = UINT32_MAX, hi = 0;
        for (uint32_t k = 0; k < cmd.idx_count; ++k) {
            const uint32_t v = out.idx[cmd.idx_offset + k];
            lo = std::min(lo, v), hi = std::max(hi, v);
        }
        const uint32_t n_vtx = hi - lo + 1;
        if (n_vtx > 65535) continue; // more than one draw list command can index
        dl->PushClipRect(ImVec2(at.x + cmd.clip[0], at.y + cmd.clip[1]), ImVec2(at.x + cmd.clip[2], at.y + cmd.clip[3]), true);
        dl->PushTextureID(tex);
        dl->PrimReserve(static_cast<int>(cmd.idx_count), static_cast<int>(n_vtx));
        const unsigned base = dl->_VtxCurrentIdx;
        for (uint32_t k = 0; k < n_vtx; ++k) {
            const MkwDrawVert &v = out.vtx[cmd.vtx_offset + lo + k];
            ImU32 col = v.col;
            if (alpha < 1) {
                const ImU32 a = static_cast<ImU32>(static_cast<float>(col >> IM_COL32_A_SHIFT) * alpha + 0.5f);
                col = (col & ~IM_COL32_A_MASK) | (a << IM_COL32_A_SHIFT);
            }
            dl->PrimWriteVtx(ImVec2(at.x + v.x, at.y + v.y), ImVec2(v.u, v.v), col);
        }
        for (uint32_t k = 0; k < cmd.idx_count; ++k) dl->PrimWriteIdx(static_cast<ImDrawIdx>(base + (out.idx[cmd.idx_offset + k] - lo)));
        dl->PopTextureID();
        dl->PopClipRect();
    }
    return true;
}

} // namespace shell
