/* Pure C11 row table for the HDrumble settings page (hdrumble_page.cpp draws them): which rows a controller gets, in order. */
#include "hdrumble_rows.h"

#include <stddef.h>
#include <string.h>

static const HdrRow kRows[] = {
    /* Main page */
    {"vibration", UI_MENU_HD_VIBRATION, UI_MENU_HD_VIBRATION_DESC, 0, 0, 1, 1},
    {"strength", UI_MENU_HD_STRENGTH, UI_MENU_HD_STRENGTH_DESC, 100, 10, 100, 5},
    {"hd", UI_MENU_HD_HAPTICS, UI_MENU_HD_HAPTICS_DESC, 1, 0, 1, 1},
    {"trigger", UI_MENU_HD_TRIGGER, UI_MENU_HD_TRIGGER_DESC, 100, 0, 125, 25},
    {"speaker", UI_MENU_HD_SPEAKER, UI_MENU_HD_SPEAKER_DESC, 1, 0, 1, 1},
    {"volume", UI_MENU_HD_VOLUME, UI_MENU_HD_VOLUME_DESC, 60, 0, 100, 5},
    {"test", UI_MENU_HD_TEST, UI_MENU_HD_TEST_DESC, 0, 0, 0, 0},
    {"advanced", UI_MENU_HD_ADVANCED, UI_MENU_HD_ADVANCED_DESC, 0, 0, 0, 0},
    /* Advanced page */
    {"sensitivity", UI_MENU_HD_SENSITIVITY, UI_MENU_HD_SENSITIVITY_DESC, 1, 0, 2, 1},
    {"low_boost", UI_MENU_HD_LOW_BOOST, UI_MENU_HD_LOW_BOOST_DESC, 0, 0, 100, 5},
    {"reset", UI_MENU_HD_RESET, UI_MENU_HD_RESET_DESC, 0, 0, 0, 0},
};

static int has_hd(int pad) {
    return pad == HDR_PAD_DUALSENSE;
}

static int has_trigger(int pad) {
    return pad == HDR_PAD_DUALSENSE || pad == HDR_PAD_XBOX || pad == HDR_PAD_FLYDIGI;
}

static int has_speaker(int pad) {
    return pad == HDR_PAD_DUALSENSE;
}

const HdrRow *hdrumble_row(const char *code) {
    if (!code) return NULL;
    for (size_t i = 0; i < sizeof(kRows) / sizeof(kRows[0]); i++) {
        if (strcmp(kRows[i].code, code) == 0) return &kRows[i];
    }
    return NULL;
}

const char *hdrumble_strength_key(int pad) {
    switch (pad) {
    case HDR_PAD_DUALSENSE: return "dualsense_volume";
    case HDR_PAD_XBOX:
    case HDR_PAD_XBOX360: return "xbox_strength";
    case HDR_PAD_DS4: return "ds4_strength";
    default: return "gain";
    }
}

static int push_row(const HdrRow **out, int cap, int n, const char *code) {
    if (!out || n >= cap) return n;
    const HdrRow *r = hdrumble_row(code);
    if (r) out[n++] = r;
    return n;
}

int hdrumble_rows(const HdrState *s, int advanced, const HdrRow **out, int cap) {
    if (!s || !out || cap <= 0) return 0;
    int n = 0;
    const int pad = s->pad;
    const int vib = s->vibration != 0;
    const int hd_on = !has_hd(pad) || (s->hd_plus != 0);
    const int trig_on = has_trigger(pad) && hd_on && (s->trigger_strength > 0);
    const int spk_on = has_speaker(pad) && hd_on && (s->speaker != 0);

    if (!advanced) {
        n = push_row(out, cap, n, "vibration");
        if (!vib) return n;
        n = push_row(out, cap, n, "strength");
        if (has_hd(pad)) n = push_row(out, cap, n, "hd");
        if (has_trigger(pad) && hd_on) n = push_row(out, cap, n, "trigger");
        if (has_speaker(pad) && hd_on) n = push_row(out, cap, n, "speaker");
        if (spk_on) n = push_row(out, cap, n, "volume");
        n = push_row(out, cap, n, "test");
        n = push_row(out, cap, n, "advanced");
        return n;
    }

    if (!vib) return 0;
    if (has_trigger(pad) && trig_on) n = push_row(out, cap, n, "sensitivity");
    n = push_row(out, cap, n, "low_boost");
    n = push_row(out, cap, n, "reset");
    return n;
}
