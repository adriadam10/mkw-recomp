/* first_store.py and int_hints.py. Match their fixed GLSL patterns directly: no regex/runtime dependency. */
#include "builder.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
static const char *trimmed(StBuilder *b, const char *s) {
    while (isspace((unsigned char)*s))
        s++;
    size_t n = strlen(s);
    while (n && isspace((unsigned char)s[n - 1]))
        n--;
    return st_nstr(b->c, s, n);
}
static int wordchar(char x) {
    return (x >= 'a' && x <= 'z') || (x >= 'A' && x <= 'Z') || (x >= '0' && x <= '9') || x == '_';
}
static const char *word_find(const char *s, const char *needle, int right) {
    size_t n = strlen(needle);
    for (const char *p = s; (p = strstr(p, needle)); p++)
        if ((p == s || !wordchar(p[-1])) && (!right || !wordchar(p[n])))
            return p;
    return NULL;
}
static int var(const char *s, int *u, int *reg, const char **end) {
    const char *p = s;
    *u = 0;
    if (p[0] == 'u' && p[1] == 'r') {
        *u = 1;
        p += 2;
    } else if (*p == 'r')
        p++;
    else
        return 0;
    if (!isdigit((unsigned char)*p))
        return 0;
    long n = strtol(p, (char **)&p, 10);
    if (n < 0 || n >= 512)
        return 0;
    *reg = (int)n;
    if (end)
        *end = p;
    return 1;
}
/* `if (!p0) { ... }` or `if (p0) { ... }` (*neg 0). */
static int guarded(const char *s, int *neg, int *pred, const char **body, size_t *len) {
    int end = 0;
    *neg = !strncmp(s, "if (!", 5);
    if (sscanf(s, *neg ? "if (!p%d) { %n" : "if (p%d) { %n", pred, &end) != 1 || !end || *pred < 0 || *pred >= 7)
        return 0;
    size_t n = strlen(s);
    if (n < (size_t)end + 2 || strcmp(s + n - 2, " }"))
        return 0;
    *body = s + end;
    *len = n - (size_t)end - 2;
    return 1;
}
static int uint_literal(const char *s, unsigned *value) {
    size_t n = strlen(s);
    if (n < 2 || s[n - 1] != 'u')
        return 0;
    if (!isdigit((unsigned char)s[0]))
        return 0;
    char *end;
    unsigned long v = strtoul(s, &end, 0);
    if (end != s + n - 1 || v > 0xffffffffUL)
        return 0;
    *value = (unsigned)v;
    return 1;
}
/* A register's whole text, r<n> or ur<n>. */
static int whole_var(const char *s, int *u, int *reg) {
    const char *end;
    return var(s, u, reg, &end) && !*end;
}
/* first_store.py _STORE without its semicolon: a store of a constant or a register. */
static int store_literal(const char *s) {
    const char *p = s;
    if (strncmp(p, "sb", 2))
        return 0;
    p += 2;
    if (!isdigit((unsigned char)*p))
        return 0;
    while (isdigit((unsigned char)*p))
        p++;
    if (strncmp(p, ".d[", 3))
        return 0;
    const char *end = NULL;
    for (const char *q = p; (q = strstr(q, "] = ")); q++)
        end = q;
    if (!end)
        return 0;
    unsigned value;
    int u, r;
    return uint_literal(end + 4, &value) || whole_var(end + 4, &u, &r);
}
/* first_store.py _stores: a guarded block of stores only, in `if (!exited)` or not. */
static int stores_only(StBuilder *b, const char *body) {
    static const char open[] = "if (!exited) { ";
    size_t n = strlen(body), at = sizeof(open) - 1;
    if (n >= at + 2 && !strncmp(body, open, at) && !strcmp(body + n - 2, " }"))
        body = st_nstr(b->c, body + at, n - at - 2);
    int found = 0;
    for (const char *p = body; *p;) {
        const char *semi = strchr(p, ';');
        size_t len = semi ? (size_t)(semi - p) : strlen(p);
        const char *part = trimmed(b, st_nstr(b->c, p, len));
        if (*part) {
            if (!store_literal(part))
                return 0;
            found = 1;
        }
        p += len + (semi != NULL);
    }
    return found;
}
static int memory_write(const char *s) {
    if (strstr(s, "atomic") || strstr(s, "imageStore") || strstr(s, "barrier(") || strstr(s, "lmem[") ||
        word_find(s, "SMEM(", 0) || word_find(s, "gst", 0))
        return 1;
    for (const char *p = s; (p = strstr(p, "sb")); p++) {
        if (p != s && wordchar(p[-1]))
            continue;
        const char *q = p + 2;
        if (!isdigit((unsigned char)*q))
            continue;
        while (isdigit((unsigned char)*q))
            q++;
        if (!strncmp(q, ".d[", 3) && strstr(q, "] = "))
            return 1;
    }
    return 0;
}
static void forget_writes(const char *s, const char *defs[2][512], int first[7]) {
    for (const char *p = s; *p; p++) {
        if (p != s && wordchar(p[-1]))
            continue;
        const char *end;
        int u, r;
        if (var(p, &u, &r, &end) && !strncmp(end, " = ", 3))
            defs[u][r] = NULL;
        else if (*p == 'p' && isdigit((unsigned char)p[1])) {
            long n = strtol(p + 1, (char **)&end, 10);
            if (n >= 0 && n < 7 && !strncmp(end, " = ", 3))
                first[n] = 0;
        }
    }
}
/* Where the register after prefix ends in s; NULL when s does not start like that. */
static const char *var_after(const char *s, const char *prefix, int *u, int *r) {
    size_t n = strlen(prefix);
    const char *end;
    return !strncmp(s, prefix, n) && var(s + n, u, r, &end) ? end : NULL;
}
static const char *value(StBuilder *b, const char *defs[2][512], const char *expr) {
    int u, r;
    const char *rest = var_after(expr, "(((0u - ", &u, &r);
    if (rest && EQ(rest, ")) + (0u) + (0u))") && defs[u][r])
        for (char axis = 'x'; axis <= 'z'; axis++)
            if (EQ(defs[u][r], F("gl_LocalInvocationID.%c", axis)))
                return F("neglocal.%c", axis);
    rest = var_after(expr, "uint((((uint64_t(0u) << 32) | uint64_t(", &u, &r);
    if (rest && !strncmp(rest, ")) << min(", 10) && defs[u][r]) {
        const char *lit = rest + 10, *comma = strchr(lit, ',');
        unsigned bits;
        if (comma && EQ(comma, ", 32u)))") && uint_literal(st_nstr(b->c, lit, (size_t)(comma - lit)), &bits) && bits < 32)
            for (char axis = 'x'; axis <= 'z'; axis++)
                if (EQ(defs[u][r], F("gl_WorkGroupID.%c", axis)))
                    return F("wgbase.%c.%u", axis, 1u << bits);
    }
    int w = -1, loc = -1, end = 0;
    char literal[64];
    unsigned k = 0;
    int matched = sscanf(expr, "(r%d * %63[0-9a-fxu] + r%d)%n", &w, literal, &loc, &end) == 3 && end &&
                  (size_t)end == strlen(expr) && uint_literal(literal, &k);
    if (!matched) {
        int shift = 0;
        end = 0;
        if (sscanf(expr, "((r%d << %du) + r%d)%n", &w, &shift, &loc, &end) != 3 || !end ||
            (size_t)end != strlen(expr) || shift < 0 || shift >= 32)
            return expr;
        k = 1u << shift;
    }
    if (w < 0 || w >= 512 || loc < 0 || loc >= 512)
        return expr;
    for (char axis = 'x'; axis <= 'y'; axis++) {
        const char *wg = F("gl_WorkGroupID.%c", axis), *tid = F("gl_LocalInvocationID.%c", axis);
        if (defs[0][w] && EQ(defs[0][w], wg) && defs[0][loc] && EQ(defs[0][loc], tid))
            return F("index.%c.%u", axis, k);
    }
    return expr;
}
static int is_index(StBuilder *b, const char *defs[2][512], int r, char axis, unsigned size) {
    return r >= 0 && r < 512 && defs[0][r] && EQ(defs[0][r], F("index.%c.%u", axis, size));
}
/* What a predicate says, in first[]: 1 or 2, a form: false only in the first invocation; NONZERO + axis: false only
   where that axis' global index is 0; ZERO | axes (bit 0 x, 1 y, 2 z): true only where those are, so ZERO_ALL is true
   only in the first invocation (form 3). first_store.py has them as "!y", "xy" and "xyz". */
