// GPU time per submission part (MKW_TRACE=perf), for vk_sync.c: split out of it, which had grown past 600 lines.
#include <stdlib.h>
#include <string.h>

#include "gfx.h"
#include "vk.h"
#include "vk_sync_ts.h"
#include "platform/platform.h"

// Each submission part (vk_sync_split) writes a timestamp when it starts and when it
// ends, into a ring of query pairs. The completion thread reads a pair once the part's value is reached and adds the
// part's interval to the busy time, counting overlap with the previous part once. Off (one log line) when the queue
// family has no timestamp bits or the period is 0. Upload batches (vk_memory.c) are not timed.
#define TS_PAIRS 1024
static VkQueryPool ts_pool;
static int ts_state;                       // 0 not set up, 1 on, -1 off
static double ts_period;                   // ns per tick
static uint64_t ts_mask;                   // valid bits of a timestamp
static uint32_t ts_next;                   // submitting thread (sub_lock): next pair
static volatile uint8_t ts_busy[TS_PAIRS]; // written until the completion thread read the pair
static uint64_t ts_fence[TS_PAIRS];        // the value that covers a closed pair
static int ts_cur = -1;                    // the pair of the part being recorded, -1 untimed
static uint64_t ts_last_end;               // completion thread: end of the latest part read (ticks)
static volatile int64_t ts_busy_ns, ts_parts, ts_missed;

uint32_t vk_ts_bits(void) {
    const VkCtx *c = vk_ctx();
    uint32_t nq = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(c->phys, &nq, NULL);
    VkQueueFamilyProperties *qp = calloc(nq ? nq : 1, sizeof *qp);
    if (!qp) return 0;
    vkGetPhysicalDeviceQueueFamilyProperties(c->phys, &nq, qp);
    uint32_t bits = c->gfx_family < nq ? qp[c->gfx_family].timestampValidBits : 0;
    free(qp);
    return bits;
}

// On the first submission that wants timing (perf_gpu_timing: MKW_TRACE=perf or the full performance overlay).
static void ts_setup(VkCtx *c) {
    ts_state = -1;
    uint32_t bits = vk_ts_bits();
    float period = c->props.limits.timestampPeriod;
    if (!bits || period <= 0) {
        rt_log("vk: no GPU timestamps on this queue (valid bits %u, period %.3f ns): the perf line shows no GPU time", bits, period);
        return;
    }
    VkQueryPoolCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, .queryType = VK_QUERY_TYPE_TIMESTAMP,
                                .queryCount = 2 * TS_PAIRS};
    VkResult r = vkCreateQueryPool(c->device, &qi, NULL, &ts_pool);
    if (r != VK_SUCCESS) {
        rt_log("vk: timestamp query pool failed (%d): the perf line shows no GPU time", (int)r);
        return;
    }
    ts_period = period;
    ts_mask = bits >= 64 ? ~0ull : (1ull << bits) - 1;
    ts_state = 1;
}

// ---- where the GPU gets to one of the game's timestamp reports (MKW_REPORT_GPU_BUSY, vk_exec_xfer.c)
//
// A mark is a timestamp of its own in the command buffer, at the report. At the fence, vk_ts_after gives how long the GPU
// was at work between it and the end of that fence's parts. Time with nothing to do, waiting for the next part to be
// recorded, is not in it: the console records nothing meanwhile, and the game would take it for a GPU over its time.
#define MARKS 1024   // reports in flight: a race makes some 45 a frame
static VkQueryPool mark_pool;
static int mark_state;   // 0 not set up, 1 on, -1 off
static volatile uint8_t mark_busy[MARKS];
static uint32_t mark_next;

int vk_ts_reports(void) {
    static int on = -1;
    if (on < 0) {
        on = rt_knob("REPORT_GPU_BUSY", "0");
        if (on) rt_log("vk: the game's timestamps tell how long the GPU worked between them (MKW_REPORT_GPU_BUSY)");
    }
    return on;
}

static int timing(void) { return perf_gpu_timing() || vk_ts_reports(); }

static int mark_setup(void) {
    VkCtx *c = vk_ctx();
    VkPhysicalDeviceVulkan12Features f12 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
    VkPhysicalDeviceFeatures2 f2 = {.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, .pNext = &f12};
    vkGetPhysicalDeviceFeatures2(c->phys, &f2);
    VkQueryPoolCreateInfo qi = {.sType = VK_STRUCTURE_TYPE_QUERY_POOL_CREATE_INFO, .queryType = VK_QUERY_TYPE_TIMESTAMP,
                                .queryCount = MARKS};
    mark_state = -1;
    if (!f12.hostQueryReset || vkCreateQueryPool(c->device, &qi, NULL, &mark_pool) != VK_SUCCESS) {
        rt_log("vk: the game's timestamps keep the submit's distances: no queries for them");
        return 0;
    }
    vkResetQueryPool(c->device, mark_pool, 0, MARKS);
    return mark_state = 1;
}

