// MKW_MEM_SAMPLE="NAME=ADDR:TYPE;..." (a diagnostic, default none): values of the game's memory, read at every present, and
// every 60 frames one line with each one's mean, least, most and how many of those frames changed it. ADDR as in
// tools/run/livemem.py: hex or main+0xOFF, then any number of ->OFF (the pointer there, OFF added). TYPE: f32, u32, i32.
//
// Why: what the game itself concludes (its dynamic resolution's scale, the GPU load it measured) decides what a frame
// costs, and from outside it is only guessed at by the frames' sizes. livemem.py reads a live run once, on Linux, through
// ptrace; this follows a value over a race, on Windows too, where the cards that show it are.
//   MKW_MEM_SAMPLE='gpu=main+0x33dda10->0xc:f32;scale=main+0x33ddae0->0x68->0x28:f32'   (1.0.0)
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "host.h"
#include "prof.h"
#include "platform/platform.h"

#define VALUES 16
#define STEPS 6
#define EVERY 60
typedef struct {
    char name[24], type;       // 'f', 'u', 'i'
    uint64_t at, off[STEPS];   // the first address, then what is added to each pointer
    int steps;
    double sum, lo, hi, last;
    unsigned n, changed;
} Value;
static Value val[VALUES];
static int nval = -1;

static int value_parse(Value *v, const char *s, const char *end, uint64_t main_base) {
    const char *eq = memchr(s, '=', (size_t)(end - s));
    if (!eq || eq == s || (size_t)(eq - s) >= sizeof v->name) return 0;
    memset(v, 0, sizeof *v);
    memcpy(v->name, s, (size_t)(eq - s));
    char *p = (char *)eq + 1;
    int rel = !strncmp(p, "main+", 5);
    v->at = strtoull(p + (rel ? 5 : 0), &p, 16) + (rel ? main_base : 0);
    while (!strncmp(p, "->", 2)) {
        if (v->steps == STEPS) return 0;
        v->off[v->steps++] = strtoull(p + 2, &p, 16);
    }
    if (strncmp(p, ":f32", 4) && strncmp(p, ":u32", 4) && strncmp(p, ":i32", 4)) return 0;
    v->type = p[1];
    return p + 4 == end;
}

static int value_read(const Value *v, double *out) {
    uint64_t a = v->at;
    for (int i = 0; i < v->steps; i++) {
        if (!plat_mem_readable(a, 8)) return 0;
        memcpy(&a, (const void *)(uintptr_t)a, 8);
        if (!a) return 0;
        a += v->off[i];
    }
    uint32_t w;
    float f;
    if (!plat_mem_readable(a, 4)) return 0;
    memcpy(&w, (const void *)(uintptr_t)a, 4);
    memcpy(&f, &w, 4);
    *out = v->type == 'f' ? (double)f : v->type == 'i' ? (double)(int32_t)w : (double)w;
    return 1;
}

static void setup(void) {
    nval = 0;
    const char *s = cfg_get("MKW_MEM_SAMPLE");
    while (s && *s) {
        const char *end = s + strcspn(s, ";");
        if (nval == VALUES) rt_fatal("memsample: more than %d values (MKW_MEM_SAMPLE)", VALUES);
        if (!value_parse(&val[nval++], s, end, ldr_module(0)->base))
            rt_fatal("memsample: not NAME=ADDR:f32|u32|i32: %.*s (MKW_MEM_SAMPLE)", (int)(end - s), s);
        s = *end ? end + 1 : end;
    }
}

void memsample_frame(uint64_t frame) {
    if (nval < 0) setup();
    if (!nval) return;
    for (int i = 0; i < nval; i++) {
        Value *v = &val[i];
        double x;
        if (!value_read(v, &x)) continue;
        if (!v->n || x < v->lo) v->lo = x;
        if (!v->n || x > v->hi) v->hi = x;
        v->changed += x != v->last;
        v->last = x, v->sum += x, v->n++;
    }
    if (frame % EVERY) return;
    char line[1024];
    int at = 0;
    for (int i = 0; i < nval; i++) {
        Value *v = &val[i];
        if (v->n)
            at += snprintf(line + at, sizeof line - (size_t)at, "%s %s %.4g (%.4g to %.4g, %u changes)", i ? ";" : "", v->name,
                           v->sum / v->n, v->lo, v->hi, v->changed);
        else
            at += snprintf(line + at, sizeof line - (size_t)at, "%s %s not there", i ? ";" : "", v->name);
        if (at >= (int)sizeof line) at = (int)sizeof line - 1;
        v->sum = 0, v->n = v->changed = 0;
    }
    rt_log("memsample: frame %llu:%s", (unsigned long long)frame, line);
}
