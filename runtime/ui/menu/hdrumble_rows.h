/* Pure C11 row table for the HDrumble settings page (no ImGui dependency). */
#pragma once

#ifdef __cplusplus
extern "C" {
#endif

#include "ui_text.h"

enum {
    HDR_PAD_DUALSENSE,
    HDR_PAD_XBOX,
    HDR_PAD_FLYDIGI,
    HDR_PAD_SWITCH,
    HDR_PAD_DS4,
    HDR_PAD_XBOX360,
    HDR_PAD_STEAM,
};

typedef struct {
    int pad;
    int vibration;
    int hd_plus;
    int trigger_strength;
    int speaker;
    int bluetooth;
} HdrState;

typedef struct {
    const char *code;
    UiTextId label;
    UiTextId help;
    int def;
    int min;
    int max;
    int step;
} HdrRow;

int hdrumble_rows(const HdrState *s, int advanced, const HdrRow **out, int cap);
const HdrRow *hdrumble_row(const char *code);
const char *hdrumble_strength_key(int pad);   // the RenHDrum option its bridge scales that controller's rumble by

#ifdef __cplusplus
}
#endif
