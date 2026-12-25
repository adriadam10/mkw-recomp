// The LeiaSR runtime on Windows, for glasses-free 3D displays (Acer SpatialLabs, Samsung Odyssey 3D): it follows the
// viewer's eyes with the display's camera and weaves the two eyes' pictures into the pattern under the display's lens.
//
// - It comes with the display's software, never with this game, and is loaded only when MKW_STEREO asks for it. It has
//   weavers for Direct3D and OpenGL, and one for Vulkan only from 1.39 on, so the Direct3D 11 one is used for all: a
//   device on Vulkan's adapter, two textures and a fence that both APIs have (gfx_leia.c).
// - It is C++ of Microsoft's compiler, whose classes this one's do not match. Its context and its lens have C functions;
//   of the weaver the class with plain (not virtual) functions is taken, SR::PredictingDX11Weaver, called by their
//   exported names with the object as the first argument. That class is called deprecated, but the one that replaces it
//   has no anti-crosstalk controls, and both are in 1.34.10 as in 1.39.2 (names and meaning: Leia's SDK headers).
// - It reports failures (no service, no display) by throwing C++ exceptions, which are caught as Windows' own (guarded).
#ifdef _WIN32
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <initguid.h>
#include <windows.h>
#include <d3d11_4.h>
#include <dxgi1_2.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "leia.h"

typedef struct SrContext SrContext;

static struct {
    HMODULE core, dx, displays;
    SrContext *(*context_new)(void);
    void (*context_init)(SrContext *);
    void (*context_delete)(SrContext *);
    void *(*lens_new)(SrContext *);
    void (*lens_on)(void *), (*lens_off)(void *), (*lens_delete)(void *);
    void *(*weaver_make)(void *self, SrContext *, ID3D11Device *, ID3D11DeviceContext *, unsigned w, unsigned h, int format, HWND);
    void (*weaver_end)(void *self);
    void (*set_views)(void *self, ID3D11ShaderResourceView *);
    void (*set_window)(void *self, HWND);
    void (*set_srgb)(void *self, _Bool read, _Bool write);
    void (*set_late)(void *self, _Bool on);
    _Bool (*get_late)(const void *self);
    void (*set_act)(void *self, int mode);
    int (*get_act)(const void *self);
    void (*set_contrast)(void *self, float);
    float (*get_contrast)(const void *self);
    _Bool (*can_weave)(void *self, unsigned w, unsigned h);
    void (*weave)(void *self, unsigned w, unsigned h);
} R;

static struct {
    ID3D11Device *dev;
    ID3D11Device5 *dev5;
    ID3D11DeviceContext *ctx;
    ID3D11DeviceContext4 *ctx4;
    ID3D11Fence *fence;
    ID3D11Texture2D *views, *woven;
    ID3D11ShaderResourceView *srv;
    ID3D11RenderTargetView *rtv;
    SrContext *sr;
    void *lens;
    _Alignas(16) unsigned char weaver[1024];   // the object: one pointer in 1.34.10 and 1.39.2
    int live;                                  // it is constructed
    int act0;                                  // the runtime's own settings
    float contrast0;
    HWND hwnd;
    uint32_t w, h;
    HMONITOR mon;                              // the 3D display, once the runtime has agreed to weave there
    RECT at;                                   // the window's place the weaver was told last
    int told;
} L;

// ---- calls into the runtime

static DWORD g_code;   // the last exception

static int guarded(void (*fn)(void *), void *arg) {
    __try {
        fn(arg);
        return 1;
    } __except (g_code = GetExceptionCode(), EXCEPTION_EXECUTE_HANDLER) {
        return 0;
    }
}

static const char *what(void) { return g_code == 0xE06D7363 ? "it threw an exception" : g_code == 0xC0000005 ? "it crashed" : "it raised an error"; }

