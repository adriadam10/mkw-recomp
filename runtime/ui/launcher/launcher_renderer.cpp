#include "ui/launcher/launcher_renderer.h"

#include <SDL3/SDL_hints.h>

extern "C" void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

SDL_Renderer *launcher_create_renderer(SDL_Window *win) {
    const char *requested = SDL_GetHint(SDL_HINT_RENDER_DRIVER);
    if (requested && *requested) return SDL_CreateRenderer(win, nullptr);

#ifdef _WIN32
    return SDL_CreateRenderer(win, nullptr);   // Direct3D 11, as every release so far: the bug below is Linux's EGL
#else
    // The default OpenGL renderer can initialize but fail to present (EGL_BAD_SURFACE on GNOME Wayland, #989).
    // Prefer Vulkan, but let SDL choose another renderer so the launcher can still show GPU diagnostics.
    SDL_Renderer *ren = SDL_CreateRenderer(win, "vulkan");
    if (ren) return ren;
    rt_log("launcher: Vulkan renderer unavailable (%s); trying SDL default", SDL_GetError());
    return SDL_CreateRenderer(win, nullptr);
#endif
}
