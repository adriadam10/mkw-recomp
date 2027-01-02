// Whether a GPU here can run the game (launcher_gpu.cpp over vk_gpu_check.h), for both start screens: the devices are
// listed once at start and again when the GPU settings change, and when none will do, the words that say why. The UI
// thread only.
#pragma once
#include <string>
#include <vector>

// Lists the Vulkan devices, also for the Screen tab's GPU row (settings_list_gpus), and logs which one the game would
// take and why each of the others cannot.
void launcher_gpu_list(void);
// The GPU the game would use cannot run it: none at all, or only a CPU renderer. Lists them again when the GPU
// settings (MKW_GPU_INDEX, MKW_GPU_NAME) changed since.
bool launcher_gpu_bad(void);

struct GpuNotice {
    std::string title;                // no graphics card here can run the game
    std::string no_driver;            // no Vulkan driver was found; empty when there is one
    std::vector<std::string> cards;   // each device and why it will not do
    std::string help;                 // what to install; empty when only the GPU setting is at fault
};
GpuNotice launcher_gpu_notice(void);   // of the last list
