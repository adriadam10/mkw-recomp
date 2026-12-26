// Intel XeSS Super Resolution (MKW_TEMPORAL=xess) for vk_temporal.c, on Windows: libxess.dll, Intel's own, from the
// executable's folder (the settings download it, tools/prepare/libs.tsv), found through its entry points; the API's
// headers are in third_party/xess (MIT). It runs on any GPU with the features it asks for: with Intel's matrix units on
// an Arc, with integer dot products elsewhere. Intel publishes no Linux library.
//
// The library wants a device made for it: its extensions and features (VK_EXT_mutable_descriptor_type is the one the
// runtime does not have already) go into vk_device.c's lists only when xess is asked for at start, so every other player
// keeps main's device; picked later in the menu, it comes after a restart, as DLSS.
//
// A context holds the history of one picture of one size, and its quality setting takes a range of input sizes: they
// are kept per output size, setting and HDR state, three for each eye, the least used one going when a fourth is asked
// for. The inputs are vk_temporal.c's: the tonemapped scene (XESS_INIT_FLAG_LDR_INPUT_COLOR unless the game draws HDR),
// the depth (0 near) and the motion vectors in render pixels from this frame to the last. The replay's images live in
// GENERAL and XeSS reads its inputs in SHADER_READ_ONLY_OPTIMAL: they go there and back around each call.
//
// Which calls to make and in which order: MKW-THWOMP's vk_xess.cpp (MIT, docs/project/research.md) and Intel's guide.
#ifdef _WIN32
#include <windows.h>
#endif
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "platform/platform.h"
#include "vk.h"
#include "vk_temporal.h"
#include "xess_vk.h"

#define XESS_CTXS 3   // per eye

typedef struct {
    xess_quality_settings_t quality;
    xess_2d_t best, lo, hi;   // the input sizes the setting takes for one output size
} XessRange;

typedef struct {
    xess_context_handle_t ctx;
    uint32_t ow, oh;
    xess_quality_settings_t quality;
    int hdr;
    uint64_t used;
    XessRange range[8];   // of its output size
    int nrange;
} XessCtx;

static struct {
    int tried, loaded;     // libxess.dll and its entry points
    int start;             // 1 xess was asked for when the instance was made, -1 it was not
    int inst, exts, device;   // what it asks for is in the instance, in the device's extensions, in its features
    char version[24];
    __typeof__(&xessGetVersion) get_version;
    __typeof__(&xessVKGetRequiredInstanceExtensions) inst_exts;
    __typeof__(&xessVKGetRequiredDeviceExtensions) dev_exts;
    __typeof__(&xessVKGetRequiredDeviceFeatures) dev_feats;
    __typeof__(&xessVKCreateContext) create;
    __typeof__(&xessVKInit) init;
    __typeof__(&xessVKExecute) execute;
    __typeof__(&xessDestroyContext) destroy;
    __typeof__(&xessGetOptimalInputResolution) optimal;
    __typeof__(&xessSetLoggingCallback) set_log;
    __typeof__(&xessGetIntelXeFXVersion) xefx;
    XessCtx c[2 * XESS_CTXS];
    int cur[2];            // each eye's last context: another one starts without a history
    uint64_t tick;
    int fails;
} X;

static const char *xess_why(xess_result_t r) {
    switch (r) {
    case XESS_RESULT_WARNING_OLD_DRIVER: return "an old driver";
    case XESS_RESULT_ERROR_UNSUPPORTED_DEVICE: return "a GPU it does not support";
    case XESS_RESULT_ERROR_UNSUPPORTED_DRIVER: return "a driver it does not support";
    case XESS_RESULT_ERROR_INVALID_ARGUMENT: return "an invalid argument";
    case XESS_RESULT_ERROR_DEVICE_OUT_OF_MEMORY: return "not enough video memory";
    case XESS_RESULT_ERROR_DEVICE: return "a device function that failed";
    case XESS_RESULT_ERROR_UNSUPPORTED: return "unsupported here";
    default: return "an error";
    }
}

