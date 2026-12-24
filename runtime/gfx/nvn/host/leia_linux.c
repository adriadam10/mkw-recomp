// The LeiaSR runtime on Linux (leia.h): libLeiaSR_runtime.so of https://github.com/LeiaInc/LeiaSR-Runtime, installed by
// the player, whose Vulkan weaver is recorded into the frame's own commands.
//
// - The library has two entry points: srNegotiateVersion(version) and srGetDispatchTable(table, bytes), which fills in
//   its functions in a fixed order that later versions only add to. That order, the structures' layouts and the values
//   here are those of Leia's SDK 1.39.2 headers (sr_loader.h, sr_vk.h, sr_weaver.h, sr_types.h; Apache-2.0); none of its
//   code is used. A slot an older runtime lacks stays NULL, and everything past the weave itself may be missing.
// - Making the weaver submits to the graphics queue and waits for it, so that happens under the queue lock.
// - Not run on a display yet: it is written to the headers and to Leia's Linux example.
#ifndef _WIN32
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "cfg.h"
#include "leia.h"
#include "platform/platform.h"
#include "vk.h"

#define API_VERSION (1ull << 48)   // 1.0
enum { T_INSTANCE = 1, T_WEAVER_VULKAN = 9, T_LENS = 10 };   // SrStructureType

typedef struct { int type; const void *next; uint64_t api; int network; uint32_t lens; const char *name; } InstanceInfo;
typedef struct { int type; const void *next; void *device, *phys, *queue, *pool; unsigned long window; } WeaverInfo;
typedef struct { int type; const void *next; uint32_t admin; } LensInfo;
_Static_assert(sizeof(InstanceInfo) == 40 && sizeof(WeaverInfo) == 56 && sizeof(LensInfo) == 24, "as sr_vk.h, sr_instance.h, sr_lens.h");

enum {   // places in SrDispatchTable where there is no Direct3D
    INSTANCE_NEW = 0, INSTANCE_FREE = 1, INITIALIZE = 2, WEAVER_FREE = 26, WEAVE = 27, LATE_SET = 32, LATE_GET = 33, SRGB = 34,
    CONTRAST_SET = 36, CONTRAST_GET = 37, ACT_SET = 38, ACT_GET = 39, LENS_NEW = 42, LENS_FREE = 43, LENS_ON = 44, LENS_OFF = 45,
    WEAVER_NEW = 58, INPUT = 59, OUTPUT = 60, COMMANDS = 61, VIEWPORT = 62, SCISSOR = 63, ORIGIN = 64, SUBMITTED = 70, TABLE = 118
};

static struct {
    void *lib;
    void *fn[TABLE];
    char from[512];
    void *instance, *weaver, *lens;
    LeiaOpen o;
    VkCommandPool pool;
    VkRenderPass pass;
    VkFramebuffer fb;
    int act0;
    float contrast0;
} L;

// CALL(slot, (parameter types), arguments...): its SrResult, negative for a failure; -1000 when the runtime lacks it
#define CALL(slot, types, ...) (L.fn[slot] ? ((int (*) types)L.fn[slot])(__VA_ARGS__) : -1000)

static int say(char *err, int n, int ret, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(err, (size_t)n, fmt, ap);
    va_end(ap);
    return ret;
}

// ---- finding it: SR_RUNTIME_PATH, what the installed runtime registered, beside the game, the system's libraries

static void *lib_at(const char *path) {
    void *l = *path ? plat_lib_open(path) : NULL;
    if (l) snprintf(L.from, sizeof L.from, "%s", path);
    return l;
}

static void *lib_registered(void) {
    FILE *f = fopen("/etc/leia/sr/1/active_runtime.json", "rb");
    if (!f) return NULL;
    char b[2048], *p, *e;
    size_t k = fread(b, 1, sizeof b - 1, f);
    fclose(f);
    b[k] = 0;
    if (!(p = strstr(b, "\"library_path\"")) || !(p = strchr(p + 14, ':')) || !(p = strchr(p, '"')) || !(e = strchr(p + 1, '"')))
        return NULL;
    *e = 0;
    return lib_at(p + 1);
}

static void *lib_beside(void) {
    char p[512];
    ssize_t k = readlink("/proc/self/exe", p, sizeof p - 32);
    if (k <= 0) return NULL;
    p[k] = 0;
    char *s = strrchr(p, '/');
    if (!s) return NULL;
    strcpy(s + 1, "libLeiaSR_runtime.so");
    return lib_at(p);
}

