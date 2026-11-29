// The registry's toasts and fault notices as the kit's toasts (shell_feed.h).
#include "shell_feed.h"

#include <algorithm>
#include <string>

#include "registry.h"
#include "shell_modpage.h"

extern "C" {
#include "ui_text.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

namespace shell {

namespace {

kit::ToastKind ToastKindOf(uint32_t tone) {
    switch (tone) {
    case MKW_UI_TONE_OK: return kit::ToastKind::Success;
    case MKW_UI_TONE_WARN: return kit::ToastKind::Warning;
    case MKW_UI_TONE_ERROR: return kit::ToastKind::Error;
    default: return kit::ToastKind::Info;
    }
}

} // namespace

void FeedToasts(kit::Ui &ui, uint32_t *seen, const char *tag) {
    UiNotice notice;
    while (ui_reg_notice_take(&notice)) {
        rt_log("%s: mod %s: %s", tag, notice.mod, notice.detail);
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
    if (version == *seen) return;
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
    *seen = ui_reg_version();
}

} // namespace shell
