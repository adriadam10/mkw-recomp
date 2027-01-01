"""Texture copies made ahead of the replay (runtime/gfx/vk/tex/vk_tex_copyahead.c), the whole file over a recorded
Vulkan and a scripted clock. What the player sees must not depend on who made the blocks, so:

- a copy made ahead is used by the replay's copy of the same box and only by that one, the oldest first when the game
  records the same copy twice.
- a copy the replay reaches before the thread is the replay's, and the thread then leaves it.
- blocks whose source was written after they were read are thrown away: the replay reads the source again.
- blocks no one comes for go after 3 s, and at most 256 MiB wait.
- with 4096 copies recorded and none made, the oldest ones are the replay's.
- a source copied from its image is asked once for the copies of its levels.

Usage: uv run pytest tests/runtime/gfx/vk/tex/test_vk_tex_copyahead.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/tex/vk_tex_copyahead.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uintptr_t VkBuffer, VkImage, VkCommandBuffer;
typedef void *VmaAllocation, *VmaAllocator;
typedef uint64_t VkDeviceSize;
typedef uint32_t VkImageAspectFlags;
typedef int VkResult;
#define VK_NULL_HANDLE 0
enum { VK_SUCCESS, VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
       VK_SHARING_MODE_CONCURRENT, VMA_MEMORY_USAGE_AUTO_PREFER_HOST, VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE,
       VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL, VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT };
#define VK_WHOLE_SIZE (~0ull)
#define ALL_RW 0, 0
typedef struct { int sType; VkDeviceSize size; int usage, sharingMode; uint32_t queueFamilyIndexCount; const uint32_t *pQueueFamilyIndices; } VkBufferCreateInfo;
typedef struct { int usage; } VmaAllocationCreateInfo;
typedef struct { uint32_t aspectMask, mipLevel, baseArrayLayer, layerCount; } VkImageSubresourceLayers;
typedef struct { int32_t x, y, z; } VkOffset3D;
typedef struct { uint32_t width, height, depth; } VkExtent3D;
typedef struct { VkDeviceSize bufferOffset; uint32_t bufferRowLength, bufferImageHeight; VkImageSubresourceLayers imageSubresource; VkOffset3D imageOffset; VkExtent3D imageExtent; } VkBufferImageCopy;
typedef struct { VkDeviceSize src; uint32_t w, h, slices, level, layer; } VkAstcRegion;
typedef struct { VkImage image; uint32_t width, height; } VkTexImage;
typedef struct { uint32_t gfx_family, texq_family; VmaAllocator vma; } VkCtx;
typedef struct { struct { int format; uint32_t width, height; } d; void *mem; struct { uint64_t size; } L; } tex_t;
typedef struct { uint8_t astc_bw, astc_bh, astc_srgb; } TexVkFormat;
typedef struct { tex_t src; uint32_t level, layer, n, x, y, w, h; } TexCopyAsk;
typedef int PlatMutex, PlatCond;
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0

static VkCtx ctx;
static uint64_t now_ns = 10000000000ull;
static uint32_t written = 1, tight;   // the write watch's generation; VRAM nearly full
static int buffers, unreadable;
static VkBuffer want_bc;
static int on_q;
static VkCtx *vk_ctx(void) { return &ctx; }
static uint64_t plat_now_ns(void) { return now_ns; }
static void plat_mutex_lock(PlatMutex *m) { if ((*m)++) printf("locked twice "); }
static void plat_mutex_unlock(PlatMutex *m) { --*m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m);
static void rt_log(const char *f, ...) { (void)f; }
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
static uint32_t mip(uint32_t v, unsigned l) { return v >> l ? v >> l : 1; }
static int tex_vk_format(int f, TexVkFormat *o) { *o = (TexVkFormat){0}; if (f == 1) o->astc_bw = o->astc_bh = 8; return 1; }
static int vk_mem_changed(uint64_t a, uint64_t n, uint32_t since, uint32_t *now) { (void)a, (void)n; *now = written; return since && written > since; }
static uint8_t *vk_staging_try(VkDeviceSize n, VkBuffer *b, VmaAllocation *a) { *b = 1000, *a = &ctx; buffers++; return calloc(1, n); }
static VkResult vmaCreateBuffer(VmaAllocator v, const VkBufferCreateInfo *b, const VmaAllocationCreateInfo *a, VkBuffer *o, VmaAllocation *al, void *i) {
    static int n = 1;
    (void)v, (void)i;
    *o = (VkBuffer)n++, *al = &ctx, buffers++;
    if (a->usage == VMA_MEMORY_USAGE_AUTO_PREFER_HOST) printf("in RAM ");
    if (b->sharingMode != VK_SHARING_MODE_CONCURRENT || b->queueFamilyIndexCount != 2) printf("one queue's ");
    return VK_SUCCESS;
}
static void vmaFlushAllocation(VmaAllocator v, VmaAllocation a, uint64_t o, uint64_t n) { (void)v, (void)a, (void)o, (void)n; }
static uint64_t of_batch;
static void vk_mem_defer_queue(uint64_t b) { of_batch = b; }
static void vk_defer_buffer(VkBuffer b, VmaAllocation a) {
    (void)a, (void)b, buffers--;
    if (of_batch) printf("let go after%llu ", (unsigned long long)of_batch);
}
static int tex_pf_tight(void) { return (int)tight; }
static int tex_pf_eligible(const tex_t *t, uint64_t max) { return t->L.size <= max; }
static int tex_pf_make(const tex_t *t, int whole) { printf("whole%d%s ", (int)(uintptr_t)t->mem, whole ? "" : "?"); return 1; }
static int vk_texture_stored_rows(const tex_t *s, uint32_t level, uint32_t layer, uint32_t x, uint32_t y, uint32_t rb, uint32_t rows, uint8_t *dst) {
    printf("read%d.%u.%u@%u,%u:%ux%u ", (int)(uintptr_t)s->mem, level, layer, x, y, rb, rows);
    return dst != NULL;
}
static void vk_upq_enter(void) { on_q = 1; }
static void vk_upq_leave(void) { on_q = 0; }
static uint64_t batch;
static uint64_t vk_upq_last(void) { return batch; }
static void vk_upq_flush(int over) { (void)over; }
static VkCommandBuffer vk_upload_begin(void) { if (on_q) batch++; return 1; }
static void vk_upload_end(void) {}
static void vk_upq_need(uint64_t v) { printf("after%llu ", (unsigned long long)v); }
static void vk_upload_after_q(uint64_t v) { (void)v; }
static void vk_astc_bc_readback(VkBuffer b) { want_bc = b; }
static VkDeviceSize wrote;
static VkDeviceSize vk_astc_bc_readback_take(void) { return wrote; }
static int vk_astc_record(VkCommandBuffer cb, VkBuffer s, VkDeviceSize n, const VkAstcRegion *r, int k, int bw, int bh, int srgb, VkImage img, uint32_t aspect, int bc7, VkBuffer rb) {
    (void)cb, (void)s, (void)n, (void)bw, (void)bh, (void)srgb, (void)aspect, (void)rb;
    if (img || bc7 != 1 || !on_q) printf("not only blocks ");
    wrote = 0;
    for (int i = 0; i < k; i++) wrote += (VkDeviceSize)((r[i].w + 3) / 4) * ((r[i].h + 3) / 4) * 16 * r[i].slices;
    return 1;
}
static void barrier(VkCommandBuffer cb, uint64_t a, uint64_t b, uint64_t c, uint64_t d) { (void)cb, (void)a, (void)b, (void)c, (void)d; }
static void vkCmdCopyBufferToImage(VkCommandBuffer cb, VkBuffer b, VkImage img, int lay, uint32_t n, const VkBufferImageCopy *r) {
    (void)cb, (void)img, (void)lay;
    printf("buf%d", (int)b);
    for (uint32_t i = 0; i < n; i++)
        printf(":%llu->%u.%u@%d,%d %ux%u", (unsigned long long)r[i].bufferOffset, r[i].imageSubresource.mipLevel, r[i].imageSubresource.baseArrayLayer,
               r[i].imageOffset.x, r[i].imageOffset.y, r[i].imageExtent.width, r[i].imageExtent.height);
    printf(" ");
}
static int pins, solo = 1;
static int mem_pin_read(uint64_t a, uint64_t n) { (void)a, (void)n; return unreadable ? 0 : ++pins; }
static void mem_unpin_read(int p) { (void)p; pins--; }
static void tex_par_solo_set(int on) { solo = on; }

#include "copies.inc"

static void plat_cond_wait(PlatCond *c, PlatMutex *m) {   // the thread finishes what it was making
    (void)c, (void)m;
    printf("waited ");
    for (int i = 0; i < COPIES; i++) if (ring[i].st == CP_MAKING) ring[i].st = CP_MADE, ring[i].buf = 77, ring[i].size = 16, buffers++, held += 16;
}

static uint32_t side = 256;
// SRC.LEVEL.LAYER.N.X.Y.W.H
static TexCopyAsk ask(const char *s) {
    unsigned m = 0;
    TexCopyAsk c = {.src = {.d = {1, side, side}, .L = {1 << 20}}};
    sscanf(s, "%u.%u.%u.%u.%u.%u.%u.%u", &m, &c.level, &c.layer, &c.n, &c.x, &c.y, &c.w, &c.h);
    c.src.mem = (void *)(uintptr_t)m;
    if (!c.w) c.src.d.format = 2;
    return c;
}

int main(int argc, char **argv) {
    VkTexImage dst = {5, 8192, 8192};
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i] + 1;
        TexCopyAsk c;
        switch (argv[i][0]) {
        case 'r': c = ask(a); printf("%s", tex_copy_asked(&c) ? "" : "no "); break;             // the game records it
        case 'm': while (tex_copy_next()) {} break;                                            // the threads run
        case 'M': plat_mutex_lock(&lk); ring[(asked - 1) % COPIES].st = CP_MAKING; plat_mutex_unlock(&lk); break;   // are at it
        case 'c': c = ask(a); if (!tex_copy_ready(&c, &dst, 1, 1, 3, 0, 0)) printf("itself "); break;   // the replay is there
        case 'e': c = ask(a); if (!tex_copy_ready(&c, &dst, 1, 11, 3, 0, 0)) printf("itself "); break;  // into a 4x4 level
        case 's': c = ask(a); vk_tex_copy_source(&c.src); break;                               // ... for a whole source
        case 'w': written++; break;                                                            // the game writes the source
        case 't': now_ns += strtoull(a, NULL, 10) * 1000000ull, tex_copy_expire(); break;
        case 'T': now_ns += strtoull(a, NULL, 10) * 1000000ull; break;
        case 'f': tight = 1; break;
        case 'z': side = (uint32_t)atoi(a); break;                                             // another texture there
        case 'q': tex_copy_stop(); break;
        case 'u': unreadable = 1; break;
        case 'n': for (int k = 0; k < atoi(a); k++) c = ask("9.0.0.1.0.0.8.8"), c.layer = (uint32_t)k, tex_copy_asked(&c); break;
        case 'b': printf("held%d,%d ", buffers, (int)(held >> 20)); break;
        }
    }
    if (pins || lk || !solo || on_q) printf("left open ");
    printf("\n");
    return 0;
}
"""

