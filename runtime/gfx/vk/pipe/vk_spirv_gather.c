// Gathers that take the console's four texels, as a SPIR-V rewrite, split from vk_spirv_patch.c (see vk_spirv_patch.h).
#include <stdlib.h>
#include <string.h>

#include "vk_spirv_patch.h"

// A gather takes the 2x2 texels around its coordinate: from floor(uv * size - 0.5). At a texel's centre that is a whole
// number, and the last bit of uv decides between two blocks. A GPU that first rounds the coordinate to 1/256 of a texel
// absorbs that bit: Direct3D asks for it and Vulkan does not (Nathan Reed, "Texture Gathers and Coordinate Precision",
// reedbeta.com). Intel's Arc behaves here as if it did not round: where uv falls just short, the block starts one texel
// before. That is read from the picture, with and without this rewrite, not from Intel's documents.
//
// The game's ambient occlusion (fs 1a7f9d6d51dfc9fb) reads its depth so, from a target of the same size: on whole rows
// and columns of the screen it took the neighbour's depth for its own and found occlusion on flat ground, the thin dark
// lines across the road in the shade (Arc B390 and B580, #640).
//
// Rounding to the nearest 1/256 is adding half of it before the floor: each gather's coordinate gets 1/512 of a texel,
// bias / textureSize(image, 0), the layer of an array left as it is. Cube gathers take a direction and stay. On a GPU that
// does round, a texel's centre keeps its block: the sum rounds to the centre or to 1/256 past it.
// NULL: no gather to change, or not in the expected layout.
enum { OP_CAPABILITY = 17, OP_TYPE_IMAGE = 25, OP_TYPE_SAMPLED_IMAGE = 27, OP_IMAGE_GATHER = 96, OP_IMAGE_DREF_GATHER = 97,
       OP_IMAGE = 100, OP_IMAGE_QUERY_SIZE_LOD = 103, OP_CONVERT_S_TO_F = 111, OP_FADD = 129, OP_FDIV = 136,
       CAP_IMAGE_QUERY = 50, DIM_2D = 1, GATHER_WORDS = 4 + 5 + 4 + 5 + 5, BIAS = 0x3B000000 /* 1/512 */ };

typedef struct {
    uint32_t f32, i32, vec[4], ivec[4];   // by components, 2 and 3; 0: not declared
} Types;

// What each id is: of a type, the image type of a sampled image; of a value in a function, its type.
static int gather_of(const uint32_t *a, uint32_t op, uint32_t len, const uint32_t *image, const uint32_t *dims,
                     const uint32_t *type, const Types *t, uint32_t bound) {
    if ((op != OP_IMAGE_GATHER && op != OP_IMAGE_DREF_GATHER) || len < 6 || a[2] >= bound || a[3] >= bound) return 0;
    uint32_t si = type[a[2]], img = si ? image[si] : 0, k = img ? dims[img] : 0;
    return k && t->vec[k] && type[a[3]] == t->vec[k] ? (int)k : 0;
}

