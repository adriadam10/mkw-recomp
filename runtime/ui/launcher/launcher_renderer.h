// SDL renderer selection shared by the classic launcher and the native shell.
#pragma once

#include <SDL3/SDL_render.h>

SDL_Renderer *launcher_create_renderer(SDL_Window *win);