static int runtime(char *err, int n) {
    if (L.lib) return 1;
    const char *env = getenv("SR_RUNTIME_PATH");
    void *l = env ? lib_at(env) : NULL;
    if (!l) l = lib_registered();
    if (!l) l = lib_beside();
    if (!l) l = lib_at("libLeiaSR_runtime.so");
    if (!l) return say(err, n, 0, "no LeiaSR runtime is installed (https://github.com/LeiaInc/LeiaSR-Runtime)");
    int (*negotiate)(uint64_t) = (int (*)(uint64_t))plat_lib_sym(l, "srNegotiateVersion");
    int (*table)(void **, size_t) = (int (*)(void **, size_t))plat_lib_sym(l, "srGetDispatchTable");
    if (!negotiate || !table) return say(err, n, 0, "%s is not a LeiaSR runtime", L.from);
    int r = negotiate(API_VERSION);
    if (r < 0) return say(err, n, 0, "the LeiaSR runtime %s does not have version 1.0 of its interface (%d)", L.from, r);
    memset(L.fn, 0, sizeof L.fn);
    r = table(L.fn, sizeof L.fn);
    if (r < 0) return say(err, n, 0, "the LeiaSR runtime %s gave no functions (%d)", L.from, r);
    static const int need[] = {INSTANCE_NEW, INSTANCE_FREE, INITIALIZE, WEAVER_FREE, WEAVE, WEAVER_NEW, INPUT, OUTPUT, COMMANDS, VIEWPORT};
    for (size_t i = 0; i < sizeof need / sizeof *need; i++)
        if (!L.fn[need[i]]) return say(err, n, 0, "the LeiaSR runtime %s has no Vulkan weaver (it needs 1.39 or newer)", L.from);
    L.lib = l;
    return 1;
}

int leia_runtime_name(char *out, int n) {
    snprintf(out, (size_t)n, "%s", L.from);
    return L.lib != NULL;
}

// ---- the weaver

int leia_open(const LeiaOpen *o, LeiaShared *s, char *err, int n) {
    *s = (LeiaShared){0};
    if (!runtime(err, n)) return LEIA_FAIL_RUNTIME;
    L.o = *o;
    VkCommandPoolCreateInfo pci = {.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
                                   .flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, .queueFamilyIndex = o->family};
    if (vkCreateCommandPool(o->device, &pci, NULL, &L.pool) != VK_SUCCESS) return say(err, n, LEIA_FAIL_RUNTIME, "no command pool");
    InstanceInfo ii = {.type = T_INSTANCE, .api = API_VERSION, .name = "MKW Recomp"};
    int why = LEIA_FAIL_DISPLAY, r = CALL(INSTANCE_NEW, (const InstanceInfo *, void **), &ii, &L.instance);
    if (r < 0 || !L.instance) say(err, n, 0, "the LeiaSR runtime made no instance (%d): is its service running?", r);
    else {
        WeaverInfo wi = {.type = T_WEAVER_VULKAN, .device = o->device, .phys = o->phys, .queue = o->queue, .pool = (void *)L.pool,
                         .window = o->window};
        vk_queue_lock();
        r = CALL(WEAVER_NEW, (void *, const WeaverInfo *, void **), L.instance, &wi, &L.weaver);
        vk_queue_unlock();
        if (r < 0 || !L.weaver) say(err, n, 0, "the LeiaSR runtime made no weaver (%d): is a 3D display connected?", r);
        else {
            LensInfo li = {.type = T_LENS};
            if (CALL(LENS_NEW, (void *, const LensInfo *, void **), L.instance, &li, &L.lens) >= 0 && L.lens)
                CALL(LENS_ON, (void *), L.lens);
            r = CALL(INITIALIZE, (void *), L.instance);
            if (r >= 0) {
                CALL(SRGB, (void *, uint32_t, uint32_t), L.weaver, 1, 1);   // the pictures are sRGB in a UNORM image
                CALL(LATE_SET, (void *, uint32_t), L.weaver, L.fn[SUBMITTED] != NULL);
                if (!o->window) CALL(ORIGIN, (void *, int32_t, int32_t), L.weaver, 0, 0);   // Wayland tells no position
                L.act0 = -1, L.contrast0 = 0;
                CALL(ACT_GET, (void *, int32_t *), L.weaver, &L.act0);
                CALL(CONTRAST_GET, (void *, float *), L.weaver, &L.contrast0);
                return 0;
            }
            say(err, n, 0, "the LeiaSR runtime did not start (%d)", r);
        }
    }
    leia_close();
    return why;
}

