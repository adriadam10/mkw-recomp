// The theatre (MKW_VR=theater): what the game's window shows, on a big screen in front of the player in a VR headset.
// - The headset is found before Vulkan starts: its runtime names the extensions and the GPU it needs (XR_KHR_vulkan_enable, the
//   first of OpenXR's two Vulkan extensions: the game goes on making its own instance and device).
// - A thread of its own keeps the headset's rhythm (xrWaitFrame, 72 to 120 times a second) and shows the last picture
//   again when the game has no new one; the headset corrects the turn of the head by itself, so the game's rate is not felt in it.
// - gfx_present.c copies each finished frame, menu included, into the headset's image (vr_picture_begin, _end). With
//   stereoscopic 3D on (MKW_STEREO) each eye gets its own picture.
// - Whatever fails, the game stays in its window and the log says why.
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <vulkan/vulkan.h>

#define XR_USE_GRAPHICS_API_VULKAN
#include "vr.h"
#include "vr_loader.h"
#include "vr_view.h"
#include "openxr_platform.h"

#include "cfg.h"
#include "gfx/nvn/host/gfx.h"
#include "gfx/vk/device/vk.h"
#include "host.h"
#include "platform/platform.h"

#define SCREEN_FAR 2.5f    // metres from the head to the screen
#define SCREEN_WIDE 3.0f   // its width at MKW_VR_SCREEN=100: 62 degrees, a seat in the middle of a cinema
#define IMAGES 8
#define HEADS 16           // frames of the game on their way to the headset, with room to spare
#define CANVASES 4         // the textures the game presents take turns: three at most
#define WORLD_SCALE 1.0f   // the game's units in a metre: a hypothesis, to be measured against a kart

// Every OpenXR function used here, got from the runtime
#define XR_FUNCS(F) \
    F(LocateViews) F(EnumerateViewConfigurationViews) F(GetSystem) F(GetSystemProperties) F(GetInstanceProperties) F(DestroyInstance) F(PollEvent) F(CreateSession) \
    F(DestroySession) F(BeginSession) F(EndSession) F(CreateReferenceSpace) F(WaitFrame) F(BeginFrame) F(EndFrame) \
    F(EnumerateSwapchainFormats) F(CreateSwapchain) F(DestroySwapchain) F(EnumerateSwapchainImages) \
    F(AcquireSwapchainImage) F(WaitSwapchainImage) F(ReleaseSwapchainImage) F(EnumerateEnvironmentBlendModes) \
    F(GetVulkanInstanceExtensionsKHR) F(GetVulkanDeviceExtensionsKHR) F(GetVulkanGraphicsDeviceKHR) \
    F(GetVulkanGraphicsRequirementsKHR)
#define DECL(f) PFN_xr##f f;
static struct { XR_FUNCS(DECL) } X;
#undef DECL

typedef struct {
    XrSwapchain sc;
    VkImage img[IMAGES];
    uint32_t n, w, h, layers;
    VkFormat window;    // the window's format it was made for
    float aspect;
    int shown;          // an image was released: the screen has a picture
    int acquired;       // the present's: img[index] is its to write
    uint32_t index;
} Screen;

// The head as a frame of the game was drawn for it, and the field it was drawn with
typedef struct { uint64_t frame; VrPose pose; float half_eyes, half_h; } Head;   // frame 0: none

static struct {
    int opened, on;     // vr_open ran; a headset is there
    int lines;          // vr_lines
    int immersive;
    XrInstance inst;
    XrSystemId sys;
    VkPhysicalDevice gpu;   // the headset's
    XrSession session;
    XrSpace space;
    XrEnvironmentBlendMode blend;
    PlatThread *thread;
    int quit;
    int running;        // between xrBeginSession and xrEndSession
    PlatMutex lock;     // the screen, which the present makes and the thread shows
    Screen s, hud;
    int hud_on;         // s's picture is a race's without its HUD
    Head at;            // under lock: the head s's picture was drawn for; frame 0: it goes on the screen
    PlatMutex head_lock;
    Head now, sent[HEADS];   // the latest head, and those the game was given
    VrGiven given[HEADS];    // the views they made of the race's camera
    struct { VkImage canvas; uint64_t at; Head h; } drawn[CANVASES];   // the one the scene in each presented texture was drawn with
    unsigned nsent;
    uint64_t found, renumbered, strange;   // for the log (log_heads)
    float off, strange_off;
    uint64_t sent_ns;
    float half_w;
    Head next;          // the present's: the picture about to be made
    // the present's (under its own lock)
    int hud_next;
    int refused;        // said once why no picture can be made for this window format
    char inst_ext[2048], dev_ext[2048];   // the names stay: Vulkan's lists point into them
    uint64_t pictures, busy, frames;
} V = {.lock = PLAT_MUTEX_INIT, .head_lock = PLAT_MUTEX_INIT};

