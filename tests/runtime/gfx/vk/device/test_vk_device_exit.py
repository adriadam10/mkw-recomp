"""The wait before Linux exits (runtime/gfx/vk/device/vk_device.c, MKW_EXIT_IDLE), with a scripted driver and worker.
All queues finish before the clocks go back, including frame generation and optical flow. Failure and timeout are logged.

Usage: uv run pytest tests/runtime/gfx/vk/device/test_vk_device_exit.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

SOURCE = Path(__file__).resolve().parents[5] / "runtime/gfx/vk/device/vk_device.c"

HARNESS = r"""
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define rt_log(...) do { printf(__VA_ARGS__); puts(""); } while (0)
typedef int PlatThread;
static PlatThread t;
static const char *mode;
static int g_ready = 1, g_lock, queue_locked;
static struct { int device, gfx_queue, xfer_queue, fg_queue, of_queue; } g_vk = {10, 1, 2, 3, 4};
typedef int VkResult;
enum { VK_SUCCESS, VK_NOT_READY, VK_ERROR_DEVICE_LOST = -4 };
static void plat_mutex_lock(int *m) { assert(!*m); *m = 1; }
static void plat_mutex_unlock(int *m) { assert(*m); *m = 0; }
static void vk_queue_lock(void) { assert(g_lock); queue_locked = 1; }
static VkResult vkDeviceWaitIdle(int device) {
    assert(queue_locked && device == g_vk.device);
    printf("wait %d %d %d %d\n", g_vk.gfx_queue, g_vk.xfer_queue, g_vk.fg_queue, g_vk.of_queue);
    return !strcmp(mode, "lost") ? VK_ERROR_DEVICE_LOST : VK_SUCCESS;
}
static void vk_pstate_shutdown(void) { puts("release"); }
static PlatThread *plat_thread_new(void (*fn)(void *), void *arg, const char *name) {
    if (!strcmp(mode, "failed")) return NULL;
    if (strcmp(mode, "timeout")) fn(arg);
    return &t;
}
static int plat_thread_join_ns(PlatThread *th, uint64_t ns) {
    assert(th == &t && ns == 1000000000ull);
    return strcmp(mode, "timeout") != 0;
}
static void plat_thread_detach(PlatThread *th) { assert(th == &t); puts("detached"); }
static void rt_log_sync(void) {}
static uint64_t plat_now_ns(void) { return 1; }
static const char *cfg_get(const char *key) { return !strcmp(mode, "off") ? "0" : NULL; }
#include "exit.inc"
int main(int argc, char **argv) {
    mode = argv[1];
    if (!strcmp(mode, "shared")) g_vk.xfer_queue = g_vk.fg_queue = 1, g_vk.of_queue = 0;
    if (!strcmp(mode, "none")) g_ready = 0;
    vk_exit_idle();
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {"exit.inc": srccut.between(SOURCE, "static void exit_idle(", "long vk_validation_errors_total(")}
    return srccut.build(tmp_path_factory.mktemp("exit"), HARNESS, cuts, flags=("-std=gnu11", "-Wall", "-Werror"))


@pytest.mark.parametrize(("mode", "queues"), [("split", "1 2 3 4"), ("shared", "1 1 1 0")])
def test_idle(exe: Path, mode: str, queues: str) -> None:
    r = srccut.run(exe, mode)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines()[:2] == [f"wait {queues}", "release"]
    assert "GPU is idle" in r.stdout


@pytest.mark.parametrize(("mode", "message"), [("lost", "failed (-4"), ("timeout", "timed out"), ("failed", "could not start")])
def test_wait_failed(exe: Path, mode: str, message: str) -> None:
    r = srccut.run(exe, mode)
    assert r.returncode == 0, r.stderr
    assert message in r.stdout and "GPU is idle" not in r.stdout
    assert ("release" in r.stdout) == (mode == "lost")
    assert ("detached" in r.stdout) == (mode == "timeout")


@pytest.mark.parametrize("mode", ["off", "none"])
def test_skip(exe: Path, mode: str) -> None:
    r = srccut.run(exe, mode)
    assert r.returncode == 0 and not r.stdout, r.stderr
