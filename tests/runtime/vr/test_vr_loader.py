"""The OpenXR runtime found and opened without Khronos' loader (runtime/vr/vr_loader.c, the whole file):

- a manifest's library: a relative path counts from the manifest's folder, a bare name is left to the system's search
- "functions" may rename the negotiation function; escaped Windows paths are read; a manifest without a library is refused
- a runtime library that negotiates gives its xrGetInstanceProcAddr; one that refuses, or is missing, says why (Linux)
- without XR_RUNTIME_JSON the XDG folders are searched, the file of this processor first (Linux)

Usage: uv run pytest tests/runtime/vr/test_vr_loader.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import platform
import subprocess
import sys

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "runtime/vr/vr_loader.c"
INCLUDES = [f"-I{ROOT / 'runtime'}", f"-I{ROOT / 'runtime/vr'}", f"-I{ROOT / 'runtime/third_party/openxr'}"]

HARNESS = r"""
#include "loader.inc"

uint8_t *plat_file_read(const char *path, uint64_t *size) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    uint8_t *b = malloc(65536);
    *size = fread(b, 1, 65535, f);
    fclose(f);
    return b;
}
#ifdef _WIN32
void *plat_lib_open(const char *name) { return (void *)LoadLibraryA(name); }
void *plat_lib_sym(void *lib, const char *name) { return (void *)GetProcAddress((HMODULE)lib, name); }
#else
#include <dlfcn.h>
void *plat_lib_open(const char *name) { return dlopen(name, RTLD_NOW | RTLD_LOCAL); }
void *plat_lib_sym(void *lib, const char *name) { return dlsym(lib, name); }
#endif

int main(int argc, char **argv) {
    (void)argc;
    if (!strcmp(argv[1], "read")) {   // read FILE AS_PATH
        uint64_t n = 0;
        char *s = (char *)plat_file_read(argv[2], &n), lib[1024] = "", fn[128] = "";
        s[n] = 0;
        int ok = vr_manifest_read(s, argv[3], lib, sizeof lib, fn, sizeof fn);
        printf("%d|%s|%s\n", ok, lib, fn);
        return 0;
    }
    char why[2400] = "";
    PFN_xrGetInstanceProcAddr g = vr_runtime_load(why, sizeof why);
    PFN_xrVoidFunction f = NULL;
    int r = g ? (int)g(XR_NULL_HANDLE, "xrCreateInstance", &f) : 0;
    printf("%d|%d|%s\n", g != NULL, r, why);
    return 0;
}
"""

RUNTIME = r"""
#include <openxr.h>
#include <openxr_loader_negotiation.h>
static XrResult XRAPI_PTR gipa(XrInstance i, const char *name, PFN_xrVoidFunction *f) {
    (void)i, (void)name, *f = 0;
    return (XrResult)7;
}
XrResult NAME(const XrNegotiateLoaderInfo *l, XrNegotiateRuntimeRequest *r) {
    if (l->structType != XR_LOADER_INTERFACE_STRUCT_LOADER_INFO || l->structSize != sizeof *l ||
        l->minInterfaceVersion > 1 || l->maxInterfaceVersion < 1 || l->maxApiVersion < XR_MAKE_VERSION(1, 1, 0) ||
        r->structSize != sizeof *r)
        return XR_ERROR_INITIALIZATION_FAILED;
    r->runtimeInterfaceVersion = 1, r->runtimeApiVersion = XR_API_VERSION_1_0, r->getInstanceProcAddr = gipa;
    return RESULT;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    tmp = tmp_path_factory.mktemp("vr_loader")
    flags = [*INCLUDES, "-ladvapi32" if sys.platform == "win32" else "-ldl"]
    return srccut.build(tmp, HARNESS, {"loader.inc": SOURCE.read_text(encoding="utf-8")}, flags=("-std=gnu11", *flags))


def read(exe: Path, tmp: Path, manifest: object, at: str) -> list[str]:
    f = tmp / "m.json"
    f.write_text(manifest if isinstance(manifest, str) else json.dumps(manifest), encoding="utf-8")
    return srccut.run(exe, "read", str(f), at).stdout.strip().split("|")


@pytest.mark.parametrize(
    ("library", "at", "want"),
    [
        ("./libopenxr_x.so", "/opt/x/share/m.json", "/opt/x/share/./libopenxr_x.so"),
        ("../../lib/libx.so", "/opt/x/share/m.json", "/opt/x/share/../../lib/libx.so"),
        ("/usr/lib/libx.so", "/opt/x/m.json", "/usr/lib/libx.so"),
        ("libx.so", "/opt/x/m.json", "libx.so"),
        ("bin\\win64\\x.dll", "C:\\SteamVR\\steamxr_win64.json", "C:\\SteamVR\\bin\\win64\\x.dll"),
        ("C:\\Program Files\\Oculus\\x.dll", "C:\\m.json", "C:\\Program Files\\Oculus\\x.dll"),
    ],
)
def test_library_path(exe: Path, tmp_path: Path, library: str, at: str, want: str) -> None:
    got = read(exe, tmp_path, {"file_format_version": "1.0.0", "runtime": {"library_path": library, "name": "x"}}, at)
    assert got == ["1", want, "xrNegotiateLoaderRuntimeInterface"]


def test_renamed_function(exe: Path, tmp_path: Path) -> None:
    m = {"runtime": {"library_path": "libx.so", "functions": {"xrNegotiateLoaderRuntimeInterface": "x_negotiate"}}}
    assert read(exe, tmp_path, m, "/m.json") == ["1", "libx.so", "x_negotiate"]


@pytest.mark.parametrize(
    "bad", ["", "{}", '{"runtime": {}}', '{"runtime": {"library_path": 3}}', '{"runtime": {"library_path": "libx']
)
def test_no_library(exe: Path, tmp_path: Path, bad: str) -> None:
    assert read(exe, tmp_path, bad, "/m.json")[0] == "0"


linux = pytest.mark.skipif(sys.platform != "linux", reason="the runtime's library is built as an ELF one here")


def runtime(tmp: Path, name: str = "xrNegotiateLoaderRuntimeInterface", result: str = "XR_SUCCESS") -> None:
    src = tmp / "rt.c"
    src.write_text(RUNTIME, encoding="utf-8")
    cmd = [srccut.compiler(), "-shared", "-fPIC", *INCLUDES, f"-DNAME={name}", f"-DRESULT={result}", str(src)]
    subprocess.run([*cmd, "-o", str(tmp / "librt_x.so")], check=True, timeout=60)


def load(exe: Path, **env: str) -> list[str]:
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "XR_"))}
    r = subprocess.run([str(exe), "load"], capture_output=True, text=True, timeout=30, env={**keep, **env})
    return r.stdout.strip().split("|")


