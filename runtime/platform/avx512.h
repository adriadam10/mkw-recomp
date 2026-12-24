// AVX-512 versions of the runtime's loops over data, picked at run time: the build stays x86-64-v3 (AVX2) and a CPU
// without AVX-512 never reaches them. Each gives the bytes of the loop it stands in for (tests/runtime/platform/
// test_avx512.py).
//
// Which loops: the ones a race's profile showed and that were faster alone (Ryzen 9 9950X3D, 21/12/2026): equal blocks
// of 24-4096 bytes in the draw path (ucrtbase's memcmp 2.0-51 ns, 1.2-24 ns here), block-linear texture rows (1.4-1.5
// times as fast) and the masks of the GPU's write-back (1.6 times). Tried and left out: large copies (memory speed
// either way) and the lifted game code built for x86-64-v4 (1.76-1.89 samples a frame against 1.80-1.82: its hot code
// follows pointers, 5 % of its samples are on vector instructions, and kern_ap_stub would have to save ZMM and mask
// registers).
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#if defined(__x86_64__) && defined(__AVX2__)
#include <immintrin.h>

extern int rt_avx512;       // 1: use them. 0 until avx512_init, and always on a CPU or OS without them
void avx512_init(void);     // after the settings are readable (MKW_AVX512)
void avx512_frame(void);    // once a frame: MKW_AVX512=ab follows the A/B blocks

// VBMI2 is asked for beyond what the loops use: it leaves out Skylake-X and Cascade Lake, which lower their clock for
// 512-bit instructions, and keeps Ice Lake, Zen 4 and newer (avx512.c).
#define AVX512_FN __attribute__((target("avx512f,avx512bw,avx512dq,avx512vl,bmi2")))

// Bit i set: a[i] != b[i], for 64 bytes.
AVX512_FN static inline uint64_t avx512_ne64(const uint8_t *a, const uint8_t *b) {
    return _mm512_cmpneq_epi8_mask(_mm512_loadu_si512(a), _mm512_loadu_si512(b));
}

// 1 when the n bytes at pa and pb are equal. The tail is read under a mask: no byte past the end is touched.
AVX512_FN static inline int avx512_same(const void *pa, const void *pb, size_t n) {
    const uint8_t *a = (const uint8_t *)pa, *b = (const uint8_t *)pb;
    for (; n > 64; a += 64, b += 64, n -= 64)
        if (_mm512_cmpneq_epi8_mask(_mm512_loadu_si512(a), _mm512_loadu_si512(b))) return 0;
    __mmask64 k = _bzhi_u64(~0ull, (unsigned)n);
    return !_mm512_mask_cmpneq_epi8_mask(k, _mm512_maskz_loadu_epi8(k, a), _mm512_maskz_loadu_epi8(k, b));
}

// Four rows of `gobs` whole GOB columns between block-linear storage and rows (tex_deswizzle.c). bl: row y of the
// first column, y a multiple of 4; block: from one column to the next. In half a GOB the 64-byte lines at 0, 64, 256
// and 320 each hold one 16-byte segment of the four rows, so four rows are a 4x4 transpose of 128-bit lanes, which is
// its own inverse.
AVX512_FN static inline __attribute__((always_inline)) void avx512_bl4_way(uint8_t *bl, uint8_t *lin, size_t pitch,
                                                                           uint64_t block, uint32_t gobs, int to_linear) {
    for (uint32_t x = 0; x < gobs; x++, bl += block, lin += 64) {
        uint8_t *g[4] = {bl, bl + 64, bl + 256, bl + 320}, *r[4] = {lin, lin + pitch, lin + 2 * pitch, lin + 3 * pitch};
        uint8_t **s = to_linear ? g : r, **d = to_linear ? r : g;
        __m512i a = _mm512_loadu_si512(s[0]), b = _mm512_loadu_si512(s[1]);
        __m512i c = _mm512_loadu_si512(s[2]), e = _mm512_loadu_si512(s[3]);
        __m512i ab0 = _mm512_shuffle_i64x2(a, b, 0x44), ab1 = _mm512_shuffle_i64x2(a, b, 0xee);
        __m512i ce0 = _mm512_shuffle_i64x2(c, e, 0x44), ce1 = _mm512_shuffle_i64x2(c, e, 0xee);
        _mm512_storeu_si512(d[0], _mm512_shuffle_i64x2(ab0, ce0, 0x88));
        _mm512_storeu_si512(d[1], _mm512_shuffle_i64x2(ab0, ce0, 0xdd));
        _mm512_storeu_si512(d[2], _mm512_shuffle_i64x2(ab1, ce1, 0x88));
        _mm512_storeu_si512(d[3], _mm512_shuffle_i64x2(ab1, ce1, 0xdd));
    }
}

AVX512_FN static inline void avx512_bl4(uint8_t *bl, uint8_t *lin, size_t pitch, uint64_t block, uint32_t gobs,
                                        int to_linear) {
    if (to_linear) avx512_bl4_way(bl, lin, pitch, block, gobs, 1);   // a loop per way: no choice at each column
    else avx512_bl4_way(bl, lin, pitch, block, gobs, 0);
}
#else   // AArch64, and the -noavx2 package, which must hold no AVX instruction (release.yml): never reached
enum { rt_avx512 = 0 };
#define AVX512_FN
static inline void avx512_init(void) {}
static inline void avx512_frame(void) {}
static inline uint64_t avx512_ne64(const uint8_t *a, const uint8_t *b) { return (void)a, (void)b, 0; }
static inline int avx512_same(const void *a, const void *b, size_t n) { return !memcmp(a, b, n); }
static inline void avx512_bl4(uint8_t *bl, uint8_t *lin, size_t pitch, uint64_t block, uint32_t gobs, int to_linear) {
    (void)bl, (void)lin, (void)pitch, (void)block, (void)gobs, (void)to_linear;
}
#endif

// !memcmp(a, b, n).
static inline int mem_same(const void *a, const void *b, size_t n) {
    return rt_avx512 ? avx512_same(a, b, n) : !memcmp(a, b, n);
}
