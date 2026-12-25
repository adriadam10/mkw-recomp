// The harness of test_win32_stack.py: runtime/platform/win32_stack.c as a whole, against the real Win32. A job limits
// what this process may commit, which refuses a stack page with the same error as a full page file.
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "win32_stack.c"

void rt_log(const char *fmt, ...) {
    char b[2048];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(b, sizeof b, fmt, ap);
    va_end(ap);
    printf("log %s\n", b);
    fflush(stdout);
}

static char *ballast[4096];
static int nballast;
static HANDLE full;
static int guarded, offset;

static LONG CALLBACK report(EXCEPTION_POINTERS *ep) {   // as crash_veh: last, and it needs stack
    if (ep->ExceptionRecord->ExceptionCode != EXCEPTION_STACK_OVERFLOW) return EXCEPTION_CONTINUE_SEARCH;
    volatile char big[12000];
    memset((char *)big, 1, sizeof big);
    printf("report stack overflow\n");
    fflush(stdout);
    ExitProcess(71);
}

// Frames of nearly a page: the stack runs out with little of its last page left, too little for Windows to report an
// exception on (its record of the registers alone takes 2-3 KiB, more with AVX-512: the CI's machines differ).
static __attribute__((noinline)) int deep(int n) {
    volatile char b[3600];
    b[0] = (char)n;
    return n <= 0 ? b[0] : deep(n - 1) + b[0];
}

static DWORD WINAPI worker(LPVOID forever) {
    if (guarded) win32_stack_thread();
    WaitForSingleObject(full, INFINITE);
    volatile char *shift = __builtin_alloca(offset);   // where in its page the stack runs out
    shift[0] = 0;
    deep(forever ? 1 << 30 : 600);   // 2 MB of stack, or all of it
    printf("done\n");
    fflush(stdout);
    return 0;
}

static DWORD WINAPI giver(LPVOID p) {
    (void)p;
    WaitForSingleObject(full, INFINITE);
    Sleep(300);
    for (int i = 0; i < nballast; i++) VirtualFree(ballast[i], 0, MEM_RELEASE);
    return 0;
}

int main(int argc, char **argv) {
    const char *mode = argc > 1 ? argv[1] : "gives";
    printf("start\n");
    fflush(stdout);
    offset = argc > 2 ? atoi(argv[2]) : 16;
    guarded = strcmp(mode, "without") != 0;
    if (strcmp(mode, "without")) win32_stack_init();
    AddVectoredExceptionHandler(0, report);
    SetErrorMode(SEM_NOGPFAULTERRORBOX | SEM_FAILCRITICALERRORS);
    full = CreateEventW(NULL, TRUE, FALSE, NULL);
    HANDLE w = CreateThread(NULL, 64u << 20, worker, !strcmp(mode, "endless") ? &full : NULL,
                            STACK_SIZE_PARAM_IS_A_RESERVATION, NULL);
    if (strcmp(mode, "never")) CreateThread(NULL, 0, giver, NULL, 0, NULL);
    Sleep(100);
    if (strcmp(mode, "endless")) {
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION l = {0};
        l.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_PROCESS_MEMORY;
        l.ProcessMemoryLimit = 128u << 20;
        HANDLE job = CreateJobObjectW(NULL, NULL);
        if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &l, sizeof l) ||
            !AssignProcessToJobObject(job, GetCurrentProcess()))
            return printf("no job %lu\n", GetLastError()), 2;
        for (size_t n = 1u << 20; n >= PAGE; n /= 2)
            while (nballast < 4096 && (ballast[nballast] = VirtualAlloc(NULL, n, MEM_RESERVE | MEM_COMMIT, PAGE_READWRITE)))
                nballast++;
        if (nballast == 4096) return printf("no limit\n"), 3;   // Wine keeps none
    }
    SetEvent(full);
    WaitForSingleObject(w, INFINITE);
    return 0;
}