static void xess_said(const char *msg, xess_logging_level_t level) {   // any thread
    static int told;
    if (__atomic_fetch_add(&told, 1, __ATOMIC_RELAXED) < 40)
        rt_log("xess: %s %s", level >= XESS_LOGGING_LEVEL_ERROR ? "error:" : "warning:", msg ? msg : "");
}

// Before the device: libxess.dll loads and has every entry point used here
int vk_tmp_xess_library(void) {
    if (X.tried) return X.loaded;
    X.tried = 1;
#ifdef _WIN32
    char path[PLAT_PATH_MAX];
    char *cut = plat_exe_path(path, sizeof path) ? plat_last_sep(path) : NULL;
    if (!cut || (size_t)(cut - path) + sizeof "\\libxess.dll" > sizeof path) return 0;
    strcpy(cut, "\\libxess.dll");
    HMODULE m = LoadLibraryA(path);
    if (!m) {
        rt_log("xess: cannot load %s (error %lu): XeSS unavailable", path, GetLastError());
        return 0;
    }
#define SYM(field, name) X.field = (__typeof__(X.field))(void *)GetProcAddress(m, name)
    SYM(get_version, "xessGetVersion");
    SYM(inst_exts, "xessVKGetRequiredInstanceExtensions");
    SYM(dev_exts, "xessVKGetRequiredDeviceExtensions");
    SYM(dev_feats, "xessVKGetRequiredDeviceFeatures");
    SYM(create, "xessVKCreateContext");
    SYM(init, "xessVKInit");
    SYM(execute, "xessVKExecute");
    SYM(destroy, "xessDestroyContext");
    SYM(optimal, "xessGetOptimalInputResolution");
    SYM(set_log, "xessSetLoggingCallback");
    SYM(xefx, "xessGetIntelXeFXVersion");
#undef SYM
    if (!X.get_version || !X.inst_exts || !X.dev_exts || !X.dev_feats || !X.create || !X.init || !X.execute ||
        !X.destroy || !X.optimal) {
        rt_log("xess: %s lacks Vulkan entry points (older than XeSS 2.0?): XeSS unavailable", path);
        return 0;
    }
    xess_version_t v = {0};
    X.get_version(&v);
    snprintf(X.version, sizeof X.version, "%u.%u.%u", v.major, v.minor, v.patch);
    rt_log("xess: %s, XeSS %s", path, X.version);
    X.loaded = 1;
#else
    rt_log("xess: Intel publishes XeSS for Windows only");
#endif
    return X.loaded;
}

// Every name of the library's list into ext, once; 0 when they do not fit
static int names_add(const char *const *names, uint32_t count, const char **ext, uint32_t *n, uint32_t max) {
    for (uint32_t i = 0; i < count; i++) {
        uint32_t k = 0;
        while (k < *n && strcmp(ext[k], names[i])) k++;
        if (k < *n) continue;
        if (*n >= max) return 0;
        ext[(*n)++] = names[i];
        rt_log("xess: extension %s", names[i]);
    }
    return 1;
}

void vk_tmp_xess_instance_exts(const char **ext, uint32_t *n, uint32_t max) {
    if (!X.start) X.start = vk_tmp_engine() == VK_TMP_XESS ? 1 : -1;
    if (X.start < 0 || !vk_tmp_xess_library()) return;
    uint32_t count = 0, api = 0;
    const char *const *names = NULL;
    xess_result_t r = X.inst_exts(&count, &names, &api);
    if (r < 0 || api > VK_API_VERSION_1_3) {
        rt_log("xess: unavailable: %s (%d; it asks for Vulkan %u.%u)", xess_why(r), (int)r, VK_API_VERSION_MAJOR(api),
               VK_API_VERSION_MINOR(api));
        return;
    }
    X.inst = names_add(names, count, ext, n, max);
}

void vk_tmp_xess_device_exts(VkInstance inst, VkPhysicalDevice phys, const char **ext, uint32_t *n, uint32_t max) {
    if (!X.inst) return;
    uint32_t count = 0;
    const char *const *names = NULL;
    xess_result_t r = X.dev_exts(inst, phys, &count, &names);
    if (r < 0) {
        rt_log("xess: unavailable: %s (%d)", xess_why(r), (int)r);
        return;
    }
    X.exts = names_add(names, count, ext, n, max);
}

