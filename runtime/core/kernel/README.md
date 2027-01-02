# runtime/core/kernel

Horizon kernel: handles, waits and threads, the virtual cores, fibers and system calls (SVCs).

| File | What it is |
|---|---|
| `kernel.c`, `kernel.h`, `kernel_int.h` | Horizon kernel: handles, waits, mutexes and threads (`kernel.c`; sleeps too short for the OS timer watch the clock and, on Windows with 4 processors or fewer, give theirs to a ready thread, `MKW_SLEEP_YIELD`); `kernel_int.h`, what its files share |
| `kernel_late.c` | The log's `late:` lines, every 5 minutes with late frames and at the exit: which of the game's functions its threads were in while a frame was past its time, the ones that ran alone by their milliseconds (`MKW_LATE_PROF=0` off): what a native version would shorten, from any player's log |
| `kernel_stop.c` | The log's `stop:` lines: a frame that has not ended after 700 ms, with the chain of waits from the thread that presents, the game's threads that wait for nothing and what the system says of every thread; `kernel_late.c`'s watch asks for them, and says when it did not run either (`MKW_LATE_PROF=0` off both) |
| `kernel_cores.c`, `kernel_preempt.c` | Switch 2's 6 virtual cores (one game thread per core, by priority; without them the game crashes, `MKW_FREE_CORES=1`; `MKW_CORE_NUM_GATE`, only for the threads that read their core number), what a long spin wait gives up when cores or processors run short (`MKW_SPIN`) and their asynchronous preemption |
| `kernel_prio.c` | The host priority of the game's threads: `MKW_LONG_PRIO` raises only those that run longest, `MKW_GUEST_PRIO` all (both off) |
| `kernel_svc.c`, `kernel_fiber.c`, `kernel_diag.c` | Thread and synchronization SVCs; fibers; scheduler diagnostics (`MKW_TRACE=sched`, `MKW_CRIT`, `MKW_CORE_DIAG`) |
| `svc.c` | System calls (SVCs); the service message ones (`0x1F`, `0x21`, `0x22`) stop with their name: there are no console services, the SDK is replaced by name |
