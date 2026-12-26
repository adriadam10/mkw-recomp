// MKW_ADDR_REPORT=1 (off by default): which object a device fault's address belongs to.
//
// Why: a player's lost device names the address and nothing of what was there (#1215, GTX 1070: "write invalid at
// 0xeb07db000"), so a buffer freed while a submission still used it, a sparse page with no memory and an address
// computed wrong all read the same. With VK_EXT_device_address_binding_report the driver tells each bind and unbind of
// an object's GPU range through a debug messenger; the newest AB_N stay in a ring and the fault report looks there.
// Off by default: on AMD's Windows driver the feature itself made recording a submission 3-4 times slower after some
// minutes (totk-pc-recomp, TOTK_ADDR_REPORT).
//
// The ring and the search are from totk-pc-recomp's vk_device.c (MIT, a08476d).
#include <stdio.h>
#include <stdlib.h>

#include "cfg.h"
#include "host.h"
#include "vk.h"

#define AB_N (1u << 15)
#define AB_MASK 0xffffffffffffull   // 48 bits: RADV binds at sign-extended addresses (0xffff8001...), a fault may name it either way
typedef struct { uint64_t seq, base, size, handle, issued, done; int32_t type; uint32_t flags, unbind; } AbEvent;
static AbEvent *ab_ring;
static uint64_t ab_head;
static VkDebugUtilsMessengerEXT messenger;

int vk_addr_report_wanted(void) {
    const char *e = cfg_get("MKW_ADDR_REPORT");
    return e && *e && atoi(e) != 0;
}

// From any thread, without a lock: one atomic add takes the event's slot, seq says when it is whole.
static void ab_record(uint64_t base, uint64_t size, uint64_t handle, int32_t type, uint32_t flags, int unbind,
                      uint64_t issued, uint64_t done) {
    if (!ab_ring) return;
    uint64_t i = __atomic_fetch_add(&ab_head, 1, __ATOMIC_RELAXED);
    AbEvent *e = &ab_ring[i & (AB_N - 1)];
    __atomic_store_n(&e->seq, 0, __ATOMIC_RELAXED);
    e->base = base & AB_MASK, e->size = size, e->handle = handle, e->type = type, e->flags = flags, e->unbind = unbind != 0;
    e->issued = issued, e->done = done;
    __atomic_store_n(&e->seq, i + 1, __ATOMIC_RELEASE);
}

static VKAPI_ATTR VkBool32 VKAPI_CALL binding_cb(VkDebugUtilsMessageSeverityFlagBitsEXT sev, VkDebugUtilsMessageTypeFlagsEXT type,
                                                 const VkDebugUtilsMessengerCallbackDataEXT *d, void *user) {
    (void)sev, (void)type, (void)user;
    for (const VkBaseInStructure *p = d->pNext; p; p = p->pNext) {
        if (p->sType != VK_STRUCTURE_TYPE_DEVICE_ADDRESS_BINDING_CALLBACK_DATA_EXT) continue;
        const VkDeviceAddressBindingCallbackDataEXT *b = (const void *)p;
        // Said once, so a log tells a driver that offers the report and sends nothing from an address with no object
        static int said;
        if (!__atomic_exchange_n(&said, 1, __ATOMIC_RELAXED))
            rt_log("vk: first GPU address event: [%#llx, +%#llx]", (unsigned long long)b->baseAddress, (unsigned long long)b->size);
        ab_record(b->baseAddress, b->size, d->objectCount ? d->pObjects[0].objectHandle : 0,
                  d->objectCount ? (int32_t)d->pObjects[0].objectType : 0, b->flags,
                  b->bindingType == VK_DEVICE_ADDRESS_BINDING_TYPE_UNBIND_EXT, vk_sync_issued(), vk_sync_fence_done());
    }
    return VK_FALSE;
}