// The features Vulkan 1.1 to 1.3 took in: the device's own structures of those versions hold them (vk_device.c enables
// all the GPU has), and Vulkan forbids naming one twice
static int in_core(VkStructureType t) {
    switch (t) {
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_16BIT_STORAGE_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MULTIVIEW_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VARIABLE_POINTERS_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROTECTED_MEMORY_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SAMPLER_YCBCR_CONVERSION_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_DRAW_PARAMETERS_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_8BIT_STORAGE_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_ATOMIC_INT64_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_FLOAT16_INT8_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DESCRIPTOR_INDEXING_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SCALAR_BLOCK_LAYOUT_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGELESS_FRAMEBUFFER_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_UNIFORM_BUFFER_STANDARD_LAYOUT_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_SUBGROUP_EXTENDED_TYPES_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SEPARATE_DEPTH_STENCIL_LAYOUTS_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_HOST_QUERY_RESET_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_TIMELINE_SEMAPHORE_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_BUFFER_DEVICE_ADDRESS_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_MEMORY_MODEL_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_IMAGE_ROBUSTNESS_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_INLINE_UNIFORM_BLOCK_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PIPELINE_CREATION_CACHE_CONTROL_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PRIVATE_DATA_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_DEMOTE_TO_HELPER_INVOCATION_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_TERMINATE_INVOCATION_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_SIZE_CONTROL_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SYNCHRONIZATION_2_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_TEXTURE_COMPRESSION_ASTC_HDR_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ZERO_INITIALIZE_WORKGROUP_MEMORY_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_DYNAMIC_RENDERING_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SHADER_INTEGER_DOT_PRODUCT_FEATURES:
    case VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_MAINTENANCE_4_FEATURES: return 1;
    default: return 0;
    }
}

// The library's structures (more, its own list) that the device's chain does not have, put at the chain's end
// (*tail: where its next one goes); returns how many
static int features_merge(void *chain, void *more, void ***tail) {
    int added = 0;
    for (VkBaseOutStructure *f = more, *next; f; f = next) {
        next = f->pNext;
        int have = in_core(f->sType);
        for (const VkBaseOutStructure *c = chain; c && !have; c = c->pNext) have = c->sType == f->sType;
        if (have) continue;
        f->pNext = NULL;
        **tail = f, *tail = (void **)&f->pNext;
        added++;
    }
    return added;
}

void vk_tmp_xess_features(VkInstance inst, VkPhysicalDevice phys, void *chain, void ***tail) {
    if (!X.exts) return;
    void *more = NULL;
    xess_result_t r = X.dev_feats(inst, phys, &more);
    if (r < 0) {
        rt_log("xess: unavailable: %s (%d)", xess_why(r), (int)r);
        return;
    }
    int added = features_merge(chain, more, tail);
    X.device = 1;
    rt_log("xess: the device is made for XeSS %s (%d feature structures of its own)", X.version, added);
}

// Whether XeSS can run: it needs the device made for it. *why (may be NULL): "next start" when only that is missing.
int vk_tmp_xess_load(const char **why) {
    if (X.device) return 1;
    if (why) *why = !vk_ctx() ? "no device yet" : X.start < 0 ? "next start" : "unavailable";
    return 0;
}

// The setting for an input of w x h, of n ranges (best quality first): the one in use (cur, -1 none) while its range
// holds the size, so that the game's dynamic resolution does not change contexts at each step; else the first that
// holds it; else the one whose own size is the nearest.
static int range_pick(const XessRange *r, int n, uint32_t w, uint32_t h, int cur) {
#define HOLDS(i) (w >= r[i].lo.x && w <= r[i].hi.x && h >= r[i].lo.y && h <= r[i].hi.y)
    if (cur >= 0 && cur < n && HOLDS(cur)) return cur;
    int nearest = -1;
    uint32_t off = UINT32_MAX;
    for (int i = 0; i < n; i++) {
        if (HOLDS(i)) return i;
        uint32_t d = r[i].best.x > w ? r[i].best.x - w : w - r[i].best.x;
        if (d < off) nearest = i, off = d;
    }
    return nearest;
#undef HOLDS
}