BOX = "7.2.5.1.16.8.64.32"  # level 2, layer 5 of texture 7, 64x32 texels at 16,8: 8 blocks a row, 4 rows of 8x8 ASTC


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    body = SOURCE.read_text(encoding="utf-8").partition('#include "platform/platform.h"\n')[2]
    return srccut.build(tmp_path_factory.mktemp("copies"), HARNESS, {"copies.inc": body})


def run(exe: Path, *args: str) -> str:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_a_copy_made_ahead_is_the_replays_copy(exe: Path) -> None:
    assert run(exe, f"r{BOX}", "m", f"c{BOX}", "b") == ("read7.2.5@32,1:128x4 after1 buf1:0->1.3@0,0 64x32 held0,0")


def test_each_layer_is_read_and_written_apart(exe: Path) -> None:
    assert run(exe, "r7.0.4.2.0.0.8.8", "m", "c7.0.4.2.0.0.8.8") == (
        "read7.0.4@0,0:16x1 read7.0.5@0,0:16x1 after1 buf1:0->1.3@0,0 8x8:64->1.4@0,0 8x8"
    )


def test_whole_blocks_stop_at_the_levels_edge(exe: Path) -> None:
    assert run(exe, "r7.0.0.1.0.0.2.2", "m", "e7.0.0.1.0.0.2.2").endswith("buf1:0->11.3@0,0 4x4")


