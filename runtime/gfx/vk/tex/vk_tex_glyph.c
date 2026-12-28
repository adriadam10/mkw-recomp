// Each player's own button icons in split screen (#1400).
//
// The game has one sheet of button icons (ui/glyphs/glyphs.c), redrawn for player 1's device: with a PlayStation
// controller for player 1 and an Xbox one for player 2, both saw PlayStation buttons. Its layouts name the same
// characters of the same font for everybody, so the sheet has to differ by who looks at it. Each player's menus and HUD
// are drawn with a viewport on their part of the picture: the left or right half with 2 players, a quarter with 3 or 4
// (1.8.0, character select at 720 lines: 0,0 640x720 and 640,0 640x720; 0,0, 640,0, 0,360 and 640,360 640x360), and what
// they share covers the whole target. A draw that samples the sheet in such a part gets that player's
// (exec/vk_exec_bind.c glyph_seat); the shared screens keep player 1's.
//
// A player only gets a sheet when their icons differ from player 1's, so one player, or controllers of one kind, cost a
// comparison ten times a second and no memory. It takes ~50 ms to draw, on a thread of its own; until it is up they see
// player 1's, as before.
//
// MKW_PLAYER_ICONS=0: every player sees player 1's; =ab: their own in the B blocks (MKW_AB).
#include <stdlib.h>
#include <string.h>

#include "vk_tex_internal.h"
#include "ui/glyphs/glyphs.h"
#include "input.h"

#define SEATS 4   // players in split screen; seat 0 is player 1's, the game's own texture

volatile uint32_t vk_glyph_seats, vk_glyph_gen = 1;

static struct { VkImage image; VmaAllocation alloc; uint32_t gen; uint64_t retry_ns; } own[SEATS];   // retry_ns: not before
static VkImage volatile sheets[4];   // the images of the game's sheet: it may sample it through more than one
static VkTexImage shape;             // one of them, for the size and format of ours

// One sheet at a time: drawn by draw_main, then uploaded by the presenting thread
enum { IDLE, DRAWING, DRAWN };
static struct { volatile int32_t state; int seat; uint32_t gen; uint8_t *px; } job;

// ---- which draws
// The seat of a viewport on a w x h target: exactly a half or a quarter of it, to 2 texels (an odd size, a widened
// picture). NVN's y runs down here (its first row is the top).
int vk_glyph_seat(const float vp[4], uint32_t w, uint32_t h, uint32_t seats) {
#define NEAR(a, b) ((a) - (b) < 2 && (b) - (a) < 2)
    float hw = (float)w / 2, hh = (float)h / 2;
    if (!w || !h || !NEAR(vp[2], hw)) return 0;
    int right = NEAR(vp[0], hw), low = 0;
    if (!right && !NEAR(vp[0], 0)) return 0;
    if (NEAR(vp[3], hh)) {
        low = NEAR(vp[1], hh);
        if (!low && !NEAR(vp[1], 0)) return 0;
    } else if (!NEAR(vp[3], (float)h) || !NEAR(vp[1], 0)) {
        return 0;
    }
    int seat = low * 2 + right;
    return seats >> seat & 1 ? seat : 0;
#undef NEAR
}

int vk_glyph_is_sheet(VkImage image) {
    for (int i = 0; i < 4; i++)
        if (__atomic_load_n(&sheets[i], __ATOMIC_RELAXED) == image) return 1;
    return 0;
}

VkImage vk_glyph_image(VkImage sheet, int seat) {
    return seat > 0 && seat < SEATS && vk_glyph_is_sheet(sheet) ? own[seat].image : VK_NULL_HANDLE;
}

void vk_glyph_sheet(const VkTexImage *img) {
    if (vk_glyph_is_sheet(img->image)) return;
    for (int i = 0; i < 4; i++)
        if (!sheets[i]) {
            shape = *img;
            __atomic_store_n(&sheets[i], img->image, __ATOMIC_RELEASE);
            __atomic_add_fetch(&vk_glyph_gen, 1, __ATOMIC_RELEASE);
            return;
        }
}

void vk_glyph_gone(VkImage image) {
    for (int i = 0; i < 4; i++)
        if (sheets[i] == image) {
            __atomic_store_n(&sheets[i], VK_NULL_HANDLE, __ATOMIC_RELEASE);
            __atomic_add_fetch(&vk_glyph_gen, 1, __ATOMIC_RELEASE);
        }
}

// ---- drawing them
// A sheet that failed waits this long: another try draws it again and drains the replays, for memory still likely full.
#define RETRY_NS 5000000000ull

static void draw_main(void *arg) {
    (void)arg;
    job.gen = glyphs_player_draw(job.seat, job.px);
    __atomic_store_n(&job.state, job.gen ? DRAWN : IDLE, __ATOMIC_RELEASE);
}