int vr_on(void) { return __atomic_load_n(&V.on, __ATOMIC_ACQUIRE); }

static void lost(const char *what, XrResult r) {
    if (__atomic_exchange_n(&V.on, 0, __ATOMIC_ACQ_REL))
        rt_log("vr: %s (%d): the headset is off for the rest of this run, the game goes on in its window", what, (int)r);
}

static int get(PFN_xrGetInstanceProcAddr gipa, const char *name, void *out) {
    PFN_xrVoidFunction f = NULL;
    if (XR_FAILED(gipa(V.inst, name, &f)) || !f) return rt_log("vr: the runtime has no %s", name), 0;
    memcpy(out, &f, sizeof f);
    return 1;
}

static int open_runtime(void) {
    char why[2400];
    PFN_xrGetInstanceProcAddr gipa = vr_runtime_load(why, sizeof why);
    if (!gipa) return rt_log("vr: no OpenXR runtime: %s", why), 0;
    PFN_xrCreateInstance create = NULL;
    if (!get(gipa, "xrCreateInstance", &create)) return 0;
    const char *ext[] = {XR_KHR_VULKAN_ENABLE_EXTENSION_NAME};
    XrInstanceCreateInfo ci = {.type = XR_TYPE_INSTANCE_CREATE_INFO,
                               .applicationInfo = {.applicationName = "MKW Recomp", .engineName = "MKW Recomp",
                                                   .apiVersion = XR_API_VERSION_1_0},
                               .enabledExtensionCount = 1, .enabledExtensionNames = ext};
    XrResult r = create(&ci, &V.inst);
    if (XR_FAILED(r)) return rt_log("vr: %s gives no instance (%d)", why, (int)r), V.inst = XR_NULL_HANDLE, 0;
#define GET(f) if (!get(gipa, "xr" #f, &X.f)) return 0;
    XR_FUNCS(GET)
#undef GET
    XrInstanceProperties ip = {.type = XR_TYPE_INSTANCE_PROPERTIES};
    X.GetInstanceProperties(V.inst, &ip);
    XrSystemGetInfo gi = {.type = XR_TYPE_SYSTEM_GET_INFO, .formFactor = XR_FORM_FACTOR_HEAD_MOUNTED_DISPLAY};
    r = X.GetSystem(V.inst, &gi, &V.sys);
    if (XR_FAILED(r)) return rt_log("vr: %s finds no headset (%d): is it connected and on?", ip.runtimeName, (int)r), 0;
    XrSystemProperties sp = {.type = XR_TYPE_SYSTEM_PROPERTIES};
    X.GetSystemProperties(V.inst, V.sys, &sp);
    XrGraphicsRequirementsVulkanKHR need = {.type = XR_TYPE_GRAPHICS_REQUIREMENTS_VULKAN_KHR};
    X.GetVulkanGraphicsRequirementsKHR(V.inst, V.sys, &need);   // asked before a session, as OpenXR demands
    uint32_t n = 0;
    if (XR_FAILED(r = X.GetVulkanInstanceExtensionsKHR(V.inst, V.sys, sizeof V.inst_ext, &n, V.inst_ext)) ||
        XR_FAILED(r = X.GetVulkanDeviceExtensionsKHR(V.inst, V.sys, sizeof V.dev_ext, &n, V.dev_ext)))
        return rt_log("vr: %s does not say which Vulkan extensions it needs (%d)", ip.runtimeName, (int)r), 0;
    rt_log("vr: %s on %s %u.%u.%u, Vulkan %u.%u or later; instance extensions [%s], device [%s]", sp.systemName,
           ip.runtimeName, (unsigned)XR_VERSION_MAJOR(ip.runtimeVersion), (unsigned)XR_VERSION_MINOR(ip.runtimeVersion),
           (unsigned)XR_VERSION_PATCH(ip.runtimeVersion), (unsigned)XR_VERSION_MAJOR(need.minApiVersionSupported),
           (unsigned)XR_VERSION_MINOR(need.minApiVersionSupported), V.inst_ext, V.dev_ext);
    return 1;
}

