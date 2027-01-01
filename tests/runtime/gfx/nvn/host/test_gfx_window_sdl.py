"""The window decisions of runtime/gfx/nvn/host/gfx_window_sdl.c, cut from the real source against a scripted SDL:

- wsys_hdr_of: HDR as SDL reports it for the window; SDR on X11, unknown (the surface decides) inside gamescope
  (bfa056a1) and anywhere with MKW_HDR_FORCE=1 (#788: a Wayland window SDL called SDR on a display in HDR), or on Wayland
  when SDL says so of its output. On Wayland a white SDL did not read is HDR10's 203 nits, not 80 (#1240).
- steam_video_driver: started by Steam on a Wayland desktop, SDL's X11 driver (Steam can give it the controller) only
  when the picture is SDR: MKW_HDR off or no display in HDR (ae4170f6); native Wayland keeps HDR otherwise.
- set_pixel_size: the window size setting is in pixels: divided by the window's pixel density, not the display's
  text scale (dcd8cbbe: 2560x1440 at 125 % opened 2048x1152 on Windows).
- exclusive_mode, chosen_display and list_modes (#1307): what MKW_FULLSCREEN_MODE and MKW_DISPLAY name, the display's
  16:9 modes once each, and nothing (borderless, the system's display) for a value that names none.
- create_window: a window the system refuses is asked for again for a second, then given up.

Usage: uv run pytest tests/runtime/gfx/nvn/host/test_gfx_window_sdl.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/gfx/nvn/host/gfx_window_sdl.c"

HARNESS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { int has_hdr, hdr; float white, headroom, density; int w, h; } SDL_Window;
typedef uint32_t SDL_PropertiesID, SDL_DisplayID;
enum { SDL_PROP_WINDOW_HDR_ENABLED_BOOLEAN = 1, SDL_PROP_WINDOW_SDR_WHITE_LEVEL_FLOAT, SDL_PROP_WINDOW_HDR_HEADROOM_FLOAT,
       SDL_PROP_DISPLAY_HDR_ENABLED_BOOLEAN, SDL_INIT_VIDEO = 0x20 };
#define SDL_HINT_VIDEO_DRIVER "SDL_VIDEO_DRIVER"
static SDL_Window *cur;
static const char *driver = "wayland", *gamescope, *force, *hdr_mode = "auto", *steam_drv;
static int display_hdr, inits;
static SDL_PropertiesID SDL_GetWindowProperties(SDL_Window *w) { cur = w; return 7; }
static bool SDL_HasProperty(SDL_PropertiesID p, int k) { (void)p, (void)k; return cur->has_hdr; }
static bool SDL_GetBooleanProperty(SDL_PropertiesID p, int k, bool d) {
    (void)d;
    return p == 9 ? display_hdr : k == SDL_PROP_WINDOW_HDR_ENABLED_BOOLEAN && cur->hdr;
}
static float SDL_GetFloatProperty(SDL_PropertiesID p, int k, float d) {
    (void)p, (void)d;
    return k == SDL_PROP_WINDOW_SDR_WHITE_LEVEL_FLOAT ? cur->white : cur->headroom;
}
static const char *SDL_GetCurrentVideoDriver(void) { return driver; }
static const char *SDL_getenv(const char *k) { (void)k; return gamescope; }
static const char *cfg_get(const char *k) { (void)k; return force; }
static const char *mode_v, *display_v;
static const char *cfg_value(const char *k) {
    return !strcmp(k, "MKW_FULLSCREEN_MODE") ? mode_v : !strcmp(k, "MKW_DISPLAY") ? display_v : hdr_mode;
}
static const char *cfg_steam_video_driver(void) { return steam_drv; }
static void rt_log(const char *fmt, ...) { (void)fmt; }
static SDL_DisplayID SDL_GetDisplayForWindow(SDL_Window *w) { (void)w; return 1; }
static bool SDL_SetHint(const char *k, const char *v) { (void)k, (void)v; return true; }
static bool SDL_ResetHint(const char *k) { (void)k; return true; }
static bool SDL_InitSubSystem(int f) { (void)f; inits++; return true; }
static void SDL_QuitSubSystem(int f) { (void)f; }
static const char *mode_v = "desktop", *display_v = "auto", *start_display;
typedef struct { int w, h; float refresh_rate; } SDL_DisplayMode;
static SDL_DisplayMode modes[] = {{3840, 2160, 60}, {1920, 1200, 60}, {1920, 1080, 119.88f}, {1920, 1080, 120}, {1920, 1080, 60}};
static const char *SDL_GetError(void) { return "none"; }
static SDL_DisplayID SDL_GetPrimaryDisplay(void) { return 1; }
static const char *SDL_GetDisplayName(SDL_DisplayID id) { return id == 1 ? "Laptop panel" : "Acer 4K PJ"; }
static bool SDL_GetClosestFullscreenDisplayMode(SDL_DisplayID id, int w, int h, float hz, bool dense, SDL_DisplayMode *out) {
    (void)id, (void)dense;
    for (int i = 0; i < 5; i++)
        if (modes[i].w == w && modes[i].h == h && (!hz || modes[i].refresh_rate == hz)) return *out = modes[i], true;
    return false;
}
static SDL_DisplayMode **SDL_GetFullscreenDisplayModes(SDL_DisplayID id, int *n) {
    static SDL_DisplayMode *list[5];
    (void)id;
    for (int i = 0; i < 5; i++) list[i] = &modes[i];
    *n = 5;
    return list;
}
static char *SDL_strcasestr(const char *hay, const char *needle) {   // ASCII: Windows has no strcasestr
    size_t n = strlen(needle);
    for (; *hay; hay++) {
        size_t i = 0;
        while (i < n && hay[i] && (hay[i] | 32) == (needle[i] | 32)) i++;
        if (i == n) return (char *)hay;
    }
    return NULL;
}
static SDL_DisplayID *SDL_GetDisplays(int *n) {
    static SDL_DisplayID ids[2] = {1, 2};
    *n = 2;
    return ids;
}
static SDL_PropertiesID SDL_GetDisplayProperties(SDL_DisplayID id) { (void)id; return 9; }
static void SDL_free(void *p) { (void)p; }
static SDL_Window *g_win;
static float SDL_GetWindowPixelDensity(SDL_Window *w) { return w->density; }
static bool SDL_SetWindowSize(SDL_Window *w, int x, int y) { w->w = x, w->h = y; return true; }
typedef uint64_t SDL_WindowFlags;
static int refusals, asked_for, naps_ms;
static SDL_Window made;
static SDL_Window *SDL_CreateWindow(const char *title, int w, int h, SDL_WindowFlags f) {
    (void)title;
    asked_for++, made.w = w, made.h = h;
    return refusals-- > 0 || f != 5 ? NULL : &made;
}
static void plat_sleep_ms(uint32_t ms) { naps_ms += (int)ms; }

#define getenv(k) start_display
#include "pieces.inc"
#undef getenv

static int hdr(SDL_Window *w) {
    float white, head;
    return wsys_hdr_of(w, &white, &head);
}

int main(void) {
    SDL_Window win = {1, 1, 203, 4.5f, 1, 0, 0};
    float white, head;
    assert(wsys_hdr_of(&win, &white, &head) == 1 && white == 203 && head == 4.5f);
    assert(wsys_hdr_of(NULL, &white, &head) == -1);
    win.white = 1, win.headroom = 10000 / 203.0f;        // SDL 3.4 on Wayland: no white, so HDR10's reference (#1240)
    assert(wsys_hdr_of(&win, &white, &head) == 1 && white > 2.53f && white < 2.54f && head == 10000 / 203.0f);
    driver = "windows";
    assert(wsys_hdr_of(&win, &white, &head) == 1 && white == 1);   // Windows' slider at its lowest is 80 nits
    driver = "wayland", win.white = 203, win.headroom = 4.5f;
    win.hdr = 0;
    assert(hdr(&win) == 0);                              // Wayland says SDR
    display_hdr = 1;
    assert(hdr(&win) == -1);                             // the window SDR on an output in HDR (labwc, #1240)
    driver = "x11";
    assert(hdr(&win) == 0);
    driver = "wayland", display_hdr = 0;
    force = "1";
    assert(hdr(&win) == -1);                             // MKW_HDR_FORCE: the surface decides (#788)
    force = "0";
    assert(hdr(&win) == 0);
    force = NULL, driver = "x11";
    assert(hdr(&win) == 0);                              // X11 never knows: SDR
    gamescope = "gamescope-0";
    assert(hdr(&win) == -1);                             // inside gamescope: the surface decides
    win.has_hdr = 0;
    assert(hdr(&win) == -1);

    assert(steam_video_driver() == NULL && inits == 0);  // not started by Steam
    steam_drv = "x11";
    assert(!strcmp(steam_video_driver(), "x11"));        // no display in HDR: X11 for Steam's controller
    display_hdr = 1;
    assert(steam_video_driver() == NULL);                // a display in HDR: native Wayland keeps it
    hdr_mode = "off";
    int asked = inits;
    assert(!strcmp(steam_video_driver(), "x11") && inits == asked);   // MKW_HDR off: SDR, no display query

    SDL_Window w = {0, 0, 0, 0, 1.0f, 0, 0};
    g_win = &w;
    set_pixel_size(2560, 1440);
    assert(w.w == 2560 && w.h == 1440);                  // Windows: density 1 whatever the text scale
    w.density = 1.25f;
    set_pixel_size(2560, 1440);
    assert(w.w == 2048 && w.h == 1152);                  // a scaled Wayland window: its units
    w.density = 0;
    set_pixel_size(1280, 720);
    assert(w.w == 1280);                                 // no density reported: 1

    SDL_DisplayMode m;
    assert(!exclusive_mode(1, &m));                      // "desktop": borderless
    mode_v = "1920x1080@120";
    assert(exclusive_mode(1, &m) && m.w == 1920 && m.refresh_rate == 120);
    mode_v = "1920x1080";
    assert(exclusive_mode(0, &m) && m.h == 1080);        // no refresh rate named
    mode_v = "1280x720@60";
    assert(!exclusive_mode(1, &m));                      // the display does not list it: borderless
    mode_v = "100x100";
    assert(!exclusive_mode(1, &m));

    assert(chosen_display(0) == 0);                      // auto, not opened from the start screen
    start_display = "Acer 4K PJ";
    assert(chosen_display(0) == 2);                      // auto: where the start screen was
    display_v = "1";
    assert(chosen_display(0) == 1);
    display_v = "acer";
    assert(chosen_display(0) == 2);
    display_v = "3";
    assert(chosen_display(0) == 0);                      // no such display: the system's

    assert(create_window(640, 360, 5) == &made && made.w == 640 && made.h == 360);
    assert(asked_for == 1 && !naps_ms);                  // taken at once: no wait
    refusals = 7, asked_for = 0;
    assert(create_window(640, 360, 5) == &made && asked_for == 8);
    refusals = 1000, asked_for = naps_ms = 0;
    assert(!create_window(640, 360, 5) && asked_for > 20 && naps_ms >= 900 && naps_ms <= 1100);   // a second, then no window

    char v[8][24];
    assert(list_modes(1, v, 8) == 3);                    // 16:9 only, 119.88 and 120 Hz once
    assert(!strcmp(v[0], "3840x2160@60") && !strcmp(v[1], "1920x1080@120") && !strcmp(v[2], "1920x1080@60"));
    assert(list_modes(1, v, 2) == 2);
    puts("ok");
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    heads = (
        "int wsys_hdr_of(",
        "static const char *steam_video_driver(",
        "static void set_pixel_size(",
        "static int exclusive_mode(",
        "static SDL_DisplayID chosen_display(",
        "static int list_modes(",
    )
    pieces = "".join(srccut.function(SOURCE, h) for h in heads)
    pieces += srccut.between(SOURCE, "#define WINDOW_TRIES", "static void open_window(")
    return srccut.build(tmp_path_factory.mktemp("gfx_window_sdl"), HARNESS, {"pieces.inc": pieces},
                        flags=("-std=gnu11", "-Wall", "-Werror"))  # fmt: skip


def test_window_decisions(exe: Path) -> None:
    r = srccut.run(exe)
    assert r.returncode == 0 and r.stdout == "ok\n", r.stdout + r.stderr
