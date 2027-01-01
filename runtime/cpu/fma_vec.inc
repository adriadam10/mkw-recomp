// The game code's single-precision fused multiply-add for a build without FMA3 (x86-64-v2, the -noavx2 packages),
// four lanes or one in SSE. tools/prepare/gamecode.py and tools/build/build.py put it before simd.h (-include)
// in such a build only. Not a .h: RT_GAME_ID takes every header of this folder, and a change here must not make the
// other builds compile the game again (tools/build/build.py game_id adds this file's bytes for a v2 build).
//
// Without it clang turns each lane of __builtin_elementwise_fma into a call of fma.c's fmaf, which reads MXCSR and
// branches. This is that fmaf (musl's, MIT: see fma.c) without branches: the product of two floats is exact as a
// double; the sum is rounded to odd there, and the conversion to float then rounds the exact value once, in the mode
// MXCSR asks for. musl only takes that step where the double's rounding could matter; here every inexact sum does.
// FTZ and DAZ need no code: a denormal float reads as zero in the conversion to double and a tiny result is flushed in
// the one back, as the instruction does, and nothing in between is denormal (2^-298 at least).
// Double precision stays with fma.c: the game hardly uses it. That a CPU without FMA3 gains by doing this inline was
// DKB Recomp's finding (5fc6467f, GPL-3.0: the idea only).
#pragma once
#if defined(__x86_64__) && !defined(__FMA__)
#include <immintrin.h>   // before the macro: its FMA3 intrinsics use the builtin on their own types
#include <stdint.h>

double fma(double, double, double);

#define FMA_VEC static inline __attribute__((overloadable, always_inline))

// Two lanes: p = x*y exact, z the addend, both as doubles. The sum rounded to odd.
static inline __attribute__((always_inline)) __m128d fma_vec_odd(__m128d p, __m128d z) {
    __m128d r = _mm_add_pd(p, z);
    // The operand of the larger magnitude first, so that first - r is exact: as r's sign says which one that is, p when
    // r >= 0 and p >= z or r < 0 and p < z, else z.
    __m128d neg = _mm_castsi128_pd(_mm_shuffle_epi32(_mm_srai_epi32(_mm_castpd_si128(r), 31), 0xf5));
    __m128d swap = _mm_andnot_pd(_mm_xor_pd(neg, _mm_cmpnlt_pd(p, z)), _mm_xor_pd(p, z));
    __m128d first = _mm_xor_pd(p, swap), second = _mm_xor_pd(z, swap);
    __m128d t = _mm_add_pd(_mm_sub_pd(first, r), second);   // the error, or its sign when it does not fit
    // Inexact (never an infinity or a NaN, whose t is a NaN): back one step when r went past the exact value, then odd.
    __m128d zero = _mm_setzero_pd(), below = _mm_cmplt_pd(t, zero);
    __m128i inexact = _mm_castpd_si128(_mm_or_pd(below, _mm_cmplt_pd(zero, t)));
    __m128i past = _mm_and_si128(_mm_castpd_si128(_mm_xor_pd(neg, below)), inexact);   // -1 in those lanes
    return _mm_castsi128_pd(_mm_or_si128(_mm_add_epi64(_mm_castpd_si128(r), past), _mm_srli_epi64(inexact, 63)));
}

typedef float fma_vf32 __attribute__((vector_size(16)));
typedef double fma_vf64 __attribute__((vector_size(16)));

FMA_VEC fma_vf32 rt_fma(fma_vf32 x, fma_vf32 y, fma_vf32 z) {
    __m128 a = (__m128)x, b = (__m128)y, c = (__m128)z;
    __m128d lo = fma_vec_odd(_mm_mul_pd(_mm_cvtps_pd(a), _mm_cvtps_pd(b)), _mm_cvtps_pd(c));
    a = _mm_movehl_ps(a, a), b = _mm_movehl_ps(b, b), c = _mm_movehl_ps(c, c);
    __m128d hi = fma_vec_odd(_mm_mul_pd(_mm_cvtps_pd(a), _mm_cvtps_pd(b)), _mm_cvtps_pd(c));
    return (fma_vf32)_mm_movelh_ps(_mm_cvtpd_ps(lo), _mm_cvtpd_ps(hi));
}

// Called, not inline: most of the game's are of one lane (45 550 places in 1.0.0, 7 158 of four), and inline its largest
// chunk grew by 21 % (1.18 to 1.42 MB), for 3.7 ns each instead of 4.7 (fmaf: 8; Ryzen with a Radeon 660M, 01/01/2027).
static __attribute__((overloadable, noinline, unused)) float rt_fma(float x, float y, float z) {
    __m128d p = _mm_mul_pd(_mm_cvtps_pd(_mm_set_ss(x)), _mm_cvtps_pd(_mm_set_ss(y)));
    return _mm_cvtss_f32(_mm_cvtpd_ps(fma_vec_odd(p, _mm_cvtps_pd(_mm_set_ss(z)))));
}

FMA_VEC double rt_fma(double x, double y, double z) { return fma(x, y, z); }

FMA_VEC fma_vf64 rt_fma(fma_vf64 x, fma_vf64 y, fma_vf64 z) {
    return (fma_vf64){fma(x[0], y[0], z[0]), fma(x[1], y[1], z[1])};
}

#define __builtin_elementwise_fma(a, b, c) rt_fma(a, b, c)
#endif