// The immersive view's lines from what the headset asks for each eye, with MKW_VR_RESOLUTION=headset
static int headset_lines(void) {
    XrViewConfigurationView v[2] = {{.type = XR_TYPE_VIEW_CONFIGURATION_VIEW}, {.type = XR_TYPE_VIEW_CONFIGURATION_VIEW}};
    uint32_t n = 0;
    XrResult r = X.EnumerateViewConfigurationViews(V.inst, V.sys, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO, 2, &n, v);
    if (XR_FAILED(r) || !n) return rt_log("vr: the headset does not say its resolution (%d)", (int)r), 0;
    int asked = V.immersive && !strcmp(cfg_value("MKW_VR_RESOLUTION"), "headset");
    int lines = asked ? vr_view_lines(v[0].recommendedImageRectHeight) : 0;
    rt_log("vr: the headset asks for %ux%u per eye; the game draws %d lines (0: the Resolution setting's)",
           v[0].recommendedImageRectWidth, v[0].recommendedImageRectHeight, lines);
    return lines;
}

int vr_open(void) {
    if (!V.opened) {
        V.opened = 1;
        V.immersive = vr_immersive_asked();
        if (strcmp(cfg_value("MKW_VR"), "theater") && !V.immersive) return 0;
        int ok = open_runtime();
        if (!ok && V.inst && X.DestroyInstance) X.DestroyInstance(V.inst), V.inst = XR_NULL_HANDLE;
        if (ok) V.lines = headset_lines();
        __atomic_store_n(&V.on, ok, __ATOMIC_RELEASE);
    }
    return vr_on();
}

static int offered(const VkExtensionProperties *e, uint32_t n, const char *name) {
    for (uint32_t i = 0; i < n; i++) if (!strcmp(e[i].extensionName, name)) return 1;
    return 0;
}

// names: separated by spaces, as the runtime gives them; cut in place. One that Vulkan does not have (pd NULL: its instance)
// would make vkCreateInstance or vkCreateDevice fail, and the game with it: the headset goes instead.
static void add_exts(char *names, VkPhysicalDevice pd, const char **ext, uint32_t *n, uint32_t max) {
    uint32_t nh = 0;
    if (pd) vkEnumerateDeviceExtensionProperties(pd, NULL, &nh, NULL);
    else vkEnumerateInstanceExtensionProperties(NULL, &nh, NULL);
    VkExtensionProperties *have_all = calloc(nh + 1, sizeof *have_all);
    if (!have_all) { lost("out of memory for its Vulkan extensions", XR_SUCCESS); return; }
    if (pd) vkEnumerateDeviceExtensionProperties(pd, NULL, &nh, have_all);
    else vkEnumerateInstanceExtensionProperties(NULL, &nh, have_all);
    char all[sizeof V.dev_ext];
    snprintf(all, sizeof all, "%s", names);
    char *save = NULL;
    for (char *p = strtok_r(all, " ", &save); p; p = strtok_r(NULL, " ", &save))
        if (!offered(have_all, nh, p)) {
            rt_log("vr: the headset needs Vulkan's %s, which this GPU or driver does not have", p);
            lost("a Vulkan extension is missing", XR_SUCCESS);
        }
    free(have_all);
    if (!vr_on()) return;
    for (char *p = names; *p;) {
        char *end = p + strcspn(p, " ");
        int last = !*end;
        *end = 0;
        int have = !*p;
        for (uint32_t i = 0; i < *n && !have; i++) have = !strcmp(ext[i], p);
        if (!have && *n >= max) { lost("no room for its Vulkan extensions", XR_SUCCESS); return; }
        if (!have) ext[(*n)++] = p;
        if (last) break;
        p = end + 1;
    }
}

void vr_instance_exts(const char **ext, uint32_t *n, uint32_t max) {
    if (vr_on()) add_exts(V.inst_ext, VK_NULL_HANDLE, ext, n, max);
}

void vr_device_exts(VkPhysicalDevice pd, const char **ext, uint32_t *n, uint32_t max) {
    if (!vr_on()) return;
    if (pd != V.gpu) { lost("the game runs on another GPU than the headset's (MKW_GPU_NAME, MKW_GPU_INDEX)", XR_SUCCESS); return; }
    add_exts(V.dev_ext, pd, ext, n, max);
}

VkPhysicalDevice vr_gpu(VkInstance inst) {
    VkPhysicalDevice pd = VK_NULL_HANDLE;
    if (!vr_on()) return pd;
    XrResult r = X.GetVulkanGraphicsDeviceKHR(V.inst, V.sys, inst, &pd);
    if (XR_FAILED(r)) return lost("the headset's GPU is not known", r), (VkPhysicalDevice)VK_NULL_HANDLE;
    return V.gpu = pd;
}

// ---------------------------------------------------------------- the headset's thread

