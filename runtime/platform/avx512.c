// Whether the AVX-512 loops of avx512.h run (MKW_AVX512: 1 by default, 0 never, "ab" and "ba" by the A/B blocks).
#include "avx512.h"

#if defined(__x86_64__) && defined(__AVX2__)
#include "host.h"

int rt_avx512;
static int mode;   // rt_knob's, 0 when the CPU or the OS lacks what they need

void avx512_init(void) {
    __builtin_cpu_init();   // its AVX-512 bits are only set when the OS saves the ZMM and mask registers (XCR0)
    int have = __builtin_cpu_supports("avx512f") && __builtin_cpu_supports("avx512bw") &&
               __builtin_cpu_supports("avx512dq") && __builtin_cpu_supports("avx512vl") &&
               __builtin_cpu_supports("bmi2");
    int fast = have && __builtin_cpu_supports("avx512vbmi2");   // not a CPU that slows down for them (avx512.h)
    int want = rt_knob("AVX512", "1");
    mode = fast ? want : 0;
    rt_avx512 = mode == 1;
    rt_log("cpu: AVX-512 loops %s (MKW_AVX512)",
           !have ? "off: this CPU or OS has no AVX-512, AVX2 is used"
           : !fast ? "off: this CPU lowers its clock for AVX-512, AVX2 is used"
           : !want ? "off, AVX2 is used"
           : mode == 1 ? "on" : "in the A/B blocks");
}

void avx512_frame(void) {
    if (mode > 1) __atomic_store_n(&rt_avx512, RT_KNOB_ON(mode), __ATOMIC_RELAXED);
}
#endif