// While recording, one caller at a time (report_counter's lock). -1: not marked.
int vk_ts_mark(VkCommandBuffer cb) {
    if (!RT_KNOB_ON(vk_ts_reports()) || ts_state != 1 || mark_state < 0 || (!mark_state && !mark_setup())) return -1;
    uint32_t m = mark_next % MARKS;
    if (__atomic_load_n(&mark_busy[m], __ATOMIC_ACQUIRE)) return -1;
    mark_next++, mark_busy[m] = 1;
    vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, mark_pool, m);
    return (int)m;
}

typedef struct { uint64_t s, e; } Busy;
static int by_start(const void *a, const void *b) {
    uint64_t x = ((const Busy *)a)->s, y = ((const Busy *)b)->s;
    return x < y ? -1 : x > y;
}

// The ticks of the n intervals after from, each once however many cover it. Sorts them.
static uint64_t busy_after(Busy *b, int n, uint64_t from) {
    uint64_t sum = 0;
    qsort(b, (size_t)n, sizeof *b, by_start);
    for (int i = 0; i < n; i++) {
        uint64_t s = b[i].s > from ? b[i].s : from;
        if (b[i].e > s) sum += b[i].e - s, from = b[i].e;
    }
    return sum;
}

// Completion thread, at fence: ns of GPU work from the mark to the end of its parts done by now (a tail after the
// fence's cut is not), -1 unknown. The mark is free again. The parts' own reads come later (vk_sync.c run_due: the
// game's callbacks first), so the pairs are still theirs.
int64_t vk_ts_after(int mark, uint64_t fence) {
    if (mark < 0) return -1;
    VkDevice dev = vk_ctx()->device;
    uint64_t at[2] = {0};
    VkQueryResultFlags fl = VK_QUERY_RESULT_64_BIT | VK_QUERY_RESULT_WITH_AVAILABILITY_BIT;
    vkGetQueryPoolResults(dev, mark_pool, (uint32_t)mark, 1, sizeof at, at, sizeof at, fl);
    vkResetQueryPool(dev, mark_pool, (uint32_t)mark, 1);
    __atomic_store_n(&mark_busy[mark], 0, __ATOMIC_RELEASE);
    if (!at[1]) return -1;
    static Busy b[TS_PAIRS];   // of fence `of`, kept for its other reports
    static uint64_t of;
    static int n;
    if (of != fence) n = 0;
    for (uint32_t p = 0; p < TS_PAIRS && of != fence; p++) {
        uint64_t v[4] = {0};
        if (__atomic_load_n(&ts_fence[p], __ATOMIC_ACQUIRE) != fence || !ts_busy[p]) continue;
        vkGetQueryPoolResults(dev, ts_pool, 2 * p, 2, sizeof v, v, 2 * sizeof v[0], fl);
        if (v[1] && v[3] && (v[2] & ts_mask) >= (v[0] & ts_mask)) b[n++] = (Busy){v[0] & ts_mask, v[2] & ts_mask};
    }
    of = fence;
    return n ? (int64_t)((double)busy_after(b, n, at[0] & ts_mask) * ts_period) : -1;
}

typedef struct { uint32_t pair; uint64_t fence; } TsRead;

// Completion thread: the ticks of [s, e] that no earlier pair counted. The pairs come in submission order but for a
// part's prologue (the copies into the VRAM mirrors): it runs before its part and its pair is read after it, so its
// time lies before the interval counted last. Clipped at ts_last_end only, it counted as an idle GPU.
static uint64_t ts_uncounted(uint64_t s, uint64_t e) {
    static uint64_t prev_end, last_start;   // where the counted time ended before the last interval, and its start
    if (e > ts_last_end) {
        uint64_t from = s > ts_last_end ? s : ts_last_end;
        prev_end = ts_last_end, last_start = from, ts_last_end = e;
        return e - from;
    }
    uint64_t from = s > prev_end ? s : prev_end, to = e < last_start ? e : last_start;
    if (to <= from) return 0;
    last_start = from;
    return to - from;
}