static void c_new(void *a) { *(SrContext **)a = R.context_new(); }
static void c_init(void *a) { R.context_init(a); }
static void c_delete(void *a) { R.context_delete(a); }
static void c_lens_new(void *a) { *(void **)a = R.lens_new(L.sr); }
static void c_lens_on(void *a) { R.lens_on(a); }
static void c_lens_off(void *a) { R.lens_off(a); }
static void c_lens_delete(void *a) { R.lens_delete(a); }
static void c_make(void *a) {
    R.weaver_make(L.weaver, L.sr, L.dev, L.ctx, 2 * L.w, L.h, *(int *)a, L.hwnd);
}
static void c_end(void *a) { R.weaver_end(a); }
static void c_views(void *a) { R.set_views(L.weaver, a); }
static void c_window(void *a) { R.set_window(L.weaver, a); }
// The weave adds and subtracts light (its correction takes away what leaks from the other eye), so it must be done on
// linear light: the pictures are sRGB in a UNORM texture.
static void c_srgb(void *a) { (void)a, R.set_srgb(L.weaver, 1, 1); }
static void c_late(void *a) { (void)a, R.set_late(L.weaver, 1); }
static void c_get_late(void *a) { *(int *)a = R.get_late(L.weaver); }
static void c_get_act(void *a) { *(int *)a = R.get_act(L.weaver); }
static void c_get_contrast(void *a) { *(float *)a = R.get_contrast(L.weaver); }
static void c_act(void *a) { R.set_act(L.weaver, *(int *)a); }
static void c_contrast(void *a) { R.set_contrast(L.weaver, *(float *)a); }
static void c_can(void *a) { *(int *)a = R.can_weave(L.weaver, L.w, L.h); }
static void c_weave(void *a) { (void)a, R.weave(L.weaver, L.w, L.h); }

// ---- finding it

static int say(char *err, int n, int ret, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(err, (size_t)n, fmt, ap);
    va_end(ap);
    return ret;
}

static HMODULE load(const wchar_t *dir, const wchar_t *name) {
    wchar_t p[MAX_PATH + 64];
    _snwprintf(p, MAX_PATH + 63, L"%ls\\%ls", dir, name), p[MAX_PATH + 63] = 0;
    return LoadLibraryExW(p, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);   // with the libraries beside it
}

static int load_from(const wchar_t *dir) {
    if (!(R.core = load(dir, L"SimulatedRealityCore.dll")) || !(R.dx = load(dir, L"SimulatedRealityDirectX.dll"))) return 0;
    R.displays = load(dir, L"SimulatedRealityDisplays.dll");
#define F(field, lib, name) *(FARPROC *)&R.field = lib ? GetProcAddress(lib, name) : NULL
    F(context_new, R.core, "newSRContext");
    F(context_init, R.core, "initializeSRContext");
    F(context_delete, R.core, "deleteSRContext");
    F(lens_new, R.displays, "createSwitchableLensHint");
    F(lens_on, R.displays, "lensEnableHint");
    F(lens_off, R.displays, "lensDisableHint");
    F(lens_delete, R.displays, "deleteSwitchableLensHint");
    F(weaver_make, R.dx, "??0PredictingDX11Weaver@SR@@QEAA@AEAVSRContext@1@PEAUID3D11Device@@PEAUID3D11DeviceContext@@II"
                         "W4DXGI_FORMAT@@PEAUHWND__@@@Z");
    F(weaver_end, R.dx, "??1PredictingDX11Weaver@SR@@QEAA@XZ");
    F(set_views, R.dx, "?setInputFrameBuffer@DX11WeaverBase@SR@@QEAAXPEAUID3D11ShaderResourceView@@@Z");
    F(set_window, R.dx, "?setWindowHandle@DX11WeaverBase@SR@@QEAAXPEAUHWND__@@@Z");
    F(set_srgb, R.dx, "?setShaderSRGBConversion@DX11WeaverBase@SR@@QEAAX_N0@Z");
    F(set_late, R.dx, "?enableLateLatching@DX11WeaverBase@SR@@QEAAX_N@Z");
    F(get_late, R.dx, "?isLateLatchingEnabled@DX11WeaverBase@SR@@QEBA_NXZ");
    F(set_act, R.dx, "?setACTMode@DX11WeaverBase@SR@@QEAAXW4WeaverACTMode@@@Z");
    F(get_act, R.dx, "?getACTMode@DX11WeaverBase@SR@@QEBA?AW4WeaverACTMode@@XZ");
    F(set_contrast, R.dx, "?setContrast@DX11WeaverBase@SR@@QEAAXM@Z");
    F(get_contrast, R.dx, "?getContrast@DX11WeaverBase@SR@@QEBAMXZ");
    F(can_weave, R.dx, "?canWeave@DX11WeaverBase@SR@@QEAA_NII@Z");
    F(weave, R.dx, "?weave@DX11WeaverBase@SR@@QEAAXII@Z");
#undef F
    return R.context_new && R.context_init && R.context_delete && R.weaver_make && R.weaver_end && R.set_views && R.weave;
}

