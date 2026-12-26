"""Whether FSR 3.1 is there (runtime/gfx/vk/exec/vk_tmp_ffx.cpp vk_tmp_ffx_load), cut from the source on the path Windows
takes, with a scripted DLL and device:

- asked before the device exists (the start screen's Graphics page, the 3D resolution written at start), it answers for
  the DLL alone instead of reading a device that is not there: every such start with FSR picked crashed (c2548603).
- Intel's frozen driver is asked about once the device exists, also when the DLL's answer is already known; naming a
  library (MKW_FFX_LIBRARY) skips that, and the log says it once.
- the menu's thread and the replay's both ask: the one that comes while the DLL is loading gets its answer, not "none".

Usage: uv run pytest tests/runtime/gfx/vk/exec/test_vk_tmp_ffx_load.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/vk/exec/vk_tmp_ffx.cpp"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
typedef HANDLE Thread;
static DWORD WINAPI entry(void *f) { ((void (*)(void))f)(); return 0; }
static Thread start(void (*f)(void)) { return CreateThread(NULL, 0, entry, (void *)f, 0, NULL); }
static void join(Thread t) { WaitForSingleObject(t, INFINITE); }
static void ms(int n) { Sleep((DWORD)n); }
#else
#include <pthread.h>
#include <time.h>
typedef void *HMODULE;
typedef unsigned long DWORD;
#define MAX_PATH 260
#define GetLastError() 126ul
typedef pthread_t Thread;
static void *entry(void *f) { ((void (*)(void))f)(); return NULL; }
static Thread start(void (*f)(void)) { pthread_t t; pthread_create(&t, NULL, entry, (void *)f); return t; }
static void join(Thread t) { pthread_join(t, NULL); }
static void ms(int n) { timespec s = {0, n * 1000000L}; nanosleep(&s, NULL); }
#undef __linux__
#define _WIN32 1
#endif

typedef struct { int state; } PlatOnce;   // platform.h's: one caller runs fn, the others wait for it
#define PLAT_ONCE_INIT {0}
extern "C" void plat_once(PlatOnce *o, void (*fn)(void *), void *arg) {
    int none = 0;
    if (__atomic_compare_exchange_n(&o->state, &none, 1, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        fn(arg);
        __atomic_store_n(&o->state, 2, __ATOMIC_RELEASE);
    }
    while (__atomic_load_n(&o->state, __ATOMIC_ACQUIRE) != 2) ms(1);
}

typedef struct { uint32_t vendorID, apiVersion; } VkPhysicalDeviceProperties;
#define VK_MAKE_API_VERSION(v, ma, mi, p) ((uint32_t)(v) << 29 | (uint32_t)(ma) << 22 | (uint32_t)(mi) << 12 | (uint32_t)(p))
typedef struct { char before[4096]; VkPhysicalDeviceProperties props; } VkCtx;
static VkCtx device;
static int have_device, loads, said, slow_ms, have_dll = 1;
static const char *library;
extern "C" VkCtx *vk_ctx(void) { return have_device ? &device : NULL; }
extern "C" const char *cfg_get(const char *k) { return strcmp(k, "MKW_FFX_LIBRARY") ? NULL : library; }
extern "C" void rt_log(const char *f, ...) { said += strstr(f, "Intel") != NULL; }
extern "C" int vk_tmp_fsr3_sdk_load(void) { return 0; }

struct FfxApi { void *lib; int tried, ok, legacy; char path[1024]; };
static FfxApi A;
static void load_api_exports(FfxApi &api, HMODULE m) { api.ok = m != NULL; }
static DWORD fake_module(void *, char *path, DWORD) { return (DWORD)snprintf(path, MAX_PATH, "C:\\mkw\\mkw.exe"); }
static HMODULE fake_load(const char *) {
    __atomic_fetch_add(&loads, 1, __ATOMIC_RELAXED);
    ms(slow_ms);
    return have_dll ? (HMODULE)&device : NULL;
}
#define GetModuleFileNameA fake_module
#define LoadLibraryA fake_load
#include "frozen.inc"
#include "load.inc"

static int first, second;
static void ask_first(void) { first = vk_tmp_ffx_load(); }
static void ask_second(void) { second = vk_tmp_ffx_load(); }

int main(int argc, char **argv) {   // WHAT [the library MKW_FFX_LIBRARY names]
    const char *what = argv[1];
    library = argc > 2 ? argv[2] : NULL;
    device.props = {0x8086, VK_MAKE_API_VERSION(0, 1, 3, 215)};   // HD 630, Intel's last driver for it (#1371)
    if (!strcmp(what, "no_dll")) have_dll = 0;
    if (!strcmp(what, "nvidia")) device.props = {0x10de, VK_MAKE_API_VERSION(0, 1, 4, 325)};
    if (!strcmp(what, "race")) {
        slow_ms = 200, have_device = 1, device.props.vendorID = 0x10de;
        Thread a = start(ask_first);
        while (!__atomic_load_n(&loads, __ATOMIC_ACQUIRE)) ms(1);
        Thread b = start(ask_second);
        join(a), join(b);
        printf("first %d second %d loads %d\n", first, second, loads);
        return 0;
    }
    int before = vk_tmp_ffx_load();
    have_device = 1;
    int after = vk_tmp_ffx_load();
    after += vk_tmp_ffx_load();   // asked again: the same answer, said once
    printf("before %d after %d said %d\n", before, after / 2, said);
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "frozen.inc": srccut.function(ROOT / "runtime/gfx/vk/device/vk.h", "static inline int vk_intel_frozen("),
        "load.inc": srccut.between(SOURCE, "static void library_load(", 'extern "C" int vk_tmp_ffx_upscale('),
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    return srccut.build(tmp_path_factory.mktemp("ffx_load"), HARNESS, cuts, flags=flags)


def ask(exe: Path, *args: str) -> str:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, f"exit {r.returncode:#x}: {r.stdout}{r.stderr}"
    return r.stdout.strip()


def test_asked_before_the_device_it_answers_for_the_dll(exe: Path) -> None:
    assert ask(exe, "nvidia") == "before 1 after 1 said 0"
    assert ask(exe, "no_dll") == "before 0 after 0 said 0"


def test_intels_frozen_driver_is_known_once_the_device_exists(exe: Path) -> None:
    assert ask(exe, "intel") == "before 1 after 0 said 1"


def test_a_named_library_runs_on_it_all_the_same(exe: Path) -> None:
    assert ask(exe, "intel", "D:\\ffx\\test.dll") == "before 1 after 1 said 0"


def test_a_second_thread_waits_for_the_first_ones_answer(exe: Path) -> None:
    assert ask(exe, "race") == "first 1 second 1 loads 1"
