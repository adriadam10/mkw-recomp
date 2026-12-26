// Benchmark (benchmark.c): the same stretch of the same race, as fast as the PC draws it, and its numbers in a text.
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

int bench_on(void);                    // this run is a benchmark (MKW_BENCHMARK=1, --benchmark)
void bench_ask(int yes);               // the start screen: what its Play starts is a benchmark, or a normal game again
void bench_env(void);                  // before the settings are read: what the run needs, over the player's own
void bench_env_clear(void);            // before the start screen starts again from this process's environment
void bench_frame(uint64_t interval_ns);   // each present
// The newest result's text and its first figures ("52.3 fps, 1 % low 41.0"); 0 when there is none.
int bench_last(char *text, size_t n, char *line, size_t line_n);

#ifdef __cplusplus
}
#endif
