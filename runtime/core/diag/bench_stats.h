// The benchmark's numbers from its frame intervals (benchmark.c), apart so that a test runs them.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    double fps, low1, low01;   // the mean, and the rate of the best of the slowest 1 % and 0.1 % (perf_lows.c's rule)
    double p99_ms, worst_ms;
    uint32_t hitches;          // frames over 50 ms that also take three medians: a slow PC's every frame is none
    double seconds;
} BenchStats;

static int bench_cmp(const void *a, const void *b) {
    const uint32_t x = *(const uint32_t *)a, y = *(const uint32_t *)b;
    return (x > y) - (x < y);
}

// us: n intervals in microseconds, sorted here. 0 when there are none.
static inline int bench_stats(uint32_t *us, uint32_t n, BenchStats *s) {
    memset(s, 0, sizeof *s);
    if (!n) return 0;
    qsort(us, n, sizeof *us, bench_cmp);
    uint64_t sum = 0;
    const uint32_t median = us[n / 2];
    for (uint32_t i = 0; i < n; i++) {
        sum += us[i];
        s->hitches += us[i] > 50000 && us[i] > 3ull * median;
    }
    const uint32_t k1 = n / 100 ? n / 100 : 1, k01 = n / 1000 ? n / 1000 : 1;
    s->seconds = (double)sum / 1e6;
    s->fps = sum ? n * 1e6 / (double)sum : 0;
    s->low1 = us[n - k1] ? 1e6 / us[n - k1] : 0;
    s->low01 = us[n - k01] ? 1e6 / us[n - k01] : 0;
    s->p99_ms = us[n - k1] / 1e3;
    s->worst_ms = us[n - 1] / 1e3;
    return 1;
}