def test_another_box_is_not_taken_for_it(exe: Path) -> None:
    for other in ("8.2.5.1.16.8.64.32", "7.1.5.1.16.8.64.32", "7.2.4.1.16.8.64.32", "7.2.5.1.16.8.64.24"):
        assert run(exe, f"r{BOX}", "m", f"c{other}").endswith("itself"), other


def test_the_same_copy_twice_is_two_copies(exe: Path) -> None:
    assert run(exe, f"r{BOX}", f"r{BOX}", "m", f"c{BOX}", f"c{BOX}", f"c{BOX}").split(" ", 2)[2] == (
        "after1 buf1:0->1.3@0,0 64x32 after2 buf2:0->1.3@0,0 64x32 itself"
    )


def test_a_copy_not_made_yet_is_the_replays(exe: Path) -> None:
    assert run(exe, f"r{BOX}", f"c{BOX}", "m", "b") == "itself held0,0"


def test_one_being_made_is_waited_for(exe: Path) -> None:
    assert run(exe, f"r{BOX}", "M", f"c{BOX}", "b") == "waited after0 buf77:0->1.3@0,0 64x32 held0,0"


def test_a_source_written_since_is_read_again(exe: Path) -> None:
    assert run(exe, f"r{BOX}", "m", "w", f"c{BOX}", "b") == "read7.2.5@32,1:128x4 let go after1 itself held0,0"


