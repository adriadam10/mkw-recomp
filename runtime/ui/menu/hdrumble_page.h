// HDrumble subpage opened from the Controls tab (ui/menu/hdrumble_page.cpp). Present path only (ImGui).
#pragma once
#include <stddef.h>
#include <stdint.h>
#include "imgui.h"

struct OptSink;

bool hdrumble_subpage_open(void);
bool hdrumble_subpage_back(void);
void hdrumble_subpage_close(void);
void hdrumble_subpage_show(int view);   // 0 closed, 1 main, 2 Advanced (MKW_MENU_TEST)
void hdrumble_test_apply(char page, int pad, const char *code);   // MKW_MENU_TEST_HD
void hdrumble_test_clear(void);
void hdrumble_tex_reset(void);          // before the Vulkan device goes away (menu_vk_release)
ImTextureID hd_pad_tex(const char *name);
uint8_t *hd_pad_art_decode(const char *name, int *w_out, int *h_out);  // RGBA8 pixels; free()
bool hdrumble_modal(void);
void hdrumble_subpage(float scale);
void hdrumble_entry_row(void);
int hdrumble_record(int view, OptSink *sink);   // view 1 main, 2 Advanced; 0 done, -1 busy or bad view
void hdrumble_reset_all(void);
void hdrumble_save(void);               // a slider's waiting value to RenHDrum and its renhdrum.ini (opt_save_tick)
const char *hdrumble_row_part(const char *id);  // "grips", "triggers", "speaker", "all", or ""
const char *hdrumble_code_row_id(int pad, const char *code);  // "##hdr_*" id for a hdrumble_rows code
const char *hdrumble_test_row_id(void);         // row id from the last hdrumble_test_apply, or ""
void hdrumble_status_info(int *pad_kind, const char **art_family, char *status_out, size_t status_cap,
                          bool *connected);
