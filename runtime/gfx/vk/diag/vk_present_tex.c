// MKW_TRACE=present: which of the game's display textures each present shows, and what was drawn into it since it was
// last shown. The game turns between three; a picture from three presents ago on the screen (#1165, Intel on ANV) is
// either one of them shown again with nothing new in it, which these lines say, or a write the GPU did not finish or
// lost, which leaves them clean.
#include <string.h>

#include "host.h"
#include "vk.h"

#define PT_MAX 8   // display textures followed: the game has three, a mode change brings new ones

typedef struct {
    uintptr_t mem;                          // its storage, 0 unused
    uint32_t writes, draws, skipped;        // since it was last shown: passes and copies, draws recorded, draws left out
    uint64_t wrote, shown;                  // the frame of the last pass or copy into it, and the last that showed it
} PresentTex;

static PresentTex shown[PT_MAX];
static uint64_t cur = 1;   // the frame being recorded: the next present's

static PresentTex *find(const tex_t *t) {
    uintptr_t mem = t ? (uintptr_t)t->mem : 0;
    if (!mem) return NULL;
    for (int i = 0; i < PT_MAX; i++)
        if (__atomic_load_n(&shown[i].mem, __ATOMIC_ACQUIRE) == mem) return &shown[i];
    return NULL;
}

void vk_present_tex_write(const tex_t *t) {
    PresentTex *p = find(t);
    if (!p) return;
    __atomic_fetch_add(&p->writes, 1, __ATOMIC_RELAXED);
    __atomic_store_n(&p->wrote, __atomic_load_n(&cur, __ATOMIC_RELAXED), __ATOMIC_RELAXED);
}

void vk_present_tex_draw(const tex_t *t, int skipped) {
    PresentTex *p = find(t);
    if (p) __atomic_fetch_add(skipped ? &p->skipped : &p->draws, 1, __ATOMIC_RELAXED);
}

void vk_present_tex_shown(const tex_t *t, uint64_t frame) {
    PresentTex *p = find(t);
    __atomic_store_n(&cur, frame + 1, __ATOMIC_RELAXED);
    if (!p) {   // the first time: followed from here on, in the place of the one not shown for longest
        if (!t || !t->mem) return;
        p = &shown[0];
        for (int i = 1; i < PT_MAX; i++)
            if (shown[i].shown < p->shown) p = &shown[i];
        __atomic_store_n(&p->mem, 0, __ATOMIC_RELEASE);
        p->writes = p->draws = p->skipped = 0, p->wrote = 0, p->shown = frame;
        __atomic_store_n(&p->mem, (uintptr_t)t->mem, __ATOMIC_RELEASE);
        rt_log("present: frame %llu shows texture %d (%#llx, %ux%u) for the first time", (unsigned long long)frame,
               (int)(p - shown), (unsigned long long)(uintptr_t)t->mem, t->d.width, t->d.height);
        return;
    }
    uint32_t w = __atomic_exchange_n(&p->writes, 0, __ATOMIC_RELAXED), d = __atomic_exchange_n(&p->draws, 0, __ATOMIC_RELAXED),
             s = __atomic_exchange_n(&p->skipped, 0, __ATOMIC_RELAXED);
    uint64_t wrote = __atomic_load_n(&p->wrote, __ATOMIC_RELAXED);
    rt_log("present: frame %llu shows texture %d, last shown at frame %llu: %u passes and copies into it since, %u draws, "
           "%u draws skipped%s", (unsigned long long)frame, (int)(p - shown), (unsigned long long)p->shown, w, d, s,
           !w ? "; OLD PICTURE: nothing was drawn into it" : wrote != frame ? "; drawn in an earlier frame" : "");
    p->shown = frame;
}