static void ranges_ask(XessCtx *x, xess_context_handle_t ctx, uint32_t ow, uint32_t oh) {
    static const xess_quality_settings_t all[] = {
        XESS_QUALITY_SETTING_AA, XESS_QUALITY_SETTING_ULTRA_QUALITY_PLUS, XESS_QUALITY_SETTING_ULTRA_QUALITY,
        XESS_QUALITY_SETTING_QUALITY, XESS_QUALITY_SETTING_BALANCED, XESS_QUALITY_SETTING_PERFORMANCE,
        XESS_QUALITY_SETTING_ULTRA_PERFORMANCE};
    x->nrange = 0;
    for (size_t i = 0; i < sizeof all / sizeof *all; i++) {
        XessRange r = {.quality = all[i]};
        xess_2d_t out = {ow, oh};
        if (X.optimal(ctx, &out, all[i], &r.best, &r.lo, &r.hi) < 0) continue;
        rt_log("xess: %ux%u, setting %d: input %ux%u (%ux%u to %ux%u)", ow, oh, (int)all[i], r.best.x, r.best.y, r.lo.x,
               r.lo.y, r.hi.x, r.hi.y);
        x->range[x->nrange++] = r;
    }
}

static void ctx_destroy(void *ctx) { X.destroy(ctx); }   // completion thread

static void ctx_drop(XessCtx *x) {   // once the GPU is done with the submission being recorded
    if (x->ctx) vk_tmp_defer(ctx_destroy, x->ctx);
    *x = (XessCtx){0};
}

// The context for this picture, made when there is none; NULL when the library refuses it. *fresh: not the eye's last.
static XessCtx *context_for(uint32_t w, uint32_t h, uint32_t ow, uint32_t oh, int hdr, int eye, int *fresh) {
    XessCtx *own = X.c + eye * XESS_CTXS, *last = own + X.cur[eye], *pick = own;
#define SIZED(x) ((x)->ctx && (x)->ow == ow && (x)->oh == oh)
    const XessCtx *known = SIZED(last) ? last : NULL;   // one of this output size, for its ranges
    for (int i = 0; i < XESS_CTXS && !known; i++)
        if (SIZED(own + i)) known = own + i;
    if (known) {
        int cur = -1;
        for (int i = 0; i < known->nrange && known == last; i++)
            if (known->range[i].quality == last->quality) cur = i;
        int q = range_pick(known->range, known->nrange, w, h, cur);
        xess_quality_settings_t want = q < 0 ? XESS_QUALITY_SETTING_QUALITY : known->range[q].quality;
        for (int i = 0; i < XESS_CTXS; i++) {
            XessCtx *x = own + i;
            if (!SIZED(x) || x->hdr != hdr || x->quality != want) continue;
            *fresh = x != last, X.cur[eye] = i, x->used = ++X.tick;
            return x;
        }
    }
#undef SIZED
    for (int i = 0; i < XESS_CTXS; i++) {
        if (!own[i].ctx) { pick = own + i; break; }
        if (own[i].used < pick->used) pick = own + i;
    }
    ctx_drop(pick);
    const VkCtx *c = vk_ctx();
    uint64_t t0 = plat_now_ns();
    xess_context_handle_t ctx = NULL;
    vk_queue_lock();   // it uploads its network through a queue of the device
    xess_result_t r = X.create(c->instance, c->phys, c->device, &ctx);
    if (r >= 0 && ctx) {
        if (X.set_log) X.set_log(ctx, XESS_LOGGING_LEVEL_WARNING, xess_said);
        ranges_ask(pick, ctx, ow, oh);
        int q = range_pick(pick->range, pick->nrange, w, h, -1);
        pick->quality = q < 0 ? XESS_QUALITY_SETTING_QUALITY : pick->range[q].quality;
        xess_vk_init_params_t p = {.outputResolution = {ow, oh}, .qualitySetting = pick->quality,
                                   .initFlags = hdr ? XESS_INIT_FLAG_NONE : XESS_INIT_FLAG_LDR_INPUT_COLOR};
        r = X.init(ctx, &p);
    }
    vk_queue_unlock();
    if (r < 0 || !ctx) {
        rt_log("xess: no context for %ux%u -> %ux%u: %s (%d)", w, h, ow, oh, xess_why(r), (int)r);
        if (ctx) X.destroy(ctx);
        *pick = (XessCtx){0};
        return NULL;
    }
    xess_version_t fx = {0};
    if (X.xefx) X.xefx(ctx, &fx);   // 0.0.0 but on Intel's GPUs with their own path
    rt_log("xess: context %ux%u -> %ux%u, setting %d%s%s, XeFX %u.%u.%u, made in %.0f ms", w, h, ow, oh,
           (int)pick->quality, hdr ? ", HDR" : "", eye ? ", right eye" : "", fx.major, fx.minor, fx.patch,
           (double)(plat_now_ns() - t0) / 1e6);
    pick->ctx = ctx, pick->ow = ow, pick->oh = oh, pick->hdr = hdr, pick->used = ++X.tick;
    X.cur[eye] = (int)(pick - own), *fresh = 1;
    return pick;
}