enum { NONZERO = 4, ZERO = 8, ZERO_ALL = ZERO | 7 };
/* first_store.py _zero_axis: the axis whose global index is 0 exactly where l == m (m NULL: 0), or -1. */
static int zero_axis(StBuilder *b, const char *l, const char *m, int zero) {
    for (int a = 0; l && a < 3; a++) {
        unsigned size = b->p->shape[a];
        const char *neg = F("neglocal.%c", 'x' + a), *base = F("wgbase.%c.%u", 'x' + a, size);
        if (m && ((EQ(l, neg) && EQ(m, base)) || (EQ(l, base) && EQ(m, neg))))
            return a;
        if (zero && size == 1 && EQ(l, F("gl_WorkGroupID.%c", 'x' + a)))
            return a;
    }
    return -1;
}
/* first_store.py _PRED_EQ and _joined: `p0 = ((a) == (b)) && p1;`, *pred what it says. 0 when s is not that. */
static int pred_eq(StBuilder *b, const char *s, const char *defs[2][512], const int first[7], int *pred, int *says) {
    int end = 0, ua, ra, ub, rb, p = -1, stop = 0;
    const char *rest, *tail, *other = NULL;
    if (sscanf(s, "p%d = ((%n", pred, &end) != 1 || !end || *pred < 0 || *pred >= 7 || s[end - 1] != '(' ||
        !var(s + end, &ua, &ra, &rest))
        return 0;
    int zero = !strncmp(rest, ") == (0u", 8);
    if (zero)
        tail = rest + 8;
    else if ((tail = var_after(rest, ") == (", &ub, &rb)))
        other = defs[ub][rb];
    if (!tail || strncmp(tail, ")) && ", 6))
        return 0;
    tail += 6;
    int neg = *tail == '!', known = ZERO;
    if (!EQ(tail, "true;")) {
        if (sscanf(tail + neg, "p%d;%n", &p, &stop) != 1 || !stop || tail[neg + stop] || p < 0 || p >= 7)
            return 0;
        known = !neg ? (first[p] >= ZERO ? first[p] : 0)
                     : (first[p] >= NONZERO && first[p] < ZERO ? ZERO | 1 << (first[p] - NONZERO) : 0);
    }
    int axis = zero_axis(b, defs[ua][ra], other, zero);
    *says = axis >= 0 && known ? known | 1 << axis : 0;
    return 1;
}
StLines st_first_store(StBuilder *b, StLines lines, int *form) {
    const char *defs[2][512] = {{0}};
    int first[7] = {0};
    size_t *stores = st_alloc(b->c, lines.n * sizeof(*stores));
    size_t ns = 0;
    int found = 0;
    unsigned lx = b->p->shape[0], ly = b->p->shape[1], lz = b->p->shape[2];
    for (size_t n = 0; n < lines.n; n++) {
        const char *raw = lines.v[n];
        if (strncmp(raw, "        ", 8) || !strncmp(raw, "         ", 9))
            break;
        const char *s = trimmed(b, raw), *body = NULL;
        size_t blen = 0;
        if (strstr(s, "exited = true"))
            break; /* an exit: the stores after it run only where it was not taken */
        int gp = 0, neg = 0, g = guarded(s, &neg, &gp, &body, &blen);
        int this = !g ? 0 : neg ? (first[gp] < NONZERO ? first[gp] : 0) : first[gp] == ZERO_ALL ? 3 : 0;
        if (this && stores_only(b, st_nstr(b->c, body, blen)) && (!found || found == this)) {
            stores[ns++] = n;
            found = this;
            continue;
        }
        if (memory_write(s) || strstr(s, "return") || strstr(s, "continue") || strstr(s, "break") ||
            (strlen(s) && s[strlen(s) - 1] == '{') || EQ(s, "}"))
            break;
        if (g) {
            forget_writes(st_nstr(b->c, body, blen), defs, first);
            continue;
        }
        int pred = -1, reg = -1, end = 0;
        if (sscanf(s, "p%d = ((r%d) != (0u)) && true;%n", &pred, &reg, &end) == 2 && end && !s[end] && pred >= 0 &&
            pred < 7) {
            first[pred] = 0;
            if (ly == 1 && lz == 1 && is_index(b, defs, reg, 'x', lx))
                first[pred] = 1;
            continue;
        }
        int ua, ra, ub, rb;
        const char *rest, *tail;
        end = 0;
        if (sscanf(s, "p%d = ((%n", &pred, &end) == 1 && end && pred >= 0 && pred < 7 && s[end - 1] == '(' &&
            var(s + end, &ua, &ra, &rest) && (tail = var_after(rest, ") != (", &ub, &rb)) && EQ(tail, ")) && true;")) {
            const char *base = F("wgbase.x.%u", lx), *l = defs[ua][ra], *m = defs[ub][rb];
            first[pred] = ly == 1 && lz == 1 && l && m &&
                          ((EQ(l, "neglocal.x") && EQ(m, base)) || (EQ(l, base) && EQ(m, "neglocal.x")));
            int axis = first[pred] ? -1 : zero_axis(b, l, m, 0);
            if (axis >= 0)
                first[pred] = NONZERO + axis;
            continue;
        }
        int says = 0;
        if (pred_eq(b, s, defs, first, &pred, &says)) {
            first[pred] = says;
            continue;
        }
        int temp = -1, other = -1, x = -1, y = -1;
        end = 0;
        if (sscanf(s, "{ uint lr%d = ((r%d) | (r%d)); p%d = (lr%d != 0u) || !true; }%n", &temp, &x, &y, &pred, &other,
                   &end) == 5 &&
            end && !s[end] && temp == other && pred >= 0 && pred < 7) {
            first[pred] = 0;
            if (lz == 1 && is_index(b, defs, x, 'x', lx) && is_index(b, defs, y, 'y', ly))
                first[pred] = 2;
            continue;
        }
        int u = 0, r = 0;
        const char *e;
        if (var(s, &u, &r, &e) && !strncmp(e, " = ", 3)) {
            const char *expr = e + 3, *semi = strchr(expr, ';');
            if (semi && semi[1] == 0) {
                defs[u][r] = value(b, defs, st_nstr(b->c, expr, (size_t)(semi - expr)));
                continue;
            }
        }
        forget_writes(s, defs, first);
    }
    *form = found;
    if (!ns)
        return lines;
    StLines out = {0};
    size_t index = 0;
    st_line(b->c, &out,
            F("        bool split_shape = cb0.d[0].y != 0u && cb0.d[0].z %s && cb0.d[0].w %s;",
              found == 1 ? "== 1u" : "!= 0u", found == 3 ? "!= 0u" : "== 1u"));
    st_line(b->c, &out, "        if (FIRST_STORE == 1u && !split_shape) return;");
    for (size_t n = 0; n < lines.n; n++) {
        if (index < ns && stores[index] == n) {
            int gp, neg;
            const char *body;
            size_t len;
            if (!guarded(trimmed(b, lines.v[n]), &neg, &gp, &body, &len))
                st_fail(b->c, "first store guard changed");
            st_line(b->c, &out, F("        if (%sp%d && !(FIRST_STORE == 2u && split_shape)) { %s }", neg ? "!" : "", gp,
                                  st_nstr(b->c, body, len)));
            index++;
        } else
            st_line(b->c, &out, lines.v[n]);
        if (n == stores[ns - 1])
            st_line(b->c, &out, "        if (FIRST_STORE == 1u) return;");
    }
    return out;
}
static StLines split_lines(StBuilder *b, const char *s) {
    StLines out = {0};
    for (;;) {
        const char *end = strchr(s, '\n');
        if (!end) {
            st_line(b->c, &out, s);
            break;
        }
        st_line(b->c, &out, st_nstr(b->c, s, (size_t)(end - s)));
        s = end + 1;
    }
    return out;
}
static int lhs(const char *line, const char *at, const char *name) {
    size_t n = strlen(name);
    if (strncmp(at, name, n) || strncmp(at + n, " = ", 3))
        return 0;
    const char *p = at;
    while (p > line && isspace((unsigned char)p[-1]))
        p--;
    return p == line || p[-1] == '{' || p[-1] == ';';
}
/* int_hints.py int_use: the name at p, inside int() in a texel function's arguments or as a buffer index. */
static int int_use(const char *s, const char *p, size_t len) {
    if (p - s >= 5 && !strncmp(p - 5, ".d[((", 5))
        return 1;
    if (p - s < 4 || strncmp(p - 4, "int(", 4) || p[len] != ')' || (p - s > 4 && wordchar(p[-5])))
        return 0;
    static const char *const funcs[] = {"texelFetch(", "imageLoad(", "imageStore("};
    const char *from = p - 4;
    while (from > s && from[-1] != ';')
        from--;
    for (int k = 0; k < 3; k++) {
        const char *f = strstr(from, funcs[k]);
        if (f && f < p)
            return 1;
    }
    return 0;
}
static int braces(const char *s, size_t n) {
    int depth = 0;
    for (size_t k = 0; k < n; k++)
        depth += (s[k] == '{') - (s[k] == '}');
    return depth;
}
static uint64_t int_inputs(StBuilder *b, const char *src) {
    StLines lines = split_lines(b, src);
    uint64_t as_int = 0, other = 0;
    for (size_t j = 0; j < lines.n; j++) {
        const char *s = lines.v[j];
        while (isspace((unsigned char)*s))
            s++;
        int r = -1, loc = -1, comp = -1, end = 0;
        if (sscanf(s, "r%d = floatBitsToUint(in_attr%d[%d]);%n", &r, &loc, &comp, &end) != 3 || !end || r < 0 ||
            loc < 0 || loc >= 64)
            continue;
        char name[40];
        size_t len = (size_t)snprintf(name, sizeof(name), "r%d", r);
        uint64_t bit = UINT64_C(1) << loc;
        int depth = 0;
        for (size_t k = j + 1; k < lines.n; k++) {
            const char *later = lines.v[k], *before = later, *set = NULL;
            for (const char *p = later; !set && (p = strstr(p, name)); p++)
                if ((p == later || !wordchar(p[-1])) && lhs(later, p, name))
                    set = p;
            if (set) { /* what the statement reads: the line up to it, and its right side */
                const char *start = set, *right = set + len + 3, *semi = strchr(right, ';');
                while (start > later && isspace((unsigned char)start[-1]))
                    start--;
                if (start > later)
                    start--;
                before = F("%.*s%.*s", (int)(start - later), later, (int)(semi ? (size_t)(semi - right) : strlen(right)),
                           right);
            }
            for (const char *p = before; (p = strstr(p, name)); p++) {
                if ((p != before && wordchar(p[-1])) || wordchar(p[len]))
                    continue;
                if (int_use(before, p, len))
                    as_int |= bit;
                else
                    other |= bit;
            }
            if (set) {
                if (depth + braces(later, (size_t)(set - later) + len + 3) > 0)
                    other |= bit; /* a scoped overwrite may or may not execute */
                break;
            }
            depth += braces(later, strlen(later));
            if (depth < 0)
                depth = 0;
        }
    }
    return as_int & ~other;
}
static uint64_t raw_outputs(StBuilder *b, const char *src) {
    if (b->textures.n || b->images.n)
        return 0;
    StLines lines = split_lines(b, src);
    int inputs = 0;
    for (size_t k = 0; k < lines.n; k++) {
        const char *s = lines.v[k];
        int location = -1, end = 0;
        if (sscanf(s, "layout(location = %d)%n", &location, &end) != 1 || !end)
            continue;
        const char *p = s + end;
        if (!strncmp(p, " flat in ", 9)) {
            inputs++;
            continue;
        }
        if (!strncmp(p, " in ", 4))
            return 0;
    }
    if (!inputs)
        return 0;
    uint64_t mask = 0;
    for (const char *p = src; (p = strstr(p, "out_color")); p++) {
        if (p != src && wordchar(p[-1]))
            continue;
        char c = p[9];
        if (c >= '0' && c <= '9' && p[10] == '[')
            mask |= UINT64_C(1) << (c - '0');
    }
    return mask;
}
const char *st_int_hints(StBuilder *b, const char *src, const char *reflection) {
    uint64_t mask = 0;
    const char *key = NULL;
    if (EQ(b->stage, "vs")) {
        mask = int_inputs(b, src);
        key = "int_inputs";
    } else if (EQ(b->stage, "ps")) {
        mask = raw_outputs(b, src);
        key = "raw_outputs";
    }
    return mask ? st_json_add(b, reflection, key, F("%llu", (unsigned long long)mask)) : reflection;
}