uint32_t *spirv_round_gathers(const uint32_t *w, uint64_t n, uint64_t *out_n) {
    if (n < 5 || w[0] != 0x07230203) return NULL;
    uint32_t bound = w[3], ngather = 0, used = 0;
    uint64_t fn = 0;   // the first function: types and constants go before it
    int query = 0;
    for (uint64_t i = 5; i < n; i += w[i] >> 16) {   // most programs have none: no tables for them
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        if (!len || i + len > n) return NULL;
        ngather += op == OP_IMAGE_GATHER || op == OP_IMAGE_DREF_GATHER;
    }
    uint32_t *image = ngather && bound < 1u << 22 ? calloc(3 * (size_t)bound, 4) : NULL;
    if (!image) return NULL;
    uint32_t *dims = image + bound, *type = dims + bound, *o = NULL;
    Types t = {0};
    ngather = 0;
    for (uint64_t i = 5; i < n; i += w[i] >> 16) {
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        const uint32_t *a = w + i + 1;
        if (op == SPV_OP_FUNCTION && !fn) fn = i;
        if (op == OP_CAPABILITY && len == 2 && a[0] == CAP_IMAGE_QUERY) query = 1;
        if (len < 3 || a[0] >= bound) continue;
        if (fn) {
            // a type's id is the first operand only as an instruction's result type
            if (a[1] < bound && (image[a[0]] || a[0] == t.vec[2] || a[0] == t.vec[3])) type[a[1]] = a[0];
            int k = gather_of(a, op, len, image, dims, type, &t, bound);
            if (k) ngather++, used |= 1u << k;
        } else if (op == SPV_OP_TYPE_FLOAT && a[1] == 32) t.f32 = a[0];
        else if (op == SPV_OP_TYPE_INT && len == 4 && a[1] == 32 && a[2]) t.i32 = a[0];
        else if (op == SPV_OP_TYPE_VECTOR && len == 4 && (a[2] == 2 || a[2] == 3)) {
            if (t.f32 && a[1] == t.f32) t.vec[a[2]] = a[0];
            else if (t.i32 && a[1] == t.i32) t.ivec[a[2]] = a[0];
        } else if (op == OP_TYPE_IMAGE && len >= 9 && a[2] == DIM_2D && !a[5]) dims[a[0]] = a[4] ? 3 : 2;   // not multisampled
        else if (op == OP_TYPE_SAMPLED_IMAGE && a[1] < bound) image[a[0]] = a[1];
    }
    if (ngather) o = malloc((n + 2 + 4 + 2 * 4 + 3 * 4 + 2 * 6 + (uint64_t)ngather * GATHER_WORDS) * 4);
    if (!o) {
        free(image);
        return NULL;
    }
    uint32_t id = bound, zero = 0, bias[4] = {0};
    uint64_t at = 0;
    memcpy(o, w, 5 * 4), at = 5;
    if (!query) o[at++] = 2u << 16 | OP_CAPABILITY, o[at++] = CAP_IMAGE_QUERY;
    for (uint64_t i = 5; i < n; i += w[i] >> 16) {
        uint32_t op = w[i] & 0xffff, len = w[i] >> 16;
        const uint32_t *a = w + i + 1;
        if (i == fn) {
            if (!t.i32) o[at++] = 4u << 16 | SPV_OP_TYPE_INT, o[at++] = t.i32 = id++, o[at++] = 32, o[at++] = 1;
            uint32_t b = id++, z = id++;
            zero = id++;
            o[at++] = 4u << 16 | SPV_OP_CONSTANT, o[at++] = t.f32, o[at++] = b, o[at++] = BIAS;
            o[at++] = 4u << 16 | SPV_OP_CONSTANT, o[at++] = t.f32, o[at++] = z, o[at++] = 0;
            o[at++] = 4u << 16 | SPV_OP_CONSTANT, o[at++] = t.i32, o[at++] = zero, o[at++] = 0;
            for (uint32_t k = 2; k <= 3; k++) {
                if (!(used >> k & 1)) continue;
                if (!t.ivec[k])
                    o[at++] = 4u << 16 | SPV_OP_TYPE_VECTOR, o[at++] = t.ivec[k] = id++, o[at++] = t.i32, o[at++] = k;
                o[at++] = (3 + k) << 16 | SPV_OP_CONSTANT_COMPOSITE, o[at++] = t.vec[k], o[at++] = bias[k] = id++;
                o[at++] = b, o[at++] = b;
                if (k == 3) o[at++] = z;
            }
        }
        int k = i > fn ? gather_of(a, op, len, image, dims, type, &t, bound) : 0;
        if (k) {
            uint32_t img = id++, size = id++, fsize = id++, step = id++, uv = id++;
            o[at++] = 4u << 16 | OP_IMAGE, o[at++] = image[type[a[2]]], o[at++] = img, o[at++] = a[2];
            o[at++] = 5u << 16 | OP_IMAGE_QUERY_SIZE_LOD, o[at++] = t.ivec[k], o[at++] = size, o[at++] = img, o[at++] = zero;
            o[at++] = 4u << 16 | OP_CONVERT_S_TO_F, o[at++] = t.vec[k], o[at++] = fsize, o[at++] = size;
            o[at++] = 5u << 16 | OP_FDIV, o[at++] = t.vec[k], o[at++] = step, o[at++] = bias[k], o[at++] = fsize;
            o[at++] = 5u << 16 | OP_FADD, o[at++] = t.vec[k], o[at++] = uv, o[at++] = a[3], o[at++] = step;
            memcpy(o + at, w + i, len * 4);
            o[at + 4] = uv;
        } else memcpy(o + at, w + i, len * 4);
        at += len;
    }
    o[3] = id;
    *out_n = at;
    free(image);
    return o;
}