static void inputs_layout(VkCommandBuffer cb, const VkTmpPic *const in[3], int read) {
    VkImageMemoryBarrier2 b[3];
    for (int i = 0; i < 3; i++)
        b[i] = (VkImageMemoryBarrier2){
            .sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2,
            .srcStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
            .srcAccessMask = read ? VK_ACCESS_2_MEMORY_WRITE_BIT : VK_ACCESS_2_NONE,
            .dstStageMask = VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT,
            .dstAccessMask = VK_ACCESS_2_MEMORY_READ_BIT | (read ? 0 : VK_ACCESS_2_MEMORY_WRITE_BIT),
            .oldLayout = read ? VK_IMAGE_LAYOUT_GENERAL : VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL,
            .newLayout = read ? VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL : VK_IMAGE_LAYOUT_GENERAL,
            .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
            .image = in[i]->img, .subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}};
    VkDependencyInfo d = {.sType = VK_STRUCTURE_TYPE_DEPENDENCY_INFO, .imageMemoryBarrierCount = 3,
                          .pImageMemoryBarriers = b};
    vkCmdPipelineBarrier2(cb, &d);
}

static xess_vk_image_view_info info(const VkTmpPic *p) {
    return (xess_vk_image_view_info){p->view, p->img, {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1}, p->fmt, p->w, p->h};
}

int vk_tmp_xess_upscale(VkCommandBuffer cb, const VkTmpPic *color, const VkTmpPic *depth, const VkTmpPic *mv,
                        const VkTmpPic *out, float jx, float jy, int reset, int hdr, int right_eye) {
    int fresh = 0;
    XessCtx *x = X.device ? context_for(color->w, color->h, out->w, out->h, hdr, right_eye != 0, &fresh) : NULL;
    if (!x) return 0;
    const VkTmpPic *in[3] = {color, depth, mv};
    inputs_layout(cb, in, 1);
    xess_vk_execute_params_t p = {
        .colorTexture = info(color), .velocityTexture = info(mv), .depthTexture = info(depth), .outputTexture = info(out),
        .jitterOffsetX = jx, .jitterOffsetY = jy, .exposureScale = 1.f, .resetHistory = reset || fresh,
        .inputWidth = color->w, .inputHeight = color->h};
    xess_result_t r = X.execute(x->ctx, cb, &p);
    inputs_layout(cb, in, 0);
    if (r < 0 && X.fails++ < 4)
        rt_log("xess: %ux%u -> %ux%u did not run: %s (%d)", color->w, color->h, out->w, out->h, xess_why(r), (int)r);
    return r >= 0;
}

void vk_tmp_xess_one_eye(void) {
    for (int i = XESS_CTXS; i < 2 * XESS_CTXS; i++) ctx_drop(X.c + i);
}

void vk_tmp_xess_off(void) {   // the upscaler turned off or changed: the contexts' memory goes
    for (int i = 0; i < 2 * XESS_CTXS; i++) ctx_drop(X.c + i);
}

void vk_tmp_xess_shutdown(void) {   // the device is idle and about to go
    for (int i = 0; i < 2 * XESS_CTXS; i++)
        if (X.c[i].ctx) X.destroy(X.c[i].ctx), X.c[i] = (XessCtx){0};
    X.device = 0;
}