// 0: this session is over
static int events(void) {
    for (;;) {
        XrEventDataBuffer e = {.type = XR_TYPE_EVENT_DATA_BUFFER};
        XrResult r = X.PollEvent(V.inst, &e);
        if (r == XR_EVENT_UNAVAILABLE) return 1;
        if (XR_FAILED(r)) return lost("no more events from the headset", r), 0;
        if (e.type == XR_TYPE_EVENT_DATA_INSTANCE_LOSS_PENDING) return lost("the headset's program is closing", r), 0;
        if (e.type != XR_TYPE_EVENT_DATA_SESSION_STATE_CHANGED) continue;
        XrEventDataSessionStateChanged sc;
        memcpy(&sc, &e, sizeof sc);
        rt_log("vr: session state %d", (int)sc.state);
        if (sc.state == XR_SESSION_STATE_READY) {
            XrSessionBeginInfo bi = {.type = XR_TYPE_SESSION_BEGIN_INFO,
                                     .primaryViewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO};
            if (XR_FAILED(r = X.BeginSession(V.session, &bi))) return lost("the session does not begin", r), 0;
            __atomic_store_n(&V.running, 1, __ATOMIC_RELEASE);
        } else if (sc.state == XR_SESSION_STATE_STOPPING) {
            __atomic_store_n(&V.running, 0, __ATOMIC_RELEASE);
            X.EndSession(V.session);
        } else if (sc.state == XR_SESSION_STATE_EXITING || sc.state == XR_SESSION_STATE_LOSS_PENDING) {
            __atomic_store_n(&V.running, 0, __ATOMIC_RELEASE);
            return lost("the session was closed from the headset", r), 0;
        }
    }
}


static float screen_wide(void) {
    return SCREEN_WIDE * (float)cfg_int_in("MKW_VR_SCREEN", 40, 250) / 100.f;
}

// The screen stands straight ahead at the height of the eyes when the headset was last recentred (the LOCAL space), and so
// does the HUD's panel in a race
static uint32_t screen_layers(const Screen *s, XrCompositionLayerQuad q[2]) {
    if (!s->sc || !s->shown) return 0;
    float wide = screen_wide();
    for (uint32_t e = 0; e < s->layers; e++)
        q[e] = (XrCompositionLayerQuad){
            .type = XR_TYPE_COMPOSITION_LAYER_QUAD, .space = V.space,
            .layerFlags = s == &V.hud ? XR_COMPOSITION_LAYER_BLEND_TEXTURE_SOURCE_ALPHA_BIT : 0,   // (colours multiplied by it)
            .eyeVisibility = s->layers < 2 ? XR_EYE_VISIBILITY_BOTH : e ? XR_EYE_VISIBILITY_RIGHT : XR_EYE_VISIBILITY_LEFT,
            .subImage = {.swapchain = s->sc, .imageRect = {{0, 0}, {(int32_t)s->w, (int32_t)s->h}}, .imageArrayIndex = e},
            .pose = {.orientation = {0, 0, 0, 1}, .position = {0, 0, -SCREEN_FAR}}, .size = {wide, wide / s->aspect}};
    return s->layers;
}

// Where the head will be when a picture the game starts now is seen: two frames of the game further than the headset's next
static void see_head(XrTime shown) {
    XrViewLocateInfo li = {.type = XR_TYPE_VIEW_LOCATE_INFO,
                           .viewConfigurationType = XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO,
                           .displayTime = shown + 33000000, .space = V.space};
    XrViewState vs = {.type = XR_TYPE_VIEW_STATE};
    XrView v[2] = {{.type = XR_TYPE_VIEW}, {.type = XR_TYPE_VIEW}};
    uint32_t n = 0;
    const XrViewStateFlags both = XR_VIEW_STATE_ORIENTATION_VALID_BIT | XR_VIEW_STATE_POSITION_VALID_BIT;
    if (XR_FAILED(X.LocateViews(V.session, &li, &vs, 2, &n, v)) || n < 2 || (vs.viewStateFlags & both) != both) return;
    float fov[2][4], d2 = 0, w, h;
    Head now = {.pose.rot = {v[0].pose.orientation.x, v[0].pose.orientation.y, v[0].pose.orientation.z, v[0].pose.orientation.w}};
    const float a[3] = {v[0].pose.position.x, v[0].pose.position.y, v[0].pose.position.z};
    const float b[3] = {v[1].pose.position.x, v[1].pose.position.y, v[1].pose.position.z};
    for (int i = 0; i < 3; i++) now.pose.pos[i] = (a[i] + b[i]) / 2, d2 += (a[i] - b[i]) * (a[i] - b[i]);
    for (int e = 0; e < 2; e++)
        fov[e][0] = v[e].fov.angleLeft, fov[e][1] = v[e].fov.angleRight, fov[e][2] = v[e].fov.angleUp, fov[e][3] = v[e].fov.angleDown;
    vr_view_cover(fov, &w, &h);
    now.half_eyes = sqrtf(d2) / 2, now.half_h = h;
    static int said;
    if (!said++)
        rt_log("vr: the eyes are %.1f mm apart and see %.0f x %.0f degrees", sqrtf(d2) * 1000, 114.592f * atanf(w), 114.592f * atanf(h));
    plat_mutex_lock(&V.head_lock);
    V.now = now, V.now.frame = 1, V.half_w = w;
    plat_mutex_unlock(&V.head_lock);
}