// Ten times a second (vk_glyphs_due): who needs icons of their own, and a missing sheet sent to be drawn. The
// players take turns, so one whose sheet keeps failing does not keep the others from theirs.
int vk_glyph_poll(void) {
    static int last;   // the seat sent last
    static int mode = -1;
    if (mode < 0) mode = rt_knob("PLAYER_ICONS", "1");
    uint64_t now = plat_now_ns();
    uint32_t players = RT_KNOB_ON(mode) ? input_player_mask() : 1, first = glyphs_generation(), was = vk_glyph_seats, on = 0;
    int want = 0;
    for (int i = 0; i < SEATS - 1; i++) {
        int p = (last + i) % (SEATS - 1) + 1;   // from the seat after last
        uint32_t gen = players >> p & 1 ? glyphs_player_generation(p) : first;
        if (gen == first) continue;   // player 1's icons are theirs too
        if (own[p].image && own[p].gen == gen) {
            on |= 1u << p;
        } else {
            on |= was & 1u << p;   // their last ones until the new are drawn
            if (!want && now >= own[p].retry_ns) want = p;
        }
    }
    if (on != was) __atomic_store_n(&vk_glyph_seats, on, __ATOMIC_RELEASE);
    int state = __atomic_load_n(&job.state, __ATOMIC_ACQUIRE);
    if (state == DRAWN) return 1;
    if (state == IDLE && want) {
        if (!job.px) job.px = malloc(GLYPHS_SHEET_BYTES);
        if (!job.px) return 0;
        last = job.seat = want, job.state = DRAWING;
        if (!plat_thread_spawn(draw_main, NULL, "glyph sheet", 0)) job.state = IDLE, own[want].retry_ns = now + RETRY_NS;
    }
    return 0;
}

static int make_image(int p) {
    VkImageCreateInfo ci = {.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO, .flags = VK_IMAGE_CREATE_MUTABLE_FORMAT_BIT,
                            .imageType = VK_IMAGE_TYPE_2D, .format = shape.format,
                            .extent = {GLYPHS_SHEET, GLYPHS_SHEET, 1}, .mipLevels = 1, .arrayLayers = 1,
                            .samples = VK_SAMPLE_COUNT_1_BIT, .tiling = VK_IMAGE_TILING_OPTIMAL,
                            .usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                            .initialLayout = VK_IMAGE_LAYOUT_UNDEFINED};
    VmaAllocationCreateInfo ai = {.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE};
    return vmaCreateImage(vk_ctx()->vma, &ci, &ai, &own[p].image, &own[p].alloc, NULL) == VK_SUCCESS;
}

static void to_layout(VkCommandBuffer cb, VkImage im, VkImageLayout from, int before) {
    VkPipelineStageFlags2 all = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT, copy = VK_PIPELINE_STAGE_2_COPY_BIT;
    VkImageMemoryBarrier2 b = {.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
                               .srcStageMask = before ? all : copy,
                               .srcAccessMask = before ? 0 : VK_ACCESS_2_TRANSFER_WRITE_BIT,
                               .dstStageMask = before ? copy : all,
                               .dstAccessMask = before ? VK_ACCESS_2_TRANSFER_WRITE_BIT : VK_ACCESS_2_SHADER_SAMPLED_READ_BIT,
                               .oldLayout = from, .newLayout = VK_IMAGE_LAYOUT_GENERAL,
                               .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
                               .image = im, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo di = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 1, .pImageMemoryBarriers = &b};
    vkCmdPipelineBarrier2(cb, &di);
}

// With the replays drained: no draw is being recorded, and the ones sent end before the copy.
void vk_glyph_upload(void) {
    static int failed;
    if (__atomic_load_n(&job.state, __ATOMIC_ACQUIRE) != DRAWN) return;
    int p = job.seat, fresh = !own[p].image;
    if (!shape.image || shape.levels != 1 || shape.layers != 1 || (fresh && !make_image(p))) {
        if (!failed++) rt_log("glyphs: no image for player %d's button sheet: they see player 1's icons", p + 1);
        if (fresh) own[p].image = VK_NULL_HANDLE;
        own[p].retry_ns = plat_now_ns() + RETRY_NS;
        job.state = IDLE;
        return;
    }
    VkBuffer sb;
    void *map;
    VkCommandBuffer cb = vk_upload_begin_staging(GLYPHS_SHEET_BYTES, &sb, &map);
    memcpy(map, job.px, GLYPHS_SHEET_BYTES);
    to_layout(cb, own[p].image, VK_IMAGE_LAYOUT_UNDEFINED, 1);   // the whole image is written: what it held can go
    VkBufferImageCopy rg = {.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1},
                            .imageExtent = {GLYPHS_SHEET, GLYPHS_SHEET, 1}};
    vkCmdCopyBufferToImage(cb, sb, own[p].image, VK_IMAGE_LAYOUT_GENERAL, 1, &rg);
    to_layout(cb, own[p].image, VK_IMAGE_LAYOUT_GENERAL, 0);
    vk_upload_end();
    own[p].gen = job.gen;
    if (fresh) __atomic_add_fetch(&vk_glyph_gen, 1, __ATOMIC_RELEASE);
    job.state = IDLE;
}

// The device is idle. The drawing thread may still be at it: it only touches job, which stays.
void vk_glyph_shutdown(void) {
    __atomic_store_n(&vk_glyph_seats, 0, __ATOMIC_RELEASE);
    for (int p = 1; p < SEATS; p++) {
        if (!own[p].image) continue;
        vk_exec_image_gone(own[p].image);
        vk_defer_image(own[p].image, own[p].alloc);
        __atomic_add_fetch(&vk_glyph_gen, 1, __ATOMIC_RELEASE);
        own[p].image = VK_NULL_HANDLE, own[p].alloc = NULL, own[p].gen = 0;
    }
}
