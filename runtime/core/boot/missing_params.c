// A parameter file the game does not have fails at once (patch set missparam, MKW_MISSING_PARAMS, all versions).
// As a course loads, the game looks up the ActorInfoGParam of each object placed on it, and for the common ones
// (CmnObj_Rock002_D_00 and the like) asks for a file that is not in the game: a leftover that the console's copy lacks
// too. It goes on without it, but each ask went through the loader's queue, to a file thread and back, with the resource
// manager's lock held, and a failure is not kept: 5,525 asks for 1,040 files, none of them there, from the start of the
// game to a race, a third of all the files it opens. In a 2-player load that took 21 s instead of 4-6, one of them was
// asked for 1,612 times at 2-3 ms each (02/01/2027, MKW_TRACE=fs).
//
// This stands in for the call that asks for the file (1.0.0's main+0x3cb35c): one that is in the RomFS, or in a mod's
// folder, or under any other name than a parameter's, loads as it did. For one that is not, the game gets the failure it
// would have got, with the error the loader gave the first time. MKW_MISSING_PARAMS=0 asks for all of them as the game does.
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "fs.h"
#include "host.h"
#include "platform.h"
#include "version.h"

// Neither as it is named nor compressed: the two suffixes the loader knows.
static int param_missing(const char *path) {
    static const char *const suffix[] = {"", ".zs", ".szs"};
    size_t n = path ? strlen(path) : 0;
    if (n < 12 || n > 400 || strncmp(path, "Gyml/", 5) || strcmp(path + n - 6, ".bgyml")) return 0;
    for (int i = 0; i < 3; i++) {
        char p[416];
        snprintf(p, sizeof p, "%s%s", path, suffix[i]);
        if (romfs_has_file(p)) return 0;
    }
    return 1;
}

// As the function it stands in for: x0 the load, x1 where its path's address is, x2 its options, x3 where the error goes.
void host_param_load(Cpu *c) {
    static int32_t known;   // 1: error is what the loader gives for a file that is not there; -1: it found one, never again
    static uint32_t error;
    uint64_t err = c->x[3];
    int missing = param_missing(*(const char *const *)(uintptr_t)c->x[1]);
    if (missing && err && __atomic_load_n(&known, __ATOMIC_ACQUIRE) > 0) {
        *(uint32_t *)(uintptr_t)err = error;
        c->x[0] = 0;
        return;
    }
    uint64_t got = rt_call(c, rt_main_addr(rt_version()->param_load), 4, c->x[0], c->x[1], c->x[2], c->x[3]);
    c->x[0] = got;
    if (!missing || !err || __atomic_load_n(&known, __ATOMIC_ACQUIRE)) return;
    static PlatMutex lock = PLAT_MUTEX_INIT;   // several threads load: the first to end says it
    plat_mutex_lock(&lock);
    if (!known) {
        if (!got) error = *(const uint32_t *)(uintptr_t)err;
        rt_log(got ? "patches: a parameter file that is not in the RomFS loaded: all are asked for (MKW_MISSING_PARAMS)"
                   : "patches: parameter files the game does not have fail at once, error %u (MKW_MISSING_PARAMS)", error);
        __atomic_store_n(&known, got ? -1 : 1, __ATOMIC_RELEASE);
    }
    plat_mutex_unlock(&lock);
}
