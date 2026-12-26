// The OpenXR runtime of this system, opened as Khronos' loader does it (OpenXR 1.1 loader specification, "Runtime
// Discovery" and "Loader/Runtime Negotiation"): the active runtime's manifest, a JSON file, names a library, and one function of
// that library gives xrGetInstanceProcAddr. The loader library itself is not needed for it, so no release has to carry
// openxr_loader.dll. What is lost with it: OpenXR API layers (tools that sit between a game and the runtime).
// - Windows: XR_RUNTIME_JSON, else the registry's HKLM\SOFTWARE\Khronos\OpenXR\1 ActiveRuntime
// - Linux: XR_RUNTIME_JSON, else openxr/1/active_runtime.x86_64.json or active_runtime.json in the XDG folders
#include "vr_loader.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#endif

#include "platform/platform.h"

// The string value of "key" in json from at on, unescaped; the place after it, or NULL. A manifest is a small flat file:
// no key of it appears as another one's value.
static const char *json_string(const char *at, const char *key, char *out, size_t n) {
    char quoted[64];
    snprintf(quoted, sizeof quoted, "\"%s\"", key);
    const char *p = strstr(at, quoted);
    if (!p) return NULL;
    p += strlen(quoted);
    p += strspn(p, " \t\r\n");
    if (*p++ != ':') return NULL;
    p += strspn(p, " \t\r\n");
    if (*p++ != '"') return NULL;
    size_t k = 0;
    for (; *p && *p != '"'; p++) {
        char c = *p;
        if (c == '\\') {
            c = *++p;
            if (c != '\\' && c != '/' && c != '"') return NULL;   // \u and the rest: in no path seen
        }
        if (k + 1 >= n) return NULL;
        out[k++] = c;
    }
    out[k] = 0;
    return *p == '"' && k ? p + 1 : NULL;
}

static int absolute(const char *p) { return p[0] == '/' || p[0] == '\\' || (p[0] && p[1] == ':'); }

int vr_manifest_read(const char *json, const char *path, char *lib, size_t nlib, char *fn, size_t nfn) {
    char name[1024];
    const char *rt = strstr(json, "\"runtime\"");
    if (!rt || !json_string(rt, "library_path", name, sizeof name)) return 0;
    if (!json_string(rt, "xrNegotiateLoaderRuntimeInterface", fn, nfn))
        snprintf(fn, nfn, "xrNegotiateLoaderRuntimeInterface");
    size_t dir = 0;   // a bare name is for the system's search; one with a folder starts at the manifest's
    if (!absolute(name) && strpbrk(name, "/\\"))
        for (size_t i = 0; path[i]; i++)
            if (path[i] == '/' || path[i] == '\\') dir = i + 1;
    int k = snprintf(lib, nlib, "%.*s%s", (int)dir, path, name);
    return k > 0 && (size_t)k < nlib;
}

static char *read_text(const char *path) {
    uint64_t n = 0;
    uint8_t *b = plat_file_read(path, &n);
    char *s = b ? realloc(b, (size_t)n + 1) : NULL;
    if (s) s[n] = 0;
    else free(b);
    return s;
}

// The active runtime's manifest: its text and its real path (a link's target: relative names count from there)
static char *active_manifest(char *path, size_t n) {
    const char *env = getenv("XR_RUNTIME_JSON");
    if (env && *env) return snprintf(path, n, "%s", env), read_text(path);
#ifdef _WIN32
    DWORD size = (DWORD)n;
    if (RegGetValueA(HKEY_LOCAL_MACHINE, "SOFTWARE\\Khronos\\OpenXR\\1", "ActiveRuntime", RRF_RT_REG_SZ, NULL, path,
                     &size) != ERROR_SUCCESS)
        return NULL;
    return read_text(path);
#else
    const char *home = getenv("HOME"), *cfg = getenv("XDG_CONFIG_HOME"), *dirs = getenv("XDG_CONFIG_DIRS");
    char list[4096];
    if (cfg && *cfg) snprintf(list, sizeof list, "%s:%s:/etc", cfg, dirs && *dirs ? dirs : "/etc/xdg");
    else snprintf(list, sizeof list, "%s/.config:%s:/etc", home ? home : "", dirs && *dirs ? dirs : "/etc/xdg");
#if defined(__aarch64__)
    static const char *const files[] = {"active_runtime.aarch64.json", "active_runtime.json"};
#else
    static const char *const files[] = {"active_runtime.x86_64.json", "active_runtime.json"};
#endif
    char *save = NULL;
    for (char *d = strtok_r(list, ":", &save); d; d = strtok_r(NULL, ":", &save))
        for (int i = 0; i < 2; i++) {
            char link[1024];
            snprintf(link, sizeof link, "%s/openxr/1/%s", d, files[i]);
            char *real = realpath(link, NULL);
            if (!real) continue;
            snprintf(path, n, "%s", real);
            free(real);
            char *s = read_text(path);
            if (s) return s;
        }
    return NULL;
#endif
}

PFN_xrGetInstanceProcAddr vr_runtime_load(char *why, size_t n) {
    char path[1024] = "", lib[2048], fn[128];
    char *json = active_manifest(path, sizeof path);
    if (!json) {
        if (*path) snprintf(why, n, "its manifest %s cannot be read", path);
        else snprintf(why, n, "this system has no active OpenXR runtime (is SteamVR or the headset's program installed?)");
        return NULL;
    }
    int ok = vr_manifest_read(json, path, lib, sizeof lib, fn, sizeof fn);
    free(json);
    if (!ok) return snprintf(why, n, "its manifest %s names no library", path), NULL;
    void *h = plat_lib_open(lib);
    if (!h) return snprintf(why, n, "%s does not load", lib), NULL;
    PFN_xrNegotiateLoaderRuntimeInterface negotiate = (PFN_xrNegotiateLoaderRuntimeInterface)plat_lib_sym(h, fn);
    if (!negotiate) return snprintf(why, n, "%s has no %s", lib, fn), NULL;
    XrNegotiateLoaderInfo li = {.structType = XR_LOADER_INTERFACE_STRUCT_LOADER_INFO,
                                .structVersion = XR_LOADER_INFO_STRUCT_VERSION, .structSize = sizeof li,
                                .minInterfaceVersion = 1, .maxInterfaceVersion = XR_CURRENT_LOADER_RUNTIME_VERSION,
                                .minApiVersion = XR_API_VERSION_1_0, .maxApiVersion = XR_MAKE_VERSION(1, 0x3ff, 0xfff)};
    XrNegotiateRuntimeRequest rr = {.structType = XR_LOADER_INTERFACE_STRUCT_RUNTIME_REQUEST,
                                    .structVersion = XR_RUNTIME_INFO_STRUCT_VERSION, .structSize = sizeof rr};
    XrResult r = negotiate(&li, &rr);
    if (XR_FAILED(r) || !rr.getInstanceProcAddr) return snprintf(why, n, "%s refused (%d)", lib, (int)r), NULL;
    snprintf(why, n, "%s", lib);
    return rr.getInstanceProcAddr;
}