int vr_immersive_asked(void) { return !strcmp(cfg_value("MKW_VR"), "immersive"); }

int vr_lines(void) { return V.lines; }

int vr_page_shown(void) {
    int release = !rt_port_version[strspn(rt_port_version, "0123456789.")];   // "0.1.27"; main: "0.1.27-5-g1c15097"
    return !release || strcmp(cfg_value("MKW_VR"), "off") != 0;
}

int vr_immersive(void) { return V.immersive && vr_on(); }

int vr_head_view(int again, float pk[9]) {
    if (!vr_immersive() || !__atomic_load_n(&V.running, __ATOMIC_ACQUIRE)) return 0;
    plat_mutex_lock(&V.head_lock);
    int have = V.now.frame != 0;
    if (have) {
        if (!again || !V.nsent) V.sent[++V.nsent % HEADS] = V.now, V.given[V.nsent % HEADS] = (VrGiven){0};
        unsigned i = V.nsent % HEADS;
        vr_view_packet(&V.sent[i].pose, WORLD_SCALE, pk);
        vr_view_given(&V.given[i], pk);
        V.sent[i].frame = gfx_frame_next();   // (only told in the log: vr_head_drawn)
        V.given[i].at = V.nsent, V.sent_ns = kern_now_ns();
    }
    plat_mutex_unlock(&V.head_lock);
    return have;
}

float vr_head_half_h(void) {
    if (!vr_immersive()) return 0;
    plat_mutex_lock(&V.head_lock);
    float h = V.sent_ns && kern_now_ns() - V.sent_ns < 100000000 ? V.now.half_h : 0;
    plat_mutex_unlock(&V.head_lock);
    return h;
}

float vr_head_drawn(VkImage canvas, uint64_t frame, const float eye[3], const float look[3], float half_h) {
    if (!vr_immersive()) return 0;
    float off;
    plat_mutex_lock(&V.head_lock);
    int i = vr_view_drawn(V.given, HEADS, eye, look, &off);
    Head h = {0};
    if (i >= 0) {
        V.found++, V.renumbered += V.sent[i].frame != frame, V.off = fmaxf(V.off, off);
        h = V.sent[i], h.frame = frame, h.half_h = half_h;
        int to = 0;
        for (int k = 0; k < CANVASES; k++) {
            if (V.drawn[k].canvas == canvas) { to = k; break; }
            if (V.drawn[k].at < V.drawn[to].at) to = k;   // the oldest
        }
        V.drawn[to].canvas = canvas, V.drawn[to].at = V.found, V.drawn[to].h = h;
    } else if (off < INFINITY) V.strange++, V.strange_off = off;
    plat_mutex_unlock(&V.head_lock);
    return h.half_eyes * WORLD_SCALE;
}

int vr_picture_of(VkImage canvas) {
    if (!vr_immersive()) return 0;
    plat_mutex_lock(&V.head_lock);
    V.next.frame = 0;
    for (int k = 0; k < CANVASES; k++)
        if (V.drawn[k].at && V.drawn[k].canvas == canvas) V.next = V.drawn[k].h;
    plat_mutex_unlock(&V.head_lock);
    return V.next.frame != 0;
}

static void log_heads(void) {
    plat_mutex_lock(&V.head_lock);
    uint64_t f = V.found, r = V.renumbered, s = V.strange;
    float off = V.off, so = V.strange_off;
    plat_mutex_unlock(&V.head_lock);
    if (f + s)
        rt_log("vr: %llu scenes drawn from the head's view (%llu presented under another number than simulated, camera at most %.4f "
               "off), %llu from another (the last %.2f off)", (unsigned long long)f, (unsigned long long)r, off, (unsigned long long)s, so);
}

