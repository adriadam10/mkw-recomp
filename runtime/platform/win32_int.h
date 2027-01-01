// What the parts of the Windows platform layer share (win32.c, win32_fs.c, win32_mem.c, win32_sys.c, win32_load.c,
// win32_stack.c), and the thread walk for the sampling profiler (runtime/core/diag/prof_win.c).
#pragma once
#include <stdint.h>
#include <windows.h>

#define WPATH 2048   // wide-character path buffers

int widen(const char *s, wchar_t *w, int cap);   // win32_fs.c: UTF-8 to UTF-16; 0 (and an empty w) when it fails

void win32_stack_init(void);     // win32_stack.c: a stack that cannot grow waits for memory
void win32_stack_thread(void);   // the same: called by each thread and fiber of ours as it starts

HANDLE win32_next_thread(HANDLE prev, DWORD access);   // win32_load.c: walks the live threads; closes prev

static inline uint64_t ft64(FILETIME f) { return (uint64_t)f.dwHighDateTime << 32 | f.dwLowDateTime; }
