// What the system has this process's threads doing, for the log's lines about a frame that stands still (kernel_late.c,
// kernel_stop.c): running, ready with no processor for them, or waiting and for what. From NtQuerySystemInformation, which
// lists every thread of the machine: milliseconds, never for a frame in time.
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <windows.h>

#include "platform.h"
#include "win32_int.h"

// SystemProcessInformation (Geoff Chappell, KSYSTEM_THREAD_INFORMATION): a process's threads follow its 0x100 bytes.
typedef struct {
    LARGE_INTEGER kernel, user, created;
    ULONG wait_time;
    PVOID start;
    HANDLE pid, tid;
    LONG priority, base;
    ULONG switches, state, reason;
} SysThread;
typedef struct { ULONG next, threads; } SysProcess;   // and more, the pid at 0x50
#define SYS_PROCESS_BYTES 0x100
#define SYS_PROCESS_PID 0x50
enum { ST_READY = 1, ST_RUNNING = 2, ST_WAITING = 5, ST_DEFERRED_READY = 7 };   // KTHREAD_STATE

static const char *wait_name(ULONG reason) {   // KWAIT_REASON; from 7 on, the same waits inside the kernel
    switch (reason) {
    case 0: case 7: return "inside the kernel or a driver (a file or a page being read, among others)";
    case 37: return "for another thread (a lock of ours or the C library's)";
    case 1: case 8: return "for a free page of memory";
    case 2: case 9: return "for a page from the disk";
    case 5: case 12: return "suspended";
    case 18: return "for the process's address space (WrVirtualMemory)";
    case 22: case 23: case 24: case 25: case 30: case 31: return "for a lock of the kernel";
    default: return "";
    }
}

// This process's threads, in a buffer to free; NULL when the system does not say.
static uint8_t *own_threads(const SysThread **th, ULONG *n) {
    typedef LONG(NTAPI * Query)(int, void *, ULONG, ULONG *);
    Query query = (Query)(void *)GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "NtQuerySystemInformation");
    HANDLE pid = (HANDLE)(uintptr_t)GetCurrentProcessId();
    ULONG size = 4u << 20;
    uint8_t *buf = query ? malloc(size) : NULL;
    if (!buf || query(5, buf, size, &size) < 0) {
        free(buf);
        return NULL;
    }
    const uint8_t *p = buf;
    while (*(const HANDLE *)(p + SYS_PROCESS_PID) != pid && ((const SysProcess *)p)->next)
        p += ((const SysProcess *)p)->next;
    *th = (const SysThread *)(p + SYS_PROCESS_BYTES), *n = ((const SysProcess *)p)->threads;
    return buf;
}

int win32_thread_doing(DWORD tid, char *out, size_t cap) {
    const SysThread *th = NULL;
    ULONG n = 0;
    int found = 0;
    uint8_t *buf = own_threads(&th, &n);
    for (ULONG i = 0; i < n && !found; i++) {
        if (th[i].tid != (HANDLE)(uintptr_t)tid) continue;
        found = 1;
        if (th[i].state == ST_WAITING) snprintf(out, cap, "waiting, reason %lu %s", th[i].reason, wait_name(th[i].reason));
        else snprintf(out, cap, "%s, priority %ld", th[i].state == ST_RUNNING ? "running"
                      : th[i].state == ST_READY || th[i].state == ST_DEFERRED_READY ? "ready, no processor for it"
                      : "about to run", th[i].priority);
    }
    free(buf);
    return found;
}

// Asleep, in a queue of work, or waiting for a thread of ours that will wake it.
static int idle(ULONG reason) { return reason == 4 || reason == 11 || reason == 15 || reason == 37; }

int plat_threads_doing(char *out, size_t cap) {
    const SysThread *th = NULL;
    ULONG n = 0;
    uint8_t *buf = own_threads(&th, &n);
    size_t at = 0;
    out[0] = 0;
    for (ULONG i = 0; i < n && at < cap; i++) {
        DWORD tid = (DWORD)(uintptr_t)th[i].tid;
        int waits = th[i].state == ST_WAITING;
        char name[32] = "";
        if (tid == GetCurrentThreadId() || (waits && idle(th[i].reason))) continue;
        HANDLE h = OpenThread(THREAD_QUERY_LIMITED_INFORMATION, FALSE, tid);
        if (h) win32_name_of(h, name, sizeof name), CloseHandle(h);
        if (!*name && waits && (th[i].reason == 6 || th[i].reason == 13)) continue;   // a library's, waiting for an event
        at += (size_t)snprintf(out + at, cap - at, "%s%s ", at ? "; " : "", *name ? name : "unnamed");
        if (at >= cap) break;
        if (waits) at += (size_t)snprintf(out + at, cap - at, "waits (%lu)", th[i].reason);
        else at += (size_t)snprintf(out + at, cap - at, "%s", th[i].state == ST_RUNNING ? "runs" : "has no processor");
    }
    free(buf);
    return out[0] != 0;
}