// The picture around the player: each eye's, from where the head was when the game drew it. The headset makes up for the turn since.
static uint32_t around(XrCompositionLayerProjection *pl, XrCompositionLayerProjectionView v[2]) {
    const Screen *s = &V.s;
    const Head *h = &V.at;
    if (!s->sc || !s->shown || !h->frame || s->layers != 2) return 0;
    const float *q = h->pose.rot, ah = atanf(h->half_h), aw = atanf(h->half_h * s->aspect);
    const float x[3] = {1 - 2 * (q[1] * q[1] + q[2] * q[2]), 2 * (q[0] * q[1] + q[3] * q[2]), 2 * (q[0] * q[2] - q[3] * q[1])};
    for (int e = 0; e < 2; e++) {
        float d = e ? h->half_eyes : -h->half_eyes;   // along the head's own right
        v[e] = (XrCompositionLayerProjectionView){
            .type = XR_TYPE_COMPOSITION_LAYER_PROJECTION_VIEW,
            .pose = {.orientation = {q[0], q[1], q[2], q[3]},
                     .position = {h->pose.pos[0] + d * x[0], h->pose.pos[1] + d * x[1], h->pose.pos[2] + d * x[2]}},
            .fov = {.angleLeft = -aw, .angleRight = aw, .angleUp = ah, .angleDown = -ah},
            .subImage = {.swapchain = s->sc, .imageRect = {{0, 0}, {(int32_t)s->w, (int32_t)s->h}}, .imageArrayIndex = (uint32_t)e}};
    }
    *pl = (XrCompositionLayerProjection){.type = XR_TYPE_COMPOSITION_LAYER_PROJECTION, .space = V.space, .viewCount = 2, .views = v};
    return 1;
}

static int frame(void) {
    XrFrameState fs = {.type = XR_TYPE_FRAME_STATE};
    XrResult r = X.WaitFrame(V.session, NULL, &fs);
    if (XR_FAILED(r)) return lost("no more frames from the headset", r), 0;
    // The runtime may use the queue in these calls (XR_KHR_vulkan_enable, "Concurrency")
    vk_queue_lock();
    r = X.BeginFrame(V.session, NULL);
    vk_queue_unlock();
    if (XR_FAILED(r)) return lost("the headset's frame does not begin", r), 0;
    if (V.immersive) see_head(fs.predictedDisplayTime);
    XrCompositionLayerQuad q[2];
    XrCompositionLayerProjection pl;
    XrCompositionLayerProjectionView pv[2];
    plat_mutex_lock(&V.lock);   // over xrEndFrame: the present does not take the swapchain away meanwhile
    const XrCompositionLayerBaseHeader *l[2] = {(void *)&q[0], (void *)&q[1]};
    uint32_t n = fs.shouldRender ? around(&pl, pv) : 0;
    if (n) {
        l[0] = (void *)&pl;
        if (V.hud_on && screen_layers(&V.hud, q)) l[1] = (void *)&q[0], n = 2;
    } else if (fs.shouldRender) n = screen_layers(&V.s, q);
    static VrDark dark;
    if (!vr_view_shows(&dark, !n ? 0 : l[0] == (void *)&pl ? 2 : 1, kern_now_ns())) n = 0;
    XrFrameEndInfo ei = {.type = XR_TYPE_FRAME_END_INFO, .displayTime = fs.predictedDisplayTime,
                         .environmentBlendMode = V.blend, .layerCount = n, .layers = n ? l : NULL};
    vk_queue_lock();
    r = X.EndFrame(V.session, &ei);
    vk_queue_unlock();
    plat_mutex_unlock(&V.lock);
    if (XR_FAILED(r)) return lost("the headset refuses a frame", r), 0;
    if (++V.frames % 3600 == 0) {
        log_heads();
        rt_log("vr: %llu frames shown, %llu pictures of the game, %llu not taken (no image free)", (unsigned long long)V.frames,
               (unsigned long long)__atomic_load_n(&V.pictures, __ATOMIC_RELAXED),
               (unsigned long long)__atomic_load_n(&V.busy, __ATOMIC_RELAXED));
    }
    return 1;
}

static void vr_main(void *arg) {
    (void)arg;
    while (!__atomic_load_n(&V.quit, __ATOMIC_ACQUIRE) && events()) {
        vk_frame_thread();
        if (!V.running) plat_sleep_ms(50);
        else if (!frame()) break;
    }
    __atomic_store_n(&V.running, 0, __ATOMIC_RELEASE);
}

