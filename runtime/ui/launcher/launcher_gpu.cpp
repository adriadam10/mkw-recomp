// The start screens' GPU check (launcher_gpu.h). The setup takes many minutes and the game's window used to close at
// its first frame with "no usable Vulkan device" in the log only. Debian 11's and Ubuntu 20.04's own Mesa (20.3, 21.2)
// offer Vulkan 1.2 on AMD and Intel (containers of both, 18/11/2026); Mesa's RADV and ANV have 1.3 since 22.0,
// NVIDIA's driver since 510.
#include "ui/launcher/launcher_gpu.h"

#include <stdio.h>
#include <string.h>

#include "ui/menu/settings_tabs.h"

extern "C" {
#include "cfg.h"
#include "ui_text.h"
#include "vk_gpu_check.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

static VkGpuReport g_gpu;
static char g_key[96] = "\x01";   // the GPU settings the report was made with ("\x01": not made yet)

// The GPU settings as pick_device reads them (cfg_get: MKW_GPU_NAME has no settings row).
static void gpu_key(char *out, size_t cap) {
    const char *i = cfg_get("MKW_GPU_INDEX"), *n = cfg_get("MKW_GPU_NAME");
    snprintf(out, cap, "%s|%s", i ? i : "", n ? n : "");
}

// An instance only to list them. No instance at all (no Vulkan driver): a report of no devices.
void launcher_gpu_list(void) {
    gpu_key(g_key, sizeof g_key);
    VkApplicationInfo ai = {};
    ai.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    ai.apiVersion = VK_API_VERSION_1_3;
    VkInstanceCreateInfo ci = {};
    ci.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    ci.pApplicationInfo = &ai;
    VkInstance inst;
    memset(&g_gpu, 0, sizeof g_gpu);
    g_gpu.best = -1;
    if (vkCreateInstance(&ci, nullptr, &inst) == VK_SUCCESS) {
        settings_list_gpus(inst);
        vk_gpu_report(inst, &g_gpu);
        vkDestroyInstance(inst, nullptr);
    }
    if (g_gpu.best >= 0 && g_gpu.gpu[g_gpu.best].type != VK_PHYSICAL_DEVICE_TYPE_CPU)
        rt_log("launcher: the game would run on %s", g_gpu.gpu[g_gpu.best].name);
    else if (g_gpu.best >= 0) rt_log("launcher: only a software renderer can run the game: %s", g_gpu.gpu[g_gpu.best].name);
    else rt_log("launcher: no GPU here can run the game (%d listed)", g_gpu.n);
    for (int i = 0; i < g_gpu.n; i++) {
        const VkGpuInfo &g = g_gpu.gpu[i];
        if (g.why == VK_GPU_OK) continue;
        rt_log("launcher:   %s (Vulkan %u.%u, %s): %s%s", g.name, VK_API_VERSION_MAJOR(g.api), VK_API_VERSION_MINOR(g.api),
               g.driver[0] ? g.driver : "driver unknown",
               g.why == VK_GPU_OLD     ? "Vulkan below 1.3"
               : g.why == VK_GPU_EXT   ? "missing extension "
               : g.why == VK_GPU_QUEUE ? "no graphics and compute queue"
                                       : "not the one MKW_GPU_INDEX or MKW_GPU_NAME names",
               g.why == VK_GPU_EXT ? g.ext : "");
    }
}

bool launcher_gpu_bad(void) {
    char key[sizeof g_key];
    gpu_key(key, sizeof key);
    if (strcmp(key, g_key)) launcher_gpu_list();
    return g_gpu.best < 0 || g_gpu.gpu[g_gpu.best].type == VK_PHYSICAL_DEVICE_TYPE_CPU;
}

GpuNotice launcher_gpu_notice(void) {
    const VkGpuReport &r = g_gpu;
    GpuNotice out;
    out.title = menu_text(UI_LAUNCH_GPU_NONE);
    if (!r.n) out.no_driver = menu_text(UI_LAUNCH_GPU_NO_DRIVER);
    bool driver = !r.n || r.best >= 0;   // what to install: a driver's fault, not only the GPU setting's
    for (int i = 0; i < r.n; i++) {
        const VkGpuInfo &g = r.gpu[i];
        char line[600], have[VK_MAX_DRIVER_NAME_SIZE + VK_MAX_DRIVER_INFO_SIZE + 48];
        snprintf(have, sizeof have, "Vulkan %u.%u%s%s", VK_API_VERSION_MAJOR(g.api), VK_API_VERSION_MINOR(g.api),
                 g.driver[0] ? ", " : "", g.driver);
        if (i == r.best) snprintf(line, sizeof line, menu_text(UI_LAUNCH_GPU_SOFTWARE), g.name);
        else if (g.why == VK_GPU_OLD) snprintf(line, sizeof line, menu_text(UI_LAUNCH_GPU_OLD), g.name, have);
        else if (g.why == VK_GPU_EXT) snprintf(line, sizeof line, menu_text(UI_LAUNCH_GPU_EXT), g.name, have, g.ext);
        else if (g.why == VK_GPU_QUEUE) snprintf(line, sizeof line, menu_text(UI_LAUNCH_GPU_QUEUE), g.name);
        else if (g.why == VK_GPU_SKIPPED) snprintf(line, sizeof line, menu_text(UI_LAUNCH_GPU_SKIPPED), g.name);
        else continue;   // a usable one other than best: not the case launcher_gpu_bad shows
        driver |= g.why == VK_GPU_OLD || g.why == VK_GPU_EXT;
        out.cards.push_back(line);
    }
#ifdef _WIN32
    if (driver) out.help = menu_text(UI_LAUNCH_GPU_HELP_WIN);
#else
    if (driver) out.help = menu_text(UI_LAUNCH_GPU_HELP);
#endif
    return out;
}
