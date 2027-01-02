// Room in video memory for the VRAM mirrors (vk_mem_mirror.c).
//
// MKW_MIRROR_ROOM (default MKW_GAME_AHEAD's, core/base/ahead.c; 0: an eighth of the budget stays free and a refusal is
// for good, as before): with the game a frame ahead of the GPU, a twentieth stays free, and the pools refused are tried
// again once there is room.
// Why: a frame that uses one pool without a mirror has to be waited for itself (nvn_api_core.c fence_late), so a few small
// pools take away the whole frame ahead. Two players on a GTX 1050 Ti of 4 GB (flatcr2, 02/01/2027): a race's load
// passed the eighth for a moment (3,166 of 3,524 MiB), 53 pools of 36 MiB in all were refused, and with the use back at
// 2,858 MiB the game still waited 9.8 ms a frame for the GPU. Without the frame ahead a refused pool only costs the GPU
// its reads over PCIe, and trying them again saved it nothing (vk_mem_mirror.c, f-sim-1080-fit7).
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"
#include "vk_mem_internal.h"
#include "platform/platform.h"

#define RETRY_SUBS 60   // submissions between two tries: some 20 frames of a race

static int later;   // replay thread: pools were refused for want of room since the last look

static int mroom_on(void) {
    static int on = -1;
    if (on < 0) {
        const char *v = cfg_get("MKW_MIRROR_ROOM");
        on = strcmp(v && *v ? v : rt_ahead(), "0") != 0;
        if (on) rt_log("mem: mirrors may fill video memory up to a twentieth, and those refused are tried again (MKW_MIRROR_ROOM)");
    }
    return on;
}

int mroom_fits(uint64_t used, uint64_t budget, uint64_t n) {
    return used + n + budget / (mroom_on() ? 20 : 8) <= budget;
}

// MKW_MIRROR_MIB (a test, default none): at most so many MiB of mirrors, to run as a card short of memory does
int mroom_capped(uint64_t n) {
    static int64_t most = -1;
    if (most < 0) most = cfg_get("MKW_MIRROR_MIB") ? strtoll(cfg_get("MKW_MIRROR_MIB"), NULL, 10) << 20 : 0;
    return most && m_live_bytes + (int64_t)n > most;
}

void mroom_refused(PoolRec *r) {
    if (mroom_on()) r->mlater = 1, later = 1;
}

// Start of a submission, the one before handed over whole: the refused pools that fit now get their mirror at their next
// use. A block more than they need has to be free, or the first of them would take the room of the rest. The GPU wrote
// into the imported pool itself until now: it is waited for once, so the mirror's first copy holds those bytes.
void mroom_retry(uint32_t sub) {
    uint64_t used, budget, want = VK_MEM_BLOCK;
    int exact, n = 0, left = 0;
    if (!later || sub % RETRY_SUBS || !vk_mem_vram(&used, &budget, &exact)) return;
    plat_mutex_lock_shared(&pool_lock);
    for (int i = 0; i < pool_index.n; i++) {
        PoolRec *r = pool_index.e[i].buf;
        if (!r || !r->mlater) continue;
        uint64_t size = r->import_hi - r->import_lo;
        if (!mroom_fits(used, budget, want + size) || mroom_capped(want + size - VK_MEM_BLOCK)) {
            left = 1;
            continue;
        }
        want += size, n++;
        r->mlater = 0;
        mirror_again(r);
    }
    plat_mutex_unlock_shared(&pool_lock);
    later = left;
    if (!n) return;
    vk_sync_fence_wait(vk_sync_issued(), UINT64_MAX);
    static int logged;
    if (logged++ < 8)
        rt_log("mem: %d pools without a mirror (%.1f MiB) get one now: %.0f of %.0f MiB in use", n,
               (double)(want - VK_MEM_BLOCK) / 1048576.0, (double)used / 1048576.0, (double)budget / 1048576.0);
}
