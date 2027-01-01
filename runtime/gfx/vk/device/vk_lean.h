// MKW_BARRIER_LEAN (default 1; 0: every one empties it; "ab": in the B blocks): the replay's full barriers leave the
// GPU's L2 cache alone where nothing needs it emptied. RADV only, off with any other driver. This header holds the rules,
// no Vulkan calls. From Pit Stop, the PS5 port of this repository (https://github.com/exploitizm/mkw-pit-stop 759f379d,
// MIT).
//
// Why: RADV turns a memory barrier that names no image and has any write in its source access into INV_L2: the whole L2
// (4 MiB on the PS5) written back and dropped (radv_src_access_flush, image NULL). The replay records one before every
// pass and dispatch (~137 passes a race frame with one player, 715 with four), so what follows reads everything from
// memory again. Shaders, colour, depth and the command processor's copies all work through L2 there, so it already holds
// what was written. With no source access the driver keeps the barrier's waits, and the destination's MEMORY_READ still
// flushes the colour and depth caches and drops the shaders' own (radv_dst_access_flush, image NULL); that side adds
// INV_L2 itself on a GPU whose render backends are not coherent with L2.
//
// Measured on a PS5 (29/12/2026, 1.9.0, four players, four 120 s races switching every 10 s, plain and inverted): GPU
// 21.3 -> 17.3 ms and the frame 2.45 ms shorter in the mean (1.88 in the median), 88-90 % of the barriers kept L2. On a
// Radeon 660M (RADV, captures, 6 pairs each, 01/01/2027): GPU 26.49 -> 25.30 ms a frame with two players and 36.99 ->
// 35.57 with four (+-1.02 both), the pictures the same.
//
// By the specification such a barrier orders without making writes available, so it is for this driver alone.
//
// The barrier stays whole (as without the switch):
//  - for the first one in a command buffer, and the last (later submissions and the CPU see the writes),
//  - after a copy, a blit, a resolve, a fill, an image clear or an image's change of layout (the driver may do those with
//    writes of its own), and after commands another library recorded,
//  - with a layout change of its own.
// Read in PS5_Mesa's source: each submission also starts by dropping L2 (radv_queue.c's preambles) and ends by writing
// it back (radv_ps5_completion_words).
//
// The idea is Longshot Oberon's RX_VK_BARRIER_LEAN (GPL-3.0: the idea only, this code is ours).
#pragma once

#include <stdint.h>

#include <vulkan/vulkan.h>

typedef struct {
    VkCommandBuffer cb;   // the one the replay records on this thread, once it has a barrier; NULL before
    uint8_t mem;          // something other than draws and dispatches wrote since the last barrier
    uint8_t was_lean;     // the last barrier kept L2
} VkLean;

// A command buffer begins (handles are recycled: the last one's state must not pass for this one's).
static inline void vk_lean_reset(VkLean *l) { *l = (VkLean){VK_NULL_HANDLE, 0, 0}; }

// A command outside the shaders and the render backends wrote memory in cb.
static inline void vk_lean_mark(VkLean *l, VkCommandBuffer cb) {
    if (l->cb == cb) l->mem = 1;   // another one (an upload batch): the replay's own is not touched
}

// Whether a full barrier about to be recorded may keep L2. whole: it may not (the last one, or it changes a layout).
static inline int vk_lean_may(const VkLean *l, VkCommandBuffer cb, int whole) {
    return !whole && cb && l->cb == cb && !l->mem;
}

// That barrier is recorded.
static inline void vk_lean_done(VkLean *l, VkCommandBuffer cb, int lean) { *l = (VkLean){cb, 0, (uint8_t)(lean != 0)}; }

// Right after a barrier the replay leaves the next one out, but a whole one still has to follow a lean one.
static inline int vk_lean_owes(const VkLean *l, VkCommandBuffer cb) { return l->cb == cb && l->was_lean; }

// The source access of a full barrier.
static inline VkAccessFlags2 vk_lean_src(int lean) { return lean ? VK_ACCESS_2_NONE : VK_ACCESS_2_MEMORY_WRITE_BIT; }

extern _Thread_local VkLean vk_lean;   // vk_rec.c: each recording thread's; its wrappers mark every copy and clear
