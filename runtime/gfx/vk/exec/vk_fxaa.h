// MKW_FXAA=off|on (live, vk_fxaa.c): an FXAA pass over the tonemapped race before the game's SMAA blend reads it.
#pragma once
#include "vk.h"
#include "vk_exec.h"

int vk_fxaa_on(void);
// Smooths the w x h picture of img in place; view samples it. The open pass is ended and begun again, and ex->dirty says to bind again.
// 0 when the pass could not run (logged once): the picture is as it was.
int vk_fxaa_apply(VkExec *ex, VkImage img, VkImageView view, VkFormat fmt, VkImageUsageFlags usage, uint32_t w,
                  uint32_t h);