void vr_start(void) {
    VkCtx *c = vk_ctx();
    if (!vr_on() || !c || V.session) return;
    XrGraphicsBindingVulkanKHR gb = {.type = XR_TYPE_GRAPHICS_BINDING_VULKAN_KHR, .instance = c->instance,
                                     .physicalDevice = c->phys, .device = c->device, .queueFamilyIndex = c->gfx_family,
                                     .queueIndex = 0};
    XrSessionCreateInfo ci = {.type = XR_TYPE_SESSION_CREATE_INFO, .next = &gb, .systemId = V.sys};
    vk_queue_lock();
    XrResult r = X.CreateSession(V.inst, &ci, &V.session);
    vk_queue_unlock();
    if (XR_FAILED(r)) { V.session = XR_NULL_HANDLE; lost("the headset gives no session", r); return; }
    XrReferenceSpaceCreateInfo si = {.type = XR_TYPE_REFERENCE_SPACE_CREATE_INFO,
                                     .referenceSpaceType = XR_REFERENCE_SPACE_TYPE_LOCAL,
                                     .poseInReferenceSpace = {.orientation = {0, 0, 0, 1}}};
    if (XR_FAILED(r = X.CreateReferenceSpace(V.session, &si, &V.space))) { lost("no space to put the screen in", r); return; }
    uint32_t n = 0;
    V.blend = XR_ENVIRONMENT_BLEND_MODE_OPAQUE;
    X.EnumerateEnvironmentBlendModes(V.inst, V.sys, XR_VIEW_CONFIGURATION_TYPE_PRIMARY_STEREO, 1, &n, &V.blend);
    V.thread = plat_thread_new(vr_main, NULL, "vr");
    if (!V.thread) lost("no thread for the headset", XR_SUCCESS);
}

// ---------------------------------------------------------------- the picture (the present's thread)

// The window's bytes are sRGB in a UNORM format, and OpenXR reads a UNORM image as linear light: the same bytes go into the
// SRGB format of the same channel order, by a copy that converts nothing.
static VkFormat screen_format(VkFormat window) {
    VkFormat want = window == VK_FORMAT_B8G8R8A8_UNORM || window == VK_FORMAT_B8G8R8A8_SRGB   ? VK_FORMAT_B8G8R8A8_SRGB
                    : window == VK_FORMAT_R8G8B8A8_UNORM || window == VK_FORMAT_R8G8B8A8_SRGB ? VK_FORMAT_R8G8B8A8_SRGB
                                                                                              : VK_FORMAT_UNDEFINED;
    int64_t f[64];
    uint32_t n = 0;
    if (want == VK_FORMAT_UNDEFINED || XR_FAILED(X.EnumerateSwapchainFormats(V.session, 64, &n, f))) return VK_FORMAT_UNDEFINED;
    for (uint32_t i = 0; i < n; i++) if (f[i] == (int64_t)want) return want;
    return VK_FORMAT_UNDEFINED;
}

static void screen_drop(Screen *s) {   // under V.lock
    if (!s->sc) return;
    vk_queue_lock();
    vkQueueWaitIdle(vk_ctx()->gfx_queue);   // the copies into its images
    X.DestroySwapchain(s->sc);
    vk_queue_unlock();
    memset(s, 0, sizeof *s);
}

static int screen_make(Screen *to, VkFormat window, uint32_t w, uint32_t h, uint32_t layers) {
    VkFormat fmt = screen_format(window);
    if (fmt == VK_FORMAT_UNDEFINED) {
        if (!V.refused++) rt_log("vr: the headset takes no picture in the window's format %d: nothing is shown in it", (int)window);
        return 0;
    }
    XrSwapchainCreateInfo ci = {.type = XR_TYPE_SWAPCHAIN_CREATE_INFO,
                                .usageFlags = XR_SWAPCHAIN_USAGE_TRANSFER_DST_BIT | XR_SWAPCHAIN_USAGE_SAMPLED_BIT |
                                              XR_SWAPCHAIN_USAGE_COLOR_ATTACHMENT_BIT,
                                .format = fmt, .sampleCount = 1, .width = w, .height = h, .faceCount = 1, .arraySize = layers,
                                .mipCount = 1};
    Screen s = {.w = w, .h = h, .layers = layers, .window = window};
    XrResult r = X.CreateSwapchain(V.session, &ci, &s.sc);
    if (XR_FAILED(r)) return lost("no images for the picture", r), 0;
    XrSwapchainImageVulkanKHR im[IMAGES];
    for (int i = 0; i < IMAGES; i++) im[i] = (XrSwapchainImageVulkanKHR){.type = XR_TYPE_SWAPCHAIN_IMAGE_VULKAN_KHR};
    r = X.EnumerateSwapchainImages(s.sc, IMAGES, &s.n, (XrSwapchainImageBaseHeader *)im);
    if (XR_FAILED(r) || !s.n) return X.DestroySwapchain(s.sc), lost("the picture's images are not given", r), 0;
    for (uint32_t i = 0; i < s.n; i++) s.img[i] = im[i].image;
    *to = s;
    rt_log("vr: the %s is %ux%u%s, %u images, format %d", to == &V.hud ? "HUD" : "picture", w, h, layers > 1 ? " for each eye" : "",
           s.n, (int)fmt);
    return 1;
}

