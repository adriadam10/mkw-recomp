"""When the GPU hang report comes (hang_ns in runtime/gfx/vk/device/vk_sync.c), cut from the real source with the
amdgpu parameter file scripted: on amdgpu after two fifths of its lockup_timeout, at least 1 s, so the report comes
before the kernel resets the GPU (6d34e070, a9c89265: a 5 s report lost that race on the Steam Deck's 5 s timeout);
after 1 s when the parameter is unavailable or 0 (the kernel default, 2 s upstream, 10 s on older kernels: 2fd81d0d);
5 s elsewhere and with no kernel timeout (-1); MKW_GPU_HANG_MS sets it.

And when a submission was seen done (vk_sync_done_at), which the present thread asks for the frame it shows: the moment
the completion thread found it, 0 before that, and never an earlier one for a submission long past.
submit_waits and part_defer: a submission waits for the sparse binds before it and for the texture queue's batch whose
textures it uses first (vk_upq.c), both when there are both, and a part sent later by the submit thread keeps them.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_sync.py
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/device/vk_sync.c"

HARNESS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef struct { struct { uint32_t vendorID; } props; } VkCtx;
static const char *cfg_get(const char *k) { return getenv(k); }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static FILE *test_fopen(const char *path, const char *mode) {   // the sysfs parameter, from TEST_LOCKUP's file
    (void)path;
    const char *f = getenv("TEST_LOCKUP");
    return f ? fopen(f, mode) : NULL;
}
#define fopen test_fopen
#include "hang.inc"
#undef fopen

int main(int argc, char **argv) {
    VkCtx c = {{(uint32_t)strtoul(argv[1], 0, 0)}};
    printf("%llu\n", (unsigned long long)(hang_ns(&c) / 1000000));
    return 0;
}
"""

LINUX = sys.platform.startswith("linux")


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"hang.inc": srccut.function(SOURCE, "static uint64_t hang_ns(")}
    return srccut.build(
        tmp_path_factory.mktemp("vk_sync"),
        HARNESS,
        cuts,
        flags=("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function"),
    )


def hang_ms(exe: Path, vendor: str, lockup: str | None, tmp: Path, **env: str) -> int:
    clean = {k: v for k, v in os.environ.items() if not k.startswith(("MKW_", "TEST_"))}
    if lockup is not None:
        (tmp / "lockup").write_text(lockup)
        env["TEST_LOCKUP"] = str(tmp / "lockup")
    r = subprocess.run([str(exe), vendor], capture_output=True, text=True, timeout=30, env={**clean, **env})
    assert r.returncode == 0, r.stderr
    return int(r.stdout)


@pytest.mark.parametrize(("lockup", "ms"), [
    ("5000,10000,10000,10000\n", 2000),   # the Steam Deck's SteamOS
    ("10000", 4000),
    ("2000", 1000),                       # two fifths under 1 s: 1 s
    ("20000", 5000),                      # past 5 s: 5 s
    ("0", 1000),                          # the kernel default, unknown
    ("", 1000),                           # unreadable
    (None, 1000),                         # no amdgpu parameter file
    ("-1", 5000),                         # no kernel timeout
])  # fmt: skip
def test_amdgpu(exe: Path, tmp_path: Path, lockup: str | None, ms: int) -> None:
    assert hang_ms(exe, "0x1002", lockup, tmp_path) == (ms if LINUX else 5000)


def test_other_gpus_and_setting(exe: Path, tmp_path: Path) -> None:
    assert hang_ms(exe, "0x10de", "2000", tmp_path) == 5000
    assert hang_ms(exe, "0x1002", "5000", tmp_path, MKW_GPU_HANG_MS="7000") == 7000
    assert hang_ms(exe, "0x10de", None, tmp_path, MKW_GPU_HANG_MS="0") == 0


DONE_AT = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>

static uint64_t done, now;
static uint64_t kern_now_ns(void) { return now; }
static uint64_t vk_sync_fence_done(void) { return done; }
#include "done_at.inc"

static void reach(uint64_t reached, uint64_t at) {
    now = at;
#include "reach.inc"
}

