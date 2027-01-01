// Positions that two programs compute the same to the last bit, as a SPIR-V rewrite of the stages that make them, split
// from vk_spirv_patch.c (see vk_spirv_patch.h).
#include <stdlib.h>
#include <string.h>

#include "vk_spirv_patch.h"

// The game draws its scene's depth first, with programs of their own, and then the colour with the depth test EQUAL.
// The console evaluates the same position math the same in both; a PC's compiler may not. Where the two differ in the
// last bit the colour is not drawn, and as the game clears no colour between frames, what stays is the picture of the
// frame before, with that frame's glow added once more on each: karts that turned into white blobs with the edges of
// the frames before around them (Arc B580, 101.9261, #640 and #1054).
//
// The translator already marks each FADD and FMUL (`precise`: NoContraction). An FFMA is a GLSL.std.450 Fma, which the
// compiler is free to round once or twice, in each program its own way, and glslang leaves it unmarked: most of the
// math of a position. Here each one becomes an OpFMul and an OpFAdd with NoContraction, whose results Vulkan gives to
// the bit (correctly rounded), and the position is decorated Invariant. It is not the console's bit (it rounds once),
// but the same one in both passes, which is what the test asks.
//
// Vertex and mesh shaders; with `compute`, a compute shader too (a mesh program run as one, whose positions its draw
// reads). NULL: another stage, nothing to change, or not in the expected layout.
uint32_t *spirv_exact_position(const uint32_t *w, uint64_t n, int compute, uint64_t *out_n) {
    enum { OP_EXT_INST_IMPORT = 11, OP_EXT_INST = 12, OP_MEMBER_DECORATE = 72, OP_FADD = 129, OP_FMUL = 133, EM_VERTEX = 0,
           EM_COMPUTE = 5, EM_MESH = 5365, BI_POSITION = 0, DEC_INVARIANT = 18, DEC_NO_CONTRACTION = 42, GLSL_FMA = 50 };
    if (n < 5 || w[0] != 0x07230203) return NULL;
    uint32_t set = 0, bound = w[3], pos = 0, pos_struct = 0, pos_member = 0;
    int model = -1, invariant = 0;
    uint64_t nfma = 0, notes = 0;   // notes: the first annotation
    for (uint64_t i = 5; i < n;) {
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        if (!len || i + len > n) return NULL;
        const uint32_t *a = w + i + 1;
        if (op == OP_EXT_INST_IMPORT && len == 6 && !memcmp(a + 1, "GLSL.std.450", 13)) set = a[0];
        else if (op == SPV_OP_ENTRY_POINT && len >= 3 && model < 0) model = (int)a[0];
        else if (op == SPV_OP_DECORATE || op == OP_MEMBER_DECORATE) {
            if (!notes) notes = i;
            const uint32_t *d = op == SPV_OP_DECORATE ? a + 1 : a + 2;
            if (d >= w + i + len) return NULL;
            if (*d == DEC_INVARIANT) invariant = 1;
            if (*d == SPV_DEC_BUILTIN && d + 1 < w + i + len && d[1] == BI_POSITION) {
                if (op == SPV_OP_DECORATE) pos = a[0];
                else pos_struct = a[0], pos_member = a[1];
            }
        } else if (op == OP_EXT_INST && len == 8 && set && a[2] == set && a[3] == GLSL_FMA) nfma++;
        i += len;
    }
    if (!notes || (model != EM_VERTEX && model != EM_MESH && !(compute && model == EM_COMPUTE))) return NULL;
    int mark = model != EM_COMPUTE && !invariant && (pos || pos_struct);
    if (!mark && !nfma) return NULL;
    uint32_t *o = malloc((n + nfma * (2 + 6) + 4) * 4);   // an Fma: 8 words, 5 + 5 after; its two decorations, 3 each
    if (!o) return NULL;
    uint64_t at = 0;
    uint32_t mul = bound;   // the products' ids, in the order of the instructions
    for (uint64_t i = 0; i < n;) {
        uint32_t op = i < 5 ? 0 : w[i] & 0xffff, len = i < 5 ? 5 : w[i] >> 16;
        const uint32_t *a = w + i + 1;
        if (i == notes) {
            if (mark && pos) o[at++] = 3u << 16 | SPV_OP_DECORATE, o[at++] = pos, o[at++] = DEC_INVARIANT;
            else if (mark)
                o[at++] = 4u << 16 | OP_MEMBER_DECORATE, o[at++] = pos_struct, o[at++] = pos_member, o[at++] = DEC_INVARIANT;
            uint32_t m = bound;
            for (uint64_t j = i; j < n; j += w[j] >> 16)
                if ((w[j] & 0xffff) == OP_EXT_INST && w[j] >> 16 == 8 && w[j + 3] == set && w[j + 4] == GLSL_FMA) {
                    o[at++] = 3u << 16 | SPV_OP_DECORATE, o[at++] = m++, o[at++] = DEC_NO_CONTRACTION;
                    o[at++] = 3u << 16 | SPV_OP_DECORATE, o[at++] = w[j + 2], o[at++] = DEC_NO_CONTRACTION;
                }
        }
        if (i >= 5 && op == OP_EXT_INST && len == 8 && a[2] == set && a[3] == GLSL_FMA) {
            o[at++] = 5u << 16 | OP_FMUL, o[at++] = a[0], o[at++] = mul, o[at++] = a[4], o[at++] = a[5];
            o[at++] = 5u << 16 | OP_FADD, o[at++] = a[0], o[at++] = a[1], o[at++] = mul++, o[at++] = a[6];
        } else memcpy(o + at, w + i, len * 4), at += len;
        i += len;
    }
    o[3] = mul;
    *out_n = at;
    return o;
}
