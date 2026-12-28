// The full-screen movies at the frame's own length (movie_rate.c, set movierate)
#pragma once
#include <stdint.h>

void movie_rate_host(uint64_t patch_page);   // register the set movierate host functions (patches.c)
