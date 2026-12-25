// Windows: a thread's stack that cannot grow because the system is out of commit (RAM plus the page file).
// A stack is reserved whole (256 MiB for a guest thread, HOST_STACK) and committed page by page as it is used. When
// Windows cannot commit the next page it raises STATUS_STACK_OVERFLOW with the stack nearly empty, and the game ended as
// if by endless recursion. plat_mem_commit's wait (win32_mem.c) never sees that refusal, as no call of ours asked. The
// handler here waits the same 5 s for memory and lets the thread go on. Checked on Windows (test_win32_stack.py).
// The case and the need to answer it were learned from Longshot (GPL-3.0: the idea only, no code).
#include <windows.h>

#include "platform.h"

#include "win32_int.h"

void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));   // core/base/host.h

#define PAGE 0x1000u
#define ROOM 0x10000u        // committed at once below the stack; under twice this left of the reservation, it is used up
#define SPARE (1u << 20)     // committed at the start, given back for the ROOM of a report when no memory came
#define STACK_WAIT_MS 5000   // as COMMIT_WAIT_MS
// Kept committed below each stack of ours, for the exception itself: Windows writes the thread's registers on the stack
// before any handler runs, and with less of the last page left than they take the process ended there (an access
// violation with nothing in the log, on some of the CI's machines and not on others, 25/12/2026).
#define GUARANTEE 0x8000u

static void *volatile spare;
static volatile LONG waits;

// Until ROOM is committed there may be under a page of stack left: only system calls here, no log line (2 KiB of buffer).
// The pages are committed as guard pages, which Windows turns into stack one by one, moving the thread's limit itself.
static LONG CALLBACK stack_veh(EXCEPTION_POINTERS *ep) {
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_STACK_OVERFLOW) return EXCEPTION_CONTINUE_SEARCH;
    MEMORY_BASIC_INFORMATION m;
    char *low = (char *)((uintptr_t)&m & ~(uintptr_t)(PAGE - 1));   // down to the last committed page
    for (;; low -= PAGE) {
        if (!VirtualQuery(low - PAGE, &m, sizeof m)) return EXCEPTION_CONTINUE_SEARCH;
        if (m.State != MEM_COMMIT) break;
    }
    size_t left = (size_t)(low - (char *)m.AllocationBase);
    if (m.State != MEM_RESERVE || left < 2 * ROOM) return EXCEPTION_CONTINUE_SEARCH;   // a stack really used up
    int ms = 0, gave_up = 0;
    while (!VirtualAlloc(low - ROOM, ROOM, MEM_COMMIT, PAGE_READWRITE | PAGE_GUARD)) {
        DWORD e = GetLastError();
        if (gave_up || (e != ERROR_COMMITMENT_LIMIT && e != ERROR_NOT_ENOUGH_MEMORY)) return EXCEPTION_CONTINUE_SEARCH;
        if (ms < STACK_WAIT_MS) {
            Sleep(50);
            ms += 50;
            continue;
        }
        void *s = InterlockedExchangePointer(&spare, NULL);
        if (!s) return EXCEPTION_CONTINUE_SEARCH;
        VirtualFree(s, 0, MEM_RELEASE);
        gave_up = 1;
    }
    if (gave_up) {
        rt_log("platform: Windows was out of memory for %d ms (RAM plus the page file): a thread's stack could not grow, "
               "with %llu KiB of it unused", ms, (unsigned long long)(left >> 10));
        return EXCEPTION_CONTINUE_SEARCH;   // the crash report, which has room now
    }
    if (InterlockedIncrement(&waits) <= 16)
        rt_log("platform: Windows was out of memory for a thread's stack for %d ms, then gave it: the page file grew or a "
               "program closed", ms);
    return EXCEPTION_CONTINUE_EXECUTION;
}

void win32_stack_thread(void) {
    ULONG n = GUARANTEE;
    SetThreadStackGuarantee(&n);
}

void win32_stack_init(void) {
    win32_stack_thread();
    static volatile LONG done;
    if (InterlockedExchange(&done, 1)) return;
    spare = VirtualAlloc(NULL, SPARE, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE);
    AddVectoredExceptionHandler(1, stack_veh);
}