static void ts_read_cb(void *arg) {   // completion thread, in submission order
    TsRead *t = arg;
    VkCtx *c = vk_ctx();
    uint64_t v[2];
    if (vkGetQueryPoolResults(c->device, ts_pool, 2 * t->pair, 2, sizeof v, v, sizeof v[0], VK_QUERY_RESULT_64_BIT) == VK_SUCCESS) {
        uint64_t s = v[0] & ts_mask, e = v[1] & ts_mask;
        if (e >= s) {
            int64_t ns = (int64_t)((double)ts_uncounted(s, e) * ts_period);
            if (ns > 0) {
                plat_add64(&ts_busy_ns, ns);
                perf_gpu_busy((uint64_t)ns);
            }
            vk_tl_gpu(t->fence, s, e);
            plat_inc64(&ts_parts);
        } else plat_inc64(&ts_missed);   // the counter wrapped
    } else plat_inc64(&ts_missed);
    __atomic_store_n(&ts_busy[t->pair], 0, __ATOMIC_RELEASE);
    free(t);
}

// At the start of a command buffer (sub_lock held): the pair it times, -1 untimed.
int vk_ts_open(VkCommandBuffer cb) {
    if (ts_state != 1 || !timing()) {
        if (ts_state || !timing()) return -1;
        ts_setup(vk_ctx());   // the overlay turned full: timestamps from now on
        if (ts_state != 1) return -1;
    }
    uint32_t p = ts_next % TS_PAIRS;
    if (__atomic_load_n(&ts_busy[p], __ATOMIC_ACQUIRE)) { plat_inc64(&ts_missed); return -1; }
    ts_next++;
    ts_busy[p] = 1;
    __atomic_store_n(&ts_fence[p], 0, __ATOMIC_RELAXED);
    vkCmdResetQueryPool(cb, ts_pool, 2 * p, 2);
    vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, ts_pool, 2 * p);
    return (int)p;
}

// At its end, before vkEndCommandBuffer; fence: the value whose completion covers it.
void vk_ts_close(VkCommandBuffer cb, int pair, uint64_t fence) {
    if (pair < 0) return;
    vkCmdWriteTimestamp(cb, VK_PIPELINE_STAGE_BOTTOM_OF_PIPE_BIT, ts_pool, 2 * (uint32_t)pair + 1);
    TsRead *t = malloc(sizeof *t);
    if (!t) rt_fatal("vk: out of memory");
    t->pair = (uint32_t)pair, t->fence = fence;
    __atomic_store_n(&ts_fence[pair], fence, __ATOMIC_RELEASE);
    vk_completion_add(fence, ts_read_cb, t);
}

// The pair of the part being recorded.
void vk_ts_begin(VkCommandBuffer cb) { ts_cur = vk_ts_open(cb); }

void vk_ts_end(VkCommandBuffer cb, uint64_t fence) {
    vk_ts_close(cb, ts_cur, fence);
    ts_cur = -1;
}

int vk_ts_pending(void) { return ts_cur >= 0; }

// An empty submission records no command buffer: its pair is never written.
void vk_ts_drop(void) {
    if (ts_cur < 0) return;
    __atomic_store_n(&ts_busy[ts_cur], 0, __ATOMIC_RELEASE);
    ts_cur = -1;
}

static void gpu_stats(PerfGpu *g) {
    g->have_gpu = ts_state == 1;
    g->gpu_ns = (uint64_t)plat_xchg64(&ts_busy_ns, 0);
    g->gpu_parts = (uint64_t)plat_xchg64(&ts_parts, 0);
    g->gpu_missed = (uint64_t)plat_xchg64(&ts_missed, 0);
    g->have_vram = vk_mem_vram(&g->vram_used, &g->vram_budget, &g->vram_exact);
}

static uint64_t gpu_memory(void) {
    VkCtx *c = vk_ctx();
    VmaBudget b[VK_MAX_MEMORY_HEAPS];
    uint64_t n = 0;
    if (!c) return 0;
    vmaGetHeapBudgets(c->vma, b);
    for (uint32_t h = 0; h < c->mem_props.memoryHeapCount && h < VK_MAX_MEMORY_HEAPS; h++) n += b[h].statistics.blockBytes;
    return n;
}

void vk_ts_start(VkCtx *c) {
    if (!ts_state && timing()) ts_setup(c);
    perf_gpu_stats = gpu_stats, gpu_memory_bytes = gpu_memory;
}

void vk_ts_shutdown(VkCtx *c) {
    perf_gpu_stats = NULL, gpu_memory_bytes = NULL;
    if (c && ts_pool) vkDestroyQueryPool(c->device, ts_pool, NULL);
    if (c && mark_pool) vkDestroyQueryPool(c->device, mark_pool, NULL);
    ts_pool = mark_pool = VK_NULL_HANDLE;
    mark_state = 0;
    memset((void *)mark_busy, 0, sizeof mark_busy);
    ts_state = 0;
    ts_last_end = 0;
    memset((void *)ts_busy, 0, sizeof ts_busy);
}