static int runtime(char *err, int n) {
    if (R.weave) return 1;
    wchar_t pf[MAX_PATH], dir[MAX_PATH + 64], found[MAX_PATH + 64] = L"";
    if (!GetEnvironmentVariableW(L"ProgramW6432", pf, MAX_PATH) && !GetEnvironmentVariableW(L"ProgramFiles", pf, MAX_PATH))
        wcscpy(pf, L"C:\\Program Files");
    // Leia's own folder is kept up to date, a maker's may hold an older copy of the same runtime
    static const wchar_t *const at[] = {L"LeiaSR\\Platform\\bin", L"Acer\\SpatialLabs\\Platform\\bin",
                                        L"Samsung\\Odyssey3D\\Platform\\bin", L"Simulated Reality\\Platform\\bin"};
    for (size_t i = 0; i < sizeof at / sizeof *at; i++) {
        _snwprintf(dir, MAX_PATH + 63, L"%ls\\%ls", pf, at[i]), dir[MAX_PATH + 63] = 0;
        wchar_t dll[MAX_PATH + 128];
        _snwprintf(dll, MAX_PATH + 127, L"%ls\\SimulatedRealityDirectX.dll", dir), dll[MAX_PATH + 127] = 0;
        if (GetFileAttributesW(dll) == INVALID_FILE_ATTRIBUTES) continue;
        wcscpy(found, dir);
        if (load_from(dir)) return 1;
    }
    if (!*found) {   // elsewhere: the display's software puts it on the PATH
        wchar_t dll[MAX_PATH];
        if (SearchPathW(NULL, L"SimulatedRealityDirectX.dll", NULL, MAX_PATH, dll, NULL)) {
            wchar_t *s = wcsrchr(dll, L'\\');
            if (s) *s = 0, wcscpy(found, dll);
            if (load_from(dll)) return 1;
        }
    }
    R.weave = NULL;
    if (*found) return say(err, n, 0, "the LeiaSR runtime in %ls could not be used (error %lu)", found, GetLastError());
    return say(err, n, 0, "no LeiaSR runtime is installed (it comes with Acer SpatialLabs and with Samsung's Odyssey 3D Hub)");
}

int leia_runtime_name(char *out, int n) {   // its folder and version, for the log
    wchar_t p[MAX_PATH];
    if (!R.core || !GetModuleFileNameW(R.core, p, MAX_PATH)) return 0;
    HMODULE v = LoadLibraryW(L"version.dll");
    DWORD (WINAPI *size)(const wchar_t *, DWORD *) = v ? (void *)GetProcAddress(v, "GetFileVersionInfoSizeW") : NULL;
    BOOL (WINAPI *get)(const wchar_t *, DWORD, DWORD, void *) = v ? (void *)GetProcAddress(v, "GetFileVersionInfoW") : NULL;
    BOOL (WINAPI *query)(const void *, const wchar_t *, void **, UINT *) = v ? (void *)GetProcAddress(v, "VerQueryValueW") : NULL;
    char buf[8192];
    VS_FIXEDFILEINFO *f = NULL;
    UINT k = 0;
    int ok = size && get && query && size(p, NULL) <= sizeof buf && get(p, 0, sizeof buf, buf) && query(buf, L"\\", (void **)&f, &k) && f;
    if (ok) snprintf(out, (size_t)n, "%ls, version %d.%d.%d.%d", p, HIWORD(f->dwFileVersionMS), LOWORD(f->dwFileVersionMS),
                     HIWORD(f->dwFileVersionLS), LOWORD(f->dwFileVersionLS));
    else snprintf(out, (size_t)n, "%ls", p);
    if (v) FreeLibrary(v);
    return 1;
}

// ---- Direct3D

#define DROP(type, p) do { if (p) type##_Release(p), (p) = NULL; } while (0)

static IDXGIAdapter1 *adapter(const LeiaOpen *o) {
    HMODULE m = LoadLibraryW(L"dxgi.dll");
    HRESULT (WINAPI *make)(REFIID, void **) = m ? (void *)GetProcAddress(m, "CreateDXGIFactory1") : NULL;
    IDXGIFactory1 *f = NULL;
    IDXGIAdapter1 *a = NULL;
    if (!o->has_luid || !make || FAILED(make(&IID_IDXGIFactory1, (void **)&f))) return NULL;
    for (UINT i = 0; IDXGIFactory1_EnumAdapters1(f, i, &a) == S_OK; i++) {
        DXGI_ADAPTER_DESC1 d;
        if (SUCCEEDED(IDXGIAdapter1_GetDesc1(a, &d)) && !memcmp(&d.AdapterLuid, o->luid, 8)) break;
        DROP(IDXGIAdapter1, a);
    }
    DROP(IDXGIFactory1, f);
    return a;
}