@linux
def test_loads_a_runtime(exe: Path, tmp_path: Path) -> None:
    runtime(tmp_path)
    m = tmp_path / "m.json"
    m.write_text(json.dumps({"runtime": {"library_path": "./librt_x.so"}}), encoding="utf-8")
    ok, r, _ = load(exe, XR_RUNTIME_JSON=str(m), HOME=str(tmp_path))
    assert (ok, r) == ("1", "7")  # the runtime's own xrGetInstanceProcAddr answered


@linux
def test_says_why_not(exe: Path, tmp_path: Path) -> None:
    m = tmp_path / "m.json"
    env = {"XR_RUNTIME_JSON": str(m), "HOME": str(tmp_path)}
    assert "cannot be read" in load(exe, **env)[2]
    m.write_text(json.dumps({"runtime": {"library_path": "./librt_x.so"}}), encoding="utf-8")
    assert "does not load" in load(exe, **env)[2]
    runtime(tmp_path, result="XR_ERROR_RUNTIME_UNAVAILABLE")
    got = load(exe, **env)
    assert got[0] == "0" and "refused" in got[2]
    runtime(tmp_path, name="other")
    assert "has no xrNegotiateLoaderRuntimeInterface" in load(exe, **env)[2]


@linux
def test_xdg_folders(exe: Path, tmp_path: Path) -> None:
    runtime(tmp_path)
    good = json.dumps({"runtime": {"library_path": str(tmp_path / "librt_x.so")}})
    bad = json.dumps({"runtime": {"library_path": "/none/x.so"}})
    system, home = tmp_path / "xdg/openxr/1", tmp_path / "home/.config/openxr/1"
    for d in (system, home):
        d.mkdir(parents=True)
    env = {"HOME": str(tmp_path / "home"), "XDG_CONFIG_DIRS": str(tmp_path / "xdg")}
    arch = "aarch64" if platform.machine() == "aarch64" else "x86_64"
    (system / "active_runtime.json").write_text(good, encoding="utf-8")
    assert load(exe, **env)[0] == "1"
    (home / "active_runtime.json").write_text(bad, encoding="utf-8")  # the user's before the system's
    assert load(exe, **env)[0] == "0"
    (home / f"active_runtime.{arch}.json").write_text(good, encoding="utf-8")  # this processor's before the general one
    assert load(exe, **env)[0] == "1"