static const char *ab_type_name(int32_t t, char *buf, size_t n) {
    switch (t) {
    case VK_OBJECT_TYPE_IMAGE: return "image";
    case VK_OBJECT_TYPE_BUFFER: return "buffer";
    case VK_OBJECT_TYPE_DEVICE_MEMORY: return "memory";
    default: snprintf(buf, n, "object type %d", (int)t); return buf;
    }
}

// Newest first, the events whose range meets the page (precision) of a fault's address: "unbound" on top is memory
// given back before the fault; none at all is an address no object of the last events had.
void vk_addr_report_fault(uint64_t addr, uint64_t precision) {
    if (!ab_ring) return;
    addr &= AB_MASK;
    uint64_t lo = precision > 1 ? addr & ~(precision - 1) : addr, hi = lo + (precision > 1 ? precision : 1);
    uint64_t head = __atomic_load_n(&ab_head, __ATOMIC_ACQUIRE), n = head < AB_N ? head : AB_N;
    int found = 0;
    for (uint64_t k = 1; k <= n && found < 8; k++) {
        const AbEvent *e = &ab_ring[(head - k) & (AB_N - 1)];
        if (__atomic_load_n(&e->seq, __ATOMIC_ACQUIRE) != head - k + 1) continue;   // being written over
        if (e->base >= hi || e->base + e->size <= lo) continue;
        found++;
        char tn[32];
        rt_log("vk: fault address %#llx: %s%s %#llx [%#llx, +%#llx] %s %llu address events before the report, with fence "
               "%llu issued and %llu done", (unsigned long long)addr,
               e->flags & VK_DEVICE_ADDRESS_BINDING_INTERNAL_OBJECT_BIT_EXT ? "the driver's own " : "",
               ab_type_name(e->type, tn, sizeof tn), (unsigned long long)e->handle, (unsigned long long)e->base,
               (unsigned long long)e->size, e->unbind ? "unbound" : "bound", (unsigned long long)k,
               (unsigned long long)e->issued, (unsigned long long)e->done);
    }
    if (!found) rt_log("vk: fault address %#llx: no object bound or unbound there in the last %llu address events",
                       (unsigned long long)addr, (unsigned long long)n);
}

// Before vkCreateDevice, so the device's own objects are told too. on: the device has the feature.
void vk_addr_report_start(VkInstance instance, int on) {
    if (!vk_addr_report_wanted()) return;
    PFN_vkCreateDebugUtilsMessengerEXT f =
        on ? (PFN_vkCreateDebugUtilsMessengerEXT)vkGetInstanceProcAddr(instance, "vkCreateDebugUtilsMessengerEXT") : NULL;
    VkDebugUtilsMessengerCreateInfoEXT mi = {
        .sType = VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT,
        .messageSeverity = VK_DEBUG_UTILS_MESSAGE_SEVERITY_INFO_BIT_EXT,
        .messageType = VK_DEBUG_UTILS_MESSAGE_TYPE_DEVICE_ADDRESS_BINDING_BIT_EXT,
        .pfnUserCallback = binding_cb};
    if (f && !ab_ring) ab_ring = calloc(AB_N, sizeof *ab_ring);
    int ok = f && ab_ring && f(instance, &mi, NULL, &messenger) == VK_SUCCESS;
    rt_log("vk: GPU addresses %s", ok ? "recorded for a device fault's report (MKW_ADDR_REPORT)"
                                      : "not recorded: no VK_EXT_device_address_binding_report here (MKW_ADDR_REPORT)");
}

void vk_addr_report_stop(VkInstance instance) {
    PFN_vkDestroyDebugUtilsMessengerEXT f =
        messenger ? (PFN_vkDestroyDebugUtilsMessengerEXT)vkGetInstanceProcAddr(instance, "vkDestroyDebugUtilsMessengerEXT") : NULL;
    if (f) f(instance, messenger, NULL);
    messenger = VK_NULL_HANDLE;
}