static HRESULT texture(uint32_t w, uint32_t h, DXGI_FORMAT fmt, ID3D11Texture2D **t, void **handle) {
    D3D11_TEXTURE2D_DESC d = {.Width = w, .Height = h, .MipLevels = 1, .ArraySize = 1, .Format = fmt, .SampleDesc = {1, 0},
                              .BindFlags = D3D11_BIND_SHADER_RESOURCE | D3D11_BIND_RENDER_TARGET,
                              .MiscFlags = D3D11_RESOURCE_MISC_SHARED | D3D11_RESOURCE_MISC_SHARED_NTHANDLE};
    HRESULT r = ID3D11Device_CreateTexture2D(L.dev, &d, NULL, t);
    IDXGIResource1 *res = NULL;
    if (SUCCEEDED(r)) r = ID3D11Texture2D_QueryInterface(*t, &IID_IDXGIResource1, (void **)&res);
    if (SUCCEEDED(r)) r = IDXGIResource1_CreateSharedHandle(res, NULL, DXGI_SHARED_RESOURCE_READ | DXGI_SHARED_RESOURCE_WRITE, NULL, handle);
    DROP(IDXGIResource1, res);
    return r;
}

static HRESULT device(const LeiaOpen *o, LeiaShared *s, DXGI_FORMAT fmt) {
    HMODULE m = LoadLibraryW(L"d3d11.dll");
    PFN_D3D11_CREATE_DEVICE make = m ? (PFN_D3D11_CREATE_DEVICE)(void *)GetProcAddress(m, "D3D11CreateDevice") : NULL;
    if (!make) return E_NOINTERFACE;
    static const D3D_FEATURE_LEVEL lv[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    IDXGIAdapter1 *a = adapter(o);
    HRESULT r = make((IDXGIAdapter *)a, a ? D3D_DRIVER_TYPE_UNKNOWN : D3D_DRIVER_TYPE_HARDWARE, NULL, 0, lv, 2,
                     D3D11_SDK_VERSION, &L.dev, NULL, &L.ctx);
    DROP(IDXGIAdapter1, a);
    if (SUCCEEDED(r)) r = ID3D11Device_QueryInterface(L.dev, &IID_ID3D11Device5, (void **)&L.dev5);
    if (SUCCEEDED(r)) r = ID3D11DeviceContext_QueryInterface(L.ctx, &IID_ID3D11DeviceContext4, (void **)&L.ctx4);
    if (SUCCEEDED(r)) r = ID3D11Device5_CreateFence(L.dev5, 0, D3D11_FENCE_FLAG_SHARED, &IID_ID3D11Fence, (void **)&L.fence);
    if (SUCCEEDED(r)) r = ID3D11Fence_CreateSharedHandle(L.fence, NULL, GENERIC_ALL, NULL, &s->fence);
    if (SUCCEEDED(r)) r = texture(2 * o->w, o->h, fmt, &L.views, &s->views);
    if (SUCCEEDED(r)) r = texture(o->w, o->h, fmt, &L.woven, &s->woven);
    if (SUCCEEDED(r)) r = ID3D11Device_CreateShaderResourceView(L.dev, (ID3D11Resource *)L.views, NULL, &L.srv);
    if (SUCCEEDED(r)) r = ID3D11Device_CreateRenderTargetView(L.dev, (ID3D11Resource *)L.woven, NULL, &L.rtv);
    return r;
}

int leia_open(const LeiaOpen *o, LeiaShared *s, char *err, int n) {
    memset(s, 0, sizeof *s);
    if (!runtime(err, n)) return LEIA_FAIL_RUNTIME;
    L.hwnd = (HWND)o->window, L.w = o->w, L.h = o->h, L.told = 0, L.mon = NULL;
    int fmt = o->format == VK_FORMAT_B8G8R8A8_UNORM ? DXGI_FORMAT_B8G8R8A8_UNORM : DXGI_FORMAT_R8G8B8A8_UNORM, why = LEIA_FAIL_DISPLAY;
    HRESULT r = device(o, s, fmt);
    if (FAILED(r)) say(err, n, 0, "no Direct3D 11.4 device with shared textures (0x%08lx)", (unsigned long)r), why = LEIA_FAIL_RUNTIME;
    else if (!guarded(c_new, &L.sr) || !L.sr) say(err, n, 0, "the LeiaSR runtime made no context (%s): is its service running?", what());
    // the weaver before the context is started, as Leia's examples do: its eye tracker streams to who listens then
    else if (memset(L.weaver, 0, sizeof L.weaver), !guarded(c_make, &fmt)) say(err, n, 0, "the LeiaSR runtime made no weaver (%s): is a 3D display connected?", what());
    else {
        L.live = 1;
        if (R.lens_new && guarded(c_lens_new, &L.lens) && L.lens && R.lens_on) guarded(c_lens_on, L.lens);
        if (!guarded(c_init, L.sr)) say(err, n, 0, "the LeiaSR runtime did not start (%s)", what());
        else if (!guarded(c_views, L.srv)) say(err, n, 0, "the LeiaSR runtime did not take the picture (%s)", what());
        else {
            // from here on a refusal costs that part alone, not the weaver
            if (R.set_srgb) guarded(c_srgb, NULL);
            if (R.set_late) guarded(c_late, NULL);
            L.act0 = -1, L.contrast0 = 0;
            if (R.get_act) guarded(c_get_act, &L.act0);
            if (R.get_contrast) guarded(c_get_contrast, &L.contrast0);
            return 0;
        }
    }
    leia_close();
    HANDLE *h[3] = {&s->views, &s->woven, &s->fence};
    for (int i = 0; i < 3; i++)
        if (*h[i]) CloseHandle(*h[i]), *h[i] = NULL;
    return why;
}

int leia_attach(VkImageView views, VkImageView woven) { return views && woven; }   // (the textures are its own)

// The runtime says no when the window is on another monitor, and also when another window covers part of it: a message
// that pops up must not turn the picture flat. The monitor it said yes for stays the 3D display while it is connected.
int leia_on_display(void) {
    int ok = 1;
    if (R.can_weave && !guarded(c_can, &ok)) ok = 0;
    HMONITOR m = MonitorFromWindow(L.hwnd, MONITOR_DEFAULTTONULL);
    if (ok) L.mon = m;
    return ok || (m && m == L.mon);
}

int leia_late_latching(void) {
    int on = 0;
    return R.get_late && guarded(c_get_late, &on) && on;
}

void leia_tune(int act, float contrast) {
    int m = act ? act - 1 : L.act0;
    float c = contrast > 0 ? contrast : L.contrast0;
    if (R.set_act && m >= 0) guarded(c_act, &m);
    if (R.set_contrast && c > 0) guarded(c_contrast, &c);
}

void leia_own_tuning(int *act, float *contrast) { *act = L.act0, *contrast = L.contrast0; }

int leia_weave(uint64_t ready, uint64_t done) {
    RECT r;   // told only when it moved: the runtime looks its screen up again, milliseconds each time
    if (R.set_window && GetWindowRect(L.hwnd, &r) && (!L.told || memcmp(&r, &L.at, sizeof r))) {
        L.told = 1, L.at = r;
        guarded(c_window, L.hwnd);
    }
    if (FAILED(ID3D11DeviceContext4_Wait(L.ctx4, L.fence, ready))) return -1;
    D3D11_VIEWPORT vp = {0, 0, (float)L.w, (float)L.h, 0, 1};
    ID3D11DeviceContext_OMSetRenderTargets(L.ctx, 1, &L.rtv, NULL);
    ID3D11DeviceContext_RSSetViewports(L.ctx, 1, &vp);
    int ok = guarded(c_weave, NULL);
    ID3D11RenderTargetView *none = NULL;
    ID3D11DeviceContext_OMSetRenderTargets(L.ctx, 1, &none, NULL);
    if (FAILED(ID3D11DeviceContext4_Signal(L.ctx4, L.fence, done))) ok = -1;
    ID3D11DeviceContext_Flush(L.ctx);
    return FAILED(ID3D11Device_GetDeviceRemovedReason(L.dev)) ? -1 : ok;
}

int leia_record(VkCommandBuffer cb) { return (void)cb, 1; }   // Direct3D weaves (leia_weave)
void leia_submitted(VkQueue q) { (void)q; }

void leia_lens_off(void) {
    if (L.lens && R.lens_off) guarded(c_lens_off, L.lens);
}

void leia_close(void) {
    if (L.live) guarded(c_end, L.weaver);
    leia_lens_off();
    if (L.lens && R.lens_delete) guarded(c_lens_delete, L.lens);
    if (L.sr) guarded(c_delete, L.sr);
    L.live = 0, L.lens = NULL, L.sr = NULL;
    if (L.ctx) ID3D11DeviceContext_ClearState(L.ctx), ID3D11DeviceContext_Flush(L.ctx);
    DROP(ID3D11RenderTargetView, L.rtv);
    DROP(ID3D11ShaderResourceView, L.srv);
    DROP(ID3D11Texture2D, L.woven);
    DROP(ID3D11Texture2D, L.views);
    DROP(ID3D11Fence, L.fence);
    DROP(ID3D11DeviceContext4, L.ctx4);
    DROP(ID3D11DeviceContext, L.ctx);
    DROP(ID3D11Device5, L.dev5);
    DROP(ID3D11Device, L.dev);
}
#endif