int leia_attach(VkImageView views, VkImageView woven) {
    VkAttachmentDescription a = {.format = L.o.format, .samples = VK_SAMPLE_COUNT_1_BIT, .loadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE,
                                 .storeOp = VK_ATTACHMENT_STORE_OP_STORE, .stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE,
                                 .stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE,
                                 .initialLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL,
                                 .finalLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkAttachmentReference ref = {0, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL};
    VkSubpassDescription sub = {.pipelineBindPoint = VK_PIPELINE_BIND_POINT_GRAPHICS, .colorAttachmentCount = 1, .pColorAttachments = &ref};
    VkRenderPassCreateInfo rp = {.sType = VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO, .attachmentCount = 1, .pAttachments = &a,
                                 .subpassCount = 1, .pSubpasses = &sub};
    if (vkCreateRenderPass(L.o.device, &rp, NULL, &L.pass) != VK_SUCCESS) return L.pass = VK_NULL_HANDLE, 0;
    VkFramebufferCreateInfo fb = {.sType = VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO, .renderPass = L.pass, .attachmentCount = 1,
                                  .pAttachments = &woven, .width = L.o.w, .height = L.o.h, .layers = 1};
    if (vkCreateFramebuffer(L.o.device, &fb, NULL, &L.fb) != VK_SUCCESS) return L.fb = VK_NULL_HANDLE, 0;
    int w = (int)L.o.w, h = (int)L.o.h;
    int ok = CALL(INPUT, (void *, uint64_t, int32_t, int32_t, int32_t), L.weaver, (uint64_t)views, 2 * w, h, (int32_t)L.o.format) >= 0 &&
             CALL(OUTPUT, (void *, uint64_t, int32_t, int32_t, int32_t), L.weaver, (uint64_t)L.fb, w, h, (int32_t)L.o.format) >= 0 &&
             CALL(VIEWPORT, (void *, int32_t, int32_t, int32_t, int32_t), L.weaver, 0, 0, w, h) >= 0;   // edges, not a size
    CALL(SCISSOR, (void *, int32_t, int32_t, int32_t, int32_t), L.weaver, 0, 0, w, h);
    return ok;
}

// Under X11 the runtime follows the window itself. A Wayland window's place is unknown: only a full screen is right.
int leia_on_display(void) { return L.o.window || cfg_bool("MKW_FULLSCREEN"); }

int leia_weave(uint64_t ready, uint64_t done) { return (void)ready, (void)done, 1; }   // it is in the frame (leia_record)

int leia_record(VkCommandBuffer cb) {
    return CALL(COMMANDS, (void *, void *), L.weaver, cb) >= 0 && CALL(WEAVE, (void *), L.weaver) >= 0;
}

void leia_submitted(VkQueue q) { CALL(SUBMITTED, (void *, void *), L.weaver, q); }

int leia_late_latching(void) {
    uint32_t on = 0;
    return CALL(LATE_GET, (void *, uint32_t *), L.weaver, &on) >= 0 && on;
}

void leia_tune(int act, float contrast) {
    int m = act ? act - 1 : L.act0;
    float c = contrast > 0 ? contrast : L.contrast0;
    if (m >= 0) CALL(ACT_SET, (void *, int32_t), L.weaver, m);
    if (c > 0) CALL(CONTRAST_SET, (void *, float), L.weaver, c);
}

void leia_own_tuning(int *act, float *contrast) { *act = L.act0, *contrast = L.contrast0; }

void leia_lens_off(void) {
    if (L.lens) CALL(LENS_OFF, (void *), L.lens);
}

void leia_close(void) {
    leia_lens_off();
    vk_queue_lock();   // (its own Vulkan objects)
    if (L.weaver) CALL(WEAVER_FREE, (void *), L.weaver);
    vk_queue_unlock();
    if (L.lens) CALL(LENS_FREE, (void *), L.lens);
    if (L.instance) CALL(INSTANCE_FREE, (void *), L.instance);
    L.weaver = L.lens = L.instance = NULL;
    if (L.fb) vkDestroyFramebuffer(L.o.device, L.fb, NULL);
    if (L.pass) vkDestroyRenderPass(L.o.device, L.pass, NULL);
    if (L.pool) vkDestroyCommandPool(L.o.device, L.pool, NULL);
    L.fb = VK_NULL_HANDLE, L.pass = VK_NULL_HANDLE, L.pool = VK_NULL_HANDLE;
}
#endif
