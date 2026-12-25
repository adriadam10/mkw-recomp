// A queue submission the driver refuses for lack of memory is made again instead of ending the game (#437 #878 #1269:
// "submit failed (-2)" on 6-8 GB AMD cards and an integrated GPU). Vulkan leaves the command buffers and semaphores of a
// submission refused that way as they were (vkQueueSubmit2, VK_ERROR_OUT_OF_DEVICE_MEMORY), and the work already on the
// GPU gives memory back as it ends.
#include <vulkan/vulkan.h>

#include "host.h"
#include "platform/platform.h"
#include "vk.h"

#define SUBMIT_RETRY_MS 5000   // as the wait for commit on Windows (win32_mem.c)

int vk_submit_again(VkResult r, int *ms) {
    static int32_t said;
    if (r != VK_ERROR_OUT_OF_DEVICE_MEMORY && r != VK_ERROR_OUT_OF_HOST_MEMORY) {
        if (*ms && r == VK_SUCCESS && plat_inc32(&said) <= 16)
            rt_log("vk: the driver had no memory for a submission for %d ms, then took it", *ms);
        return 0;
    }
    if (*ms >= SUBMIT_RETRY_MS) return 0;
    plat_sleep_ms(20);
    *ms += 20;
    return 1;
}