static int begin(Screen *s, VkFormat window, uint32_t w, uint32_t h, uint32_t layers, float aspect, VrPicture *out) {
    if (!vr_on() || !__atomic_load_n(&V.running, __ATOMIC_ACQUIRE) || !w || !h || !(aspect > 0)) return 0;
    if (!s->sc || s->w != w || s->h != h || s->layers != layers || s->window != window) {
        plat_mutex_lock(&V.lock);
        screen_drop(s);
        int ok = screen_make(s, window, w, h, layers);
        plat_mutex_unlock(&V.lock);
        if (!ok) return 0;
    }
    XrResult r = XR_SUCCESS;
    if (!s->acquired) {
        vk_queue_lock();
        r = X.AcquireSwapchainImage(s->sc, NULL, &s->index);
        vk_queue_unlock();
        if (r == XR_ERROR_CALL_ORDER_INVALID) return __atomic_add_fetch(&V.busy, 1, __ATOMIC_RELAXED), 0;
        if (XR_FAILED(r) || s->index >= s->n) return lost("no image for a picture", r), 0;
        s->acquired = 1;
    }
    // An image still being shown is not waited for: the game's frame would take the headset's rhythm. It stays acquired.
    XrSwapchainImageWaitInfo wi = {.type = XR_TYPE_SWAPCHAIN_IMAGE_WAIT_INFO, .timeout = 1000000};
    r = X.WaitSwapchainImage(s->sc, &wi);
    if (r == XR_TIMEOUT_EXPIRED) return __atomic_add_fetch(&V.busy, 1, __ATOMIC_RELAXED), 0;
    if (XR_FAILED(r)) return lost("an image for a picture never comes", r), 0;
    s->aspect = aspect;
    *out = (VrPicture){.image = s->img[s->index], .w = w, .h = h, .layers = layers};
    return 1;
}

static int release(Screen *s) {   // under V.lock
    vk_queue_lock();
    XrResult r = X.ReleaseSwapchainImage(s->sc, NULL);
    vk_queue_unlock();
    s->acquired = 0;
    if (XR_FAILED(r)) return lost("a picture is not taken", r), 0;
    return s->shown = 1;
}

int vr_picture_begin(VkFormat window, uint32_t w, uint32_t h, uint32_t layers, float aspect, VrPicture *out) {
    return begin(&V.s, window, w, h, layers, aspect, out);
}

void vr_picture_end(void) {
    plat_mutex_lock(&V.lock);   // the image and the head it was drawn for change together
    int ok = release(&V.s);
    V.at = V.next, V.next.frame = 0;
    V.hud_on = V.hud_next, V.hud_next = 0;
    plat_mutex_unlock(&V.lock);
    if (ok) __atomic_add_fetch(&V.pictures, 1, __ATOMIC_RELAXED);
}

int vr_hud_begin(uint32_t w, uint32_t h, float aspect, VrPicture *out) {
    V.hud_next = 1;
    return begin(&V.hud, VK_FORMAT_R8G8B8A8_UNORM, w, h, 1, aspect, out);
}

void vr_hud_end(void) {
    plat_mutex_lock(&V.lock);
    release(&V.hud);
    plat_mutex_unlock(&V.lock);
}

void vr_stop(void) {
    if (!V.inst) return;
    __atomic_store_n(&V.quit, 1, __ATOMIC_RELEASE);
    if (V.thread) plat_thread_join(V.thread), V.thread = NULL;
    __atomic_store_n(&V.on, 0, __ATOMIC_RELEASE);
    plat_mutex_lock(&V.lock);
    screen_drop(&V.s), screen_drop(&V.hud);
    plat_mutex_unlock(&V.lock);
    log_heads();
    rt_log("vr: closed after %llu frames in the headset and %llu pictures of the game (%llu not taken)", (unsigned long long)V.frames,
           (unsigned long long)V.pictures, (unsigned long long)V.busy);
    if (V.session) X.DestroySession(V.session), V.session = XR_NULL_HANDLE;
    X.DestroyInstance(V.inst);
    V.inst = XR_NULL_HANDLE;
    V.opened = V.quit = 0;
}
