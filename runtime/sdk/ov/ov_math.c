// The C library's powf on the host. At a race's start MKW compares the paths of the course in pairs, on one thread with
// every other one waiting for it (main+0x2182b80: the distance of two segments, then powf(1 - d / 4000, 1.5) twice and
// expf): one frame of 178-193 ms in the third race of the Shell Cup and one of 59-65 ms in the second, in each of eleven
// runs, with 38 % of its samples in the SDK's powf and the round it calls. Translated instruction by instruction, powf
// keeps every register in memory; computed here, in nine runs, the second frame took 49-54 ms and the first 141-151 ms
// in eight of them and 181 in one (1.9.0, Ryzen 9 5900X, 22/12/2026).
#include <stdint.h>
#include <string.h>

#include "host.h"

#if defined(__FMA__) || defined(__aarch64__)   // without the instruction an fma is a slow call: the SDK's code stays
// powf's usual case as the SDK computes it (1.9.0, sdk+0x77f300): Arm's optimized-routines v20.02 math/powf.c with
// TOINT_INTRINSICS (Copyright (c) 2017-2018, Arm Limited, MIT), the products and sums fused where the console's
// compiler fused them, so that the result is the same bit for bit (8.6 million random pairs against the SDK's code
// in Unicorn). Returns 0, *out untouched, for what is left to the SDK: x not positive and normal; y zero, subnormal, one
// in magnitude, infinite or NaN; a result that overflows or underflows.
#define POWF_N 32.0
static const struct { double invc, logc; } powf_log2[16] = {
    {0x1.661ec79f8f3bep+0, -0x1.efec65b963019p-2 * POWF_N}, {0x1.571ed4aaf883dp+0, -0x1.b0b6832d4fca4p-2 * POWF_N},
    {0x1.49539f0f010bp+0, -0x1.7418b0a1fb77bp-2 * POWF_N},  {0x1.3c995b0b80385p+0, -0x1.39de91a6dcf7bp-2 * POWF_N},
    {0x1.30d190c8864a5p+0, -0x1.01d9bf3f2b631p-2 * POWF_N}, {0x1.25e227b0b8eap+0, -0x1.97c1d1b3b7afp-3 * POWF_N},
    {0x1.1bb4a4a1a343fp+0, -0x1.2f9e393af3c9fp-3 * POWF_N}, {0x1.12358f08ae5bap+0, -0x1.960cbbf788d5cp-4 * POWF_N},
    {0x1.0953f419900a7p+0, -0x1.a6f9db6475fcep-5 * POWF_N}, {0x1p+0, 0x0p+0 * POWF_N},
    {0x1.e608cfd9a47acp-1, 0x1.338ca9f24f53dp-4 * POWF_N},  {0x1.ca4b31f026aap-1, 0x1.476a9543891bap-3 * POWF_N},
    {0x1.b2036576afce6p-1, 0x1.e840b4ac4e4d2p-3 * POWF_N},  {0x1.9c2d163a1aa2dp-1, 0x1.40645f0c6651cp-2 * POWF_N},
    {0x1.886e6037841edp-1, 0x1.88e9c2c1b9ff8p-2 * POWF_N},  {0x1.767dcf5534862p-1, 0x1.ce0a44eb17bccp-2 * POWF_N}};
static const double powf_a[5] = {0x1.27616c9496e0bp-2 * POWF_N, -0x1.71969a075c67ap-2 * POWF_N, 0x1.ec70a6ca7baddp-2 * POWF_N,
                                 -0x1.7154748bef6c8p-1 * POWF_N, 0x1.71547652ab82bp0 * POWF_N};
static const uint64_t powf_exp2[32] = {   // 2^(i/32) less i << 47
    0x3ff0000000000000, 0x3fefd9b0d3158574, 0x3fefb5586cf9890f, 0x3fef9301d0125b51, 0x3fef72b83c7d517b, 0x3fef54873168b9aa,
    0x3fef387a6e756238, 0x3fef1e9df51fdee1, 0x3fef06fe0a31b715, 0x3feef1a7373aa9cb, 0x3feedea64c123422, 0x3feece086061892d,
    0x3feebfdad5362a27, 0x3feeb42b569d4f82, 0x3feeab07dd485429, 0x3feea47eb03a5585, 0x3feea09e667f3bcd, 0x3fee9f75e8ec5f74,
    0x3feea11473eb0187, 0x3feea589994cce13, 0x3feeace5422aa0db, 0x3feeb737b0cdc5e5, 0x3feec49182a3f090, 0x3feed503b23e255d,
    0x3feee89f995ad3ad, 0x3feeff76f2fb5e47, 0x3fef199bdd85529c, 0x3fef3720dcef9069, 0x3fef5818dcfba487, 0x3fef7c97337b9b5f,
    0x3fefa4afa2a490da, 0x3fefd0765b6e4540};
static const double powf_c[3] = {0x1.c6af84b912394p-5 / POWF_N / POWF_N / POWF_N, 0x1.ebfce50fac4f3p-3 / POWF_N / POWF_N,
                                 0x1.62e42ff0c52d6p-1 / POWF_N};

static inline int powf_usual(float x, float y, float *out) {
    uint32_t ix, iy;
    memcpy(&ix, &x, 4), memcpy(&iy, &y, 4);
    uint32_t ay = iy & 0x7fffffff;
    if (ix - 0x00800000 >= 0x7f800000 - 0x00800000 || ay - 0x00800000 >= 0x7f800000 - 0x00800000 || ay == 0x3f800000) return 0;
    uint32_t tmp = ix - 0x3f330000, top = tmp & 0xff800000, iz = ix - top;
    int i = tmp >> 19 & 15;
    float zf;
    memcpy(&zf, &iz, 4);
    double r = __builtin_fma(zf, powf_log2[i].invc, -1.0), y0 = powf_log2[i].logc + (double)((int32_t)top >> 18);
    double r2 = r * r, p = __builtin_fma(powf_a[2], r, powf_a[3]);
    double q = __builtin_fma(p, r2, __builtin_fma(powf_a[4], r, y0));
    double xd = __builtin_fma(__builtin_fma(powf_a[0], r, powf_a[1]), r2 * r2, q) * (double)y;
    uint64_t b;
    memcpy(&b, &xd, 8);
    if ((b & 0x7fff800000000000) >= 0x40af800000000000) return 0;   // |y log2 x| >= 126
    double kd = __builtin_trunc(xd + __builtin_copysign(0x1.fffffffffffffp-2, xd));   // round half away, FRINTA
    int32_t k = (int32_t)kd;
    uint64_t t = powf_exp2[k & 31] + ((uint64_t)(uint32_t)k << 47);
    double s, d = xd - kd;
    memcpy(&s, &t, 8);
    *out = (float)(__builtin_fma(__builtin_fma(powf_c[0], d, powf_c[1]), d * d, __builtin_fma(powf_c[2], d, 1.0)) * s);
    return 1;
}

static void obs_powf(Cpu *c) {
    float r;
    if (powf_usual(arg_s(c, 0), arg_s(c, 1), &r)) ret_s(c, r);
    else rt_original(c);
}
HOST_OBSERVER("powf", obs_powf);
#endif