def test_storage_that_cannot_be_read_is_left_to_the_replay(exe: Path) -> None:
    assert run(exe, "u", f"r{BOX}", "m", f"c{BOX}", "b") == "itself held0,0"


def test_a_box_off_the_block_grid_is_left_to_the_replay(exe: Path) -> None:
    assert run(exe, "r7.0.0.1.4.0.8.8", "m", "c7.0.0.1.4.0.8.8", "b") == "itself held0,0"


def test_blocks_no_one_comes_for_go_after_three_seconds(exe: Path) -> None:
    assert run(exe, f"r{BOX}", "m", "t2900", "b", "t200", "b", f"c{BOX}").split(" ", 1)[1] == (
        "held1,0 let go after1 held0,0 itself"
    )


def test_at_most_256_mib_wait(exe: Path) -> None:
    # 8192x8192 texels are 64 MiB of blocks: the fifth is the replay's
    asks = [f"r7.0.{i}.1.0.0.8192.8192" for i in range(5)]
    assert run(exe, *asks, "m", "b").endswith("held4,256")


def test_more_copies_than_the_ring_holds(exe: Path) -> None:
    out = run(exe, "n4100", "c9.0.3.1.0.0.8.8", "m", "c9.0.3.1.0.0.8.8", "c9.0.4.1.0.0.8.8", "c9.0.4099.1.0.0.8.8")
    assert out.startswith("itself read9.0.4@") and out.count("read9") == 4096
    assert out.endswith("itself after1 buf1:0->1.3@0,0 8x8 after4096 buf4096:0->1.3@0,0 8x8")


def test_with_vram_nearly_full_the_blocks_wait_in_ram(exe: Path) -> None:
    assert run(exe, "f", f"r{BOX}", "m").startswith("in RAM ")


def test_a_source_is_made_once_for_its_levels(exe: Path) -> None:
    assert run(exe, "r7", "r7", "m", "s7", "T6", "r7", "m") == "no whole7 whole7"


def test_a_source_the_replay_reached_first_is_its_own(exe: Path) -> None:
    assert run(exe, "r7", "s7", "m") == ""
    assert run(exe, "r7", "M", "s7") == "waited"


def test_another_texture_at_the_address_has_its_own_blocks(exe: Path) -> None:
    # the first copy was recorded and never submitted; the storage then holds a texture of another size, never written since
    assert run(exe, f"r{BOX}", "m", "z512", f"c{BOX}").endswith(" itself")


def test_blocks_let_go_wait_for_their_batch(exe: Path) -> None:
    assert run(exe, f"r{BOX}", "m", "t3100").endswith(" let go after1")
    assert run(exe, f"r{BOX}", "m", "w", f"c{BOX}").endswith(" let go after1 itself")  # written since


def test_a_stop_lets_go_of_all(exe: Path) -> None:
    out = run(exe, f"r{BOX}", "r7.0.0.1.0.0.8.8", "m", "r7.0.1.1.0.0.8.8", "q", "b", "m", f"c{BOX}")
    assert out.endswith(" let go after1 let go after2 held0,0 itself")
