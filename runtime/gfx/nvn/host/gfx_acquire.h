// How long a present may wait for a swapchain image (gfx_acquire.c). The present thread's only.
#pragma once
#include <stdint.h>

// The timeout of the next vkAcquireNextImageKHR, at time now. every: each picture is wanted (a capture), so it waits.
uint64_t gfx_acquire_wait(int every);
// Its result (a VkResult), begun at t0 and ended at t1. 1: the swapchain has to be made again.
int gfx_acquire_done(int r, uint64_t t0, uint64_t t1);