int main(void) {
    assert(!vk_sync_done_at(1));
    reach(1, 1000);
    assert(vk_sync_done_at(1) == 1000 && !vk_sync_done_at(2));
    reach(4, 2000);   // three at one look
    assert(vk_sync_done_at(1) == 1000 && vk_sync_done_at(2) == 2000 && vk_sync_done_at(4) == 2000);
    for (uint64_t v = 5; v <= 300; v++) {
        reach(v, 1000 * v);
        for (uint64_t w = 5; w <= v; w++) {
            uint64_t t = vk_sync_done_at(w);
            assert(t >= 1000 * w && t <= now);                  // never before it was done
            assert(v - w >= DONE_AT_N || t == 1000 * w);        // and its own moment while it is kept
        }
        assert(!vk_sync_done_at(v + 1));
    }
    reach(1000, 5000000);   // more at one look than are kept
    assert(vk_sync_done_at(301) == 5000000 && vk_sync_done_at(1000) == 5000000);
    puts("ok");
    return 0;
}
"""


WAITS = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uintptr_t VkSemaphore;
typedef struct { int sType; const void *pNext; VkSemaphore semaphore; uint64_t value; uint64_t stageMask; } VkSemaphoreSubmitInfo;
typedef struct { int sType; } VkCommandBufferSubmitInfo;
typedef struct { int sType; const VkSemaphoreSubmitInfo *pWaitSemaphoreInfos; uint32_t waitSemaphoreInfoCount;
                 const VkCommandBufferSubmitInfo *pCommandBufferInfos; uint32_t commandBufferInfoCount;
                 const VkSemaphoreSubmitInfo *pSignalSemaphoreInfos; uint32_t signalSemaphoreInfoCount; } VkSubmitInfo2;
typedef struct { VkSemaphore wsem, ssem; uint64_t wait, signal; } VkSparseOrder;
enum { VK_STRUCTURE_TYPE_SEMAPHORE_SUBMIT_INFO, VK_SPLIT_EXTRA = 2 };
#define VK_PIPELINE_STAGE_2_ALL_COMMANDS_BIT 1ull
typedef int PlatMutex, PlatCond, PlatThread;
#define PLAT_MUTEX_INIT 0
#define PLAT_COND_INIT 0
static uint64_t tex_batch;
static int vk_upq_on(void) { return tex_batch != 0; }
static int vk_upq_take(VkSemaphoreSubmitInfo *w) {
    if (tex_batch == 1) return 0;   // waited for already
    return *w = (VkSemaphoreSubmitInfo){.semaphore = 7, .value = tex_batch}, 1;
}
static uint64_t kern_now_ns(void) { return 1; }
static void rt_fatal(const char *f, ...) { (void)f; abort(); }
static PlatThread thr;
static PlatThread *plat_thread_new(void (*fn)(void *), void *a, const char *n) { (void)fn, (void)a, (void)n; return &thr; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_signal(PlatCond *c) { (void)c; }
static void vk_sync_parts_flush(void) {}
static void submit_main(void *a) { (void)a; }
#include "pend.inc"
#include "waits.inc"
int main(int argc, char **argv) {   // the binds' semaphore to wait for, its value, the one to signal, the texture batch
    (void)argc;
    VkSparseOrder so = {.wsem = (VkSemaphore)atoi(argv[1]), .wait = strtoull(argv[2], 0, 10), .ssem = (VkSemaphore)atoi(argv[3]), .signal = 9};
    tex_batch = strtoull(argv[4], 0, 10);
    {
        VkSemaphoreSubmitInfo w[2], sig[2] = {{0}};
        VkCommandBufferSubmitInfo cb = {0};
        VkSubmitInfo2 si = {.signalSemaphoreInfoCount = 1};
        submit_waits(&si, w, &so);
        part_defer(&si, &cb, 1, sig, 1);
        memset(w, 0xee, sizeof w);   // the caller's are gone when the part is sent
    }
    const VkSubmitInfo2 *si = &parts[0].si;
    for (uint32_t i = 0; i < si->waitSemaphoreInfoCount; i++)
        printf("%d:%d ", (int)si->pWaitSemaphoreInfos[i].semaphore, (int)si->pWaitSemaphoreInfos[i].value);
    return 0;
}
"""


def test_the_moment_a_submission_was_seen_done(tmp_path: Path) -> None:
    cuts = {
        "done_at.inc": srccut.between(SOURCE, "#define DONE_AT_N", "static void completion_main(void *arg) {"),
        "reach.inc": srccut.between(SOURCE, "uint64_t was = done;", "plat_cond_broadcast(&cv_done);"),
    }
    r = srccut.run(srccut.build(tmp_path, DONE_AT, cuts, flags=("-std=gnu11", "-Wall", "-Werror")))
    assert r.returncode == 0 and r.stdout == "ok\n", r.stderr


@pytest.mark.parametrize(
    ("binds", "textures", "waits"),
    [
        (("0", "0", "0"), "0", ""),
        (("5", "3", "5"), "0", "5:3"),
        (("5", "0", "5"), "0", ""),  # the first bind of all: nothing before it
        (("5", "0", "6"), "0", "5:0"),
        (("0", "0", "0"), "4", "7:4"),
        (("5", "3", "5"), "4", "5:3 7:4"),
        (("5", "3", "5"), "1", "5:3"),
    ],
)
def test_what_a_submission_waits_for(
    tmp_path_factory: pytest.TempPathFactory, binds: tuple[str, ...], textures: str, waits: str
) -> None:
    pend = srccut.between(
        SOURCE, "typedef struct {\n    // The prologue, the part's own buffer", "static _Thread_local int in_flush"
    )
    cuts = {
        "pend.inc": pend.replace("static int submit_on = -1;\n", ""),
        "waits.inc": srccut.function(SOURCE, "static void submit_waits(")
        + srccut.function(SOURCE, "static void part_defer("),
    }
    exe = srccut.build(tmp_path_factory.mktemp("waits"), WAITS, cuts)
    r = srccut.run(exe, *binds, textures)
    assert r.returncode == 0 and r.stdout.strip() == waits, r.stderr
