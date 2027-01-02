// The native HDrumble page's drawing (hdrumble_view.h): rows in the left column, vertical rule, and controller status,
// artwork, active row title, description and default value in the right column. Descriptions are shown only in the
// right pane; only row notes appear beneath a row.
#include "hdrumble_view.h"

#include <algorithm>
#include <cstring>
#include <set>

using namespace kit;

namespace pages {

namespace {

const char *const kResetModal = "hdrumble.reset";
const char *const kAdvancedId = "##hdr_advanced";
const char *const kResetId = "##hdr_reset";

std::string FormatDefault(const std::string &fmt, const std::string &value) {
    const size_t pos = fmt.find("%s");
    if (pos == std::string::npos) return fmt;
    return fmt.substr(0, pos) + value + fmt.substr(pos + 2);
}

std::string DefaultValueText(const SetRow &r, const HdRumbleText &text) {
    if (r.kind == MKW_SET_TOGGLE) {
        if (r.def != 0 && r.def != 1) return {};
        return r.def ? text.on : text.off;
    }
    if (r.kind == MKW_SET_CHOICE) {
        if (r.def < 0 || static_cast<size_t>(r.def) >= r.names.size()) return {};
        return r.names[static_cast<size_t>(r.def)];
    }
    if (r.kind == MKW_SET_SLIDER) {
        if (r.def < 0) return {};
        return SetNumber(r.def, r.step) + " %";
    }
    return {};
}

// Only notes belong under rows on this page; descriptions live in the right column.
std::vector<Caption> RowCaptions(Ui &ui, HdRumbleSource &src, const HdRumbleText &text, const SetRow &r) {
    const Palette &p = ui.theme.pal;
    std::vector<Caption> out;
    if (!r.note.empty()) out.push_back({r.note, r.Has(MKW_SETF_WARNING) || r.Off() ? p.warn : p.accent});
    else if (r.Has(MKW_SETF_RESTART) && src.InGame() && !r.Off() && !text.after_restart.empty())
        out.push_back({text.after_restart, 0});
    return out;
}

float DrawRow(Ui &ui, const ShellCtx &ctx, HdRumbleSource &src, const HdRumbleText &text,
              const SetRow &r, const std::string &sid, float x0, float y, float x1) {
    const bool off = r.Off();
    switch (r.kind) {
    case MKW_SET_TOGGLE: {
        RowSpec spec;
        spec.id = sid;
        spec.label = r.label;
        spec.kind = RowKind::Toggle;
        spec.on = r.value == "1";
        spec.enabled = !off;
        spec.dot = SetRowChanged(r);
        spec.captions = RowCaptions(ui, src, text, r);
        const Reply reply = ui.Row(spec, x0, y, x1);
        if (reply.activated && !off) src.Set(r.id, ToggleFlip(r));
        return reply.h;
    }
    case MKW_SET_SLIDER: {
        // Ranges far past the default (e.g. gain up to 1000%) stop the drawn bar at 2x default while arrows still
        // step to the real maximum.
        const double visual_hi = (r.def > 0 && r.hi > r.def * 2) ? static_cast<double>(r.def * 2) : r.hi;
        RangeSpec spec;
        spec.id = sid;
        spec.label = r.label;
        spec.min = static_cast<float>(r.lo);
        spec.max = static_cast<float>(visual_hi);
        spec.step = static_cast<float>(r.step);
        spec.value_text = r.value_text.empty() ? SetNumber(r.num, r.step) : r.value_text;
        spec.enabled = !off;
        spec.dot = SetRowChanged(r);
        spec.captions = RowCaptions(ui, src, text, r);
        float v = static_cast<float>(std::min(r.num, visual_hi));
        const Reply reply = ui.RangeRow(spec, &v, x0, y, x1);
        if (!off) {
            std::string out;
            if (reply.step ? SliderStep(r, reply.step, reply.held, out)
                           : (reply.tapped && reply.changed && SliderAt(r, v, out))) {
                src.Set(r.id, out);
            }
        }
        return reply.h;
    }
    case MKW_SET_CHOICE: {
        RowSpec spec;
        spec.id = sid;
        spec.label = r.label;
        spec.value = !r.value_text.empty() ? r.value_text : r.value;
        spec.enabled = !off;
        spec.dot = SetRowChanged(r);
        spec.captions = RowCaptions(ui, src, text, r);
        int index = r.current;
        const Reply reply = ui.ChoiceRow(spec, r.names, &index, x0, y, x1);
        if (reply.changed && !off && index >= 0 && static_cast<size_t>(index) < r.values.size())
            src.Set(r.id, r.values[static_cast<size_t>(index)]);
        return reply.h;
    }
    case MKW_SET_BUTTON: {
        RowSpec spec;
        spec.id = sid;
        spec.label = r.label;
        spec.enabled = !off;
        spec.captions = RowCaptions(ui, src, text, r);
        if (r.id == kAdvancedId) {
            spec.kind = RowKind::Chevron;
            const Reply reply = ui.ActionRow(spec, x0, y, x1);
            if (reply.activated && !off && ctx.open) ctx.open(ctx.self, "hdrumble/advanced");
            return reply.h;
        }
        spec.kind = r.value_text.empty() ? RowKind::Plain : RowKind::Value;
        spec.value = r.value_text;
        const Reply reply = ui.ActionRow(spec, x0, y, x1);
        if (!reply.activated || off) return reply.h;
        if (r.id == kResetId) {
            ModalSpec m;
            m.id = kResetModal;
            m.title = r.label;
            m.body = text.reset_confirm.empty() ? r.desc : text.reset_confirm;
            m.actions.push_back({text.reset_yes, ButtonKind::Danger, true, ""});
            m.bottom = text.reset_no;
            ui.OpenModal(m);
        } else {
            src.Set(r.id, "press");
        }
        return reply.h;
    }
    default:
        return 0;
    }
}

} // namespace

void hdrumble_view(Ui &ui, const ShellCtx &ctx, PageRect r, HdRumbleSource &src, const HdRumbleText &text) {
    const Palette &p = ui.theme.pal;
    const Metrics &m = ui.theme.m;
    const bool advanced = ctx.arg && strcmp(ctx.arg, "advanced") == 0;
    const std::string view_key = advanced ? "advanced" : "main";

    const ModalResult asked = ui.PollModal(kResetModal);
    if (asked.state == ModalResult::Action && asked.index == 0) src.ResetAll();

    const std::vector<SetRow> rows = src.Rows(advanced);
    std::vector<std::string> sids;
    sids.reserve(rows.size());
    std::set<std::string> seen;
    std::string init_sid;
    const std::string init_focus = ctx.entered ? src.InitialFocus() : std::string();
    for (const SetRow &row : rows) {
        std::string sid = "hdr:" + view_key + ":" + row.id;
        for (int k = 2; !row.id.empty() && seen.count(sid); ++k)
            sid = "hdr:" + view_key + ":" + row.id + "~" + std::to_string(k);
        seen.insert(sid);
        if (!init_focus.empty() && init_sid.empty() && row.id == init_focus) init_sid = sid;
        sids.push_back(std::move(sid));
    }
    if (!init_sid.empty()) ui.SetFocus(init_sid);

    const float x0 = r.x + m.margin + 48.0f;
    const float x1 = std::min(r.x + r.w - m.margin - 20.0f, r.x + 1210.0f);
    // Keep the scroll bar between the focus ring (x1 + 10) and the divider at 1249.
    const float off = ui.BeginScroll("hdr.pane:" + view_key, Rect{x0 - 40.0f, r.y, x1 + 20.0f, r.y + r.h});
    float y = r.y + 6.0f - off;
    for (size_t i = 0; i < rows.size(); ++i)
        y += DrawRow(ui, ctx, src, text, rows[i], sids[i], x0, y, x1);
    ui.EndScroll(y + off - r.y);

    const float div_x = r.x + 1249.0f;
    ui.RectFill(div_x, r.y + 24.0f, div_x + m.rule, r.y + r.h - 24.0f, p.rule);

    const float px0 = r.x + 1290.0f;
    const float px1 = r.x + r.w - m.margin - 20.0f;
    const float pw = std::max(100.0f, px1 - px0);
    float yy = r.y + 34.0f;
    if (src.InGame()) {
        const std::string &heading = advanced ? text.advanced_title : text.title;
        if (!heading.empty()) {
            ui.TextFit(Weight::SemiBold, 34.0f, px0, yy, p.text, heading, pw);
            yy += 54.0f;
        }
    }

    if (!src.Connected()) {
        ui.TextWrap(Weight::SemiBold, 27.0f, px0, yy, p.text_muted, src.Status(), pw, 39.0f);
        return;
    }

    const SetRow *cur = nullptr;
    const std::string focus = ui.Focus();
    for (size_t i = 0; i < rows.size(); ++i) {
        if (sids[i] == focus) {
            cur = &rows[i];
            break;
        }
    }
    if (!cur && !rows.empty()) cur = &rows[0];

    ui.Disc(px0 + 8.0f, yy + 17.0f, 8.0f, p.good);
    ui.TextFit(Weight::SemiBold, 25.0f, px0 + 28.0f, yy, p.text_muted, src.Status(), std::max(10.0f, pw - 28.0f));
    yy += 58.0f;

    const float aw = std::min(480.0f, pw);
    const float ah = aw * (480.0f / 690.0f);
    const std::string part = cur ? src.PartOf(cur->id) : std::string();
    src.DrawArt(ui, src.PadFamilyKey(), part, px0 + (pw - aw) * 0.5f, yy, aw, ah);
    yy += ah + 30.0f;

    if (!cur) return;
    ui.TextFit(Weight::SemiBold, 34.0f, px0, yy, p.text, cur->label, pw);
    yy += 58.0f;
    if (!cur->desc.empty())
        yy += ui.TextWrap(Weight::Regular, 27.0f, px0, yy, p.text_muted, cur->desc, pw, 39.0f) + 14.0f;

    const std::string def_val = DefaultValueText(*cur, text);
    if (!def_val.empty())
        ui.TextFit(Weight::SemiBold, 25.0f, px0, yy, p.accent, FormatDefault(text.default_fmt, def_val), pw);
}

} // namespace pages
