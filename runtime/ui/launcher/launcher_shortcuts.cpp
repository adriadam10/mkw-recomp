// The desktop shortcut and Add to Steam (launcher_shortcuts.h). Steam's library images are drawn with Dear ImGui in the
// classic start screen's look (its backdrop, the port's logo, Roboto) in a context and a font atlas of their own, so
// they come out the same from either start screen and neither loses the fonts it is drawn with.
#include "ui/launcher/launcher_shortcuts.h"

#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "backends/imgui_impl_sdlrenderer3.h"
#include "imgui.h"
#include "ui/launcher/launcher_backdrop.h"
#include "ui/launcher/launcher_logo.h"
#include "ui/launcher/launcher_look.h"
#include "ui/menu/menu_look.h"

extern "C" {
#include "cfg.h"
#include "platform/platform.h"
#include "ui_text.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
}

static const char kTitle[] = "Mario Kart World";

bool shortcut_target(char *exe, size_t cap) {
    const char *appimage = getenv("APPIMAGE");
    if (appimage && *appimage && strlen(appimage) < cap) return snprintf(exe, cap, "%s", appimage), true;
    return plat_exe_path(exe, cap) != 0;
}

void shortcut_desktop(const char *exe_dir, char *note, size_t cap) {
    char exe[1100], made[1100];
    if (!shortcut_target(exe, sizeof exe)) return;
    int ok = plat_desktop_shortcut(kTitle, exe, exe_dir, made, sizeof made);
    snprintf(note, cap, menu_text(ok ? UI_LAUNCH_SHORTCUT_DONE : UI_LAUNCH_SHORTCUT_FAILED), made);
    rt_log("launcher: desktop shortcut %s %s", ok ? "made:" : "failed", ok ? made : "");
}

// ---- Steam's library images
enum { ART_PORTRAIT, ART_WIDE, ART_HERO, ART_LOGO, ART_ICON };

static ImFont *g_big;   // Roboto for the title, in the images' own atlas

// The width of art_header's logo and title at logo m px and title t px.
static float art_header_w(float m, float t) { return m * 1.28f + g_big->CalcTextSizeA(t, FLT_MAX, 0, kTitle).x; }

// The port's logo and the title, as the main page's header, its top left at p: the logo m px, the title t px.
static void art_header(ImDrawList *dl, ImVec2 p, float m, float t, bool sub) {
    launcher_logo(dl, p, m);
    float x = p.x + m + m * 0.28f, sh = t * 0.42f, gap = t * 0.08f, th = t + (sub ? gap + sh : 0);
    float y = p.y + (m - th) * 0.5f;
    dl->AddText(g_big, t, ImVec2(x, y), LOOK_TEXT, kTitle);
    if (sub) dl->AddText(nullptr, sh, ImVec2(x + t * 0.03f, y + t + gap), LOOK_HEADING, menu_text(UI_LAUNCH_SUBTITLE));
}

// One of Steam's library images in the start screen's look: its backdrop (the waving chequered flag, or the player's
// splash.png), the port's logo and the title; no art of the game. Drawn into a render target and saved as PNG.
static bool art_one(SDL_Renderer *ren, int kind, int w, int h, const char *path) {
    SDL_Texture *t = SDL_CreateTexture(ren, SDL_PIXELFORMAT_RGBA32, SDL_TEXTUREACCESS_TARGET, w, h);
    if (!t) return false;
    SDL_SetRenderTarget(ren, t);
    SDL_SetRenderDrawColor(ren, 0, 0, 0, 0);
    SDL_RenderClear(ren);
    ImGuiIO &io = ImGui::GetIO();
    ImGui_ImplSDLRenderer3_NewFrame();
    io.DisplaySize = ImVec2((float)w, (float)h);
    io.DisplayFramebufferScale = ImVec2(1, 1);
    ImGui::NewFrame();
    ImDrawList *dl = ImGui::GetBackgroundDrawList();
    float fw = (float)w, fh = (float)h;
    ImU32 dark = IM_COL32(18, 21, 27, 230), none = IM_COL32(18, 21, 27, 0);
    if (kind == ART_PORTRAIT || kind == ART_WIDE || kind == ART_HERO) backdrop_draw(dl, fw, fh, true);
    if (kind == ART_PORTRAIT) {   // a box's front: the logo and the title centred low, over a dark band
        dl->AddRectFilledMultiColor(ImVec2(0, fh * 0.45f), ImVec2(fw, fh), none, none, dark, dark);
        float m = fw * 0.34f, px = fw * 0.105f;
        launcher_logo(dl, ImVec2((fw - m) * 0.5f, fh * 0.50f), m);
        ImVec2 ts = g_big->CalcTextSizeA(px, FLT_MAX, 0, kTitle);
        dl->AddText(g_big, px, ImVec2((fw - ts.x) * 0.5f, fh * 0.50f + m + px * 0.35f), LOOK_TEXT, kTitle);
        const char *sub = menu_text(UI_LAUNCH_SUBTITLE);
        float st = px * 0.42f;
        ImVec2 ss = ImGui::GetFont()->CalcTextSizeA(st, FLT_MAX, 0, sub);
        dl->AddText(nullptr, st, ImVec2((fw - ss.x) * 0.5f, fh * 0.50f + m + px * 1.45f), LOOK_HEADING, sub);
    } else if (kind == ART_WIDE) {   // the main page's header on the left, over a dark side
        dl->AddRectFilledMultiColor(ImVec2(0, 0), ImVec2(fw * 0.7f, fh), dark, none, none, dark);
        float m = fh * 0.30f;
        art_header(dl, ImVec2(fw * 0.07f, (fh - m) * 0.5f), m, m * 0.62f, true);
    } else if (kind == ART_LOGO) {   // over Steam's hero: the header alone, on nothing, as wide as fits
        float m = fh * 0.8f, k = fminf(1.0f, fw * 0.96f / art_header_w(m, m * 0.62f));
        m *= k;
        art_header(dl, ImVec2((fw - art_header_w(m, m * 0.62f)) * 0.5f, (fh - m) * 0.5f), m, m * 0.62f, false);
    } else if (kind == ART_ICON) {
        launcher_logo(dl, ImVec2(0, 0), fw);
    }
    ImGui::Render();
    ImGui_ImplSDLRenderer3_RenderDrawData(ImGui::GetDrawData(), ren);
    SDL_Surface *px = SDL_RenderReadPixels(ren, nullptr);
    if (px && (kind == ART_LOGO || kind == ART_ICON)) {   // on nothing: the edges blended with the clear black, undone
        SDL_Surface *c = SDL_ConvertSurface(px, SDL_PIXELFORMAT_RGBA32);
        SDL_DestroySurface(px);
        px = c;
        for (int y = 0; px && y < px->h; y++) {
            uint8_t *r = (uint8_t *)px->pixels + (size_t)y * px->pitch;
            for (int x = 0; x < px->w; x++, r += 4)
                if (r[3] && r[3] < 255)
                    for (int i = 0; i < 3; i++) r[i] = (uint8_t)(r[i] * 255 / r[3] > 255 ? 255 : r[i] * 255 / r[3]);
        }
    }
    bool ok = px && SDL_SavePNG(px, path);
    SDL_DestroySurface(px);
    SDL_SetRenderTarget(ren, nullptr);
    SDL_DestroyTexture(t);
    return ok;
}

// The five images into dir; how many were written. Big Picture and Gaming Mode show a console's library, and a grey
// tile or a bare flag looked like a tool there (17/11/2026).
static int art_all(SDL_Renderer *ren, const char *exe_dir, const char *dir) {
    static const struct { int kind, w, h; const char *name; } kArt[] = {
        {ART_PORTRAIT, 600, 900, "portrait.png"}, {ART_WIDE, 920, 430, "wide.png"}, {ART_HERO, 1920, 620, "hero.png"},
        {ART_LOGO, 1280, 360, "logo.png"},        {ART_ICON, 256, 256, "icon.png"}};
    const float scale = 2.0f;   // twice the 1080-line size: the titles are up to 200 px high, not stretched from 60
    bool splash = !backdrop_has_picture();   // the new start screen has no backdrop: the player's picture for these only
    if (splash) backdrop_load(ren, exe_dir);
    ImGuiContext *host = ImGui::GetCurrentContext(), *own = ImGui::CreateContext();
    ImGui::SetCurrentContext(own);
    ImGui::GetIO().IniFilename = ImGui::GetIO().LogFilename = nullptr;
    menu_look_fonts(scale);
    g_big = menu_look_font_at(60.0f * scale);
    int drawn = 0;
    if (ImGui_ImplSDLRenderer3_Init(ren)) {
        for (const auto &a : kArt) {
            char path[PLAT_PATH_MAX * 2 + 32];
            snprintf(path, sizeof path, "%s/%s", dir, a.name);
            drawn += art_one(ren, a.kind, a.w, a.h, path);
        }
        ImGui_ImplSDLRenderer3_Shutdown();
    }
    g_big = nullptr;
    ImGui::DestroyContext(own);
    ImGui::SetCurrentContext(host);
    if (splash) backdrop_free();
    return drawn;
}

static bool g_steam_asked;

void steam_add(void) { g_steam_asked = true; }

void steam_add_tick(SDL_Renderer *ren, const char *exe_dir) {
    static int frame;
    if (frame < 2 && ++frame == 2 && getenv("MKW_LAUNCHER_STEAM_ART")) g_steam_asked = true;
    if (!g_steam_asked) return;
    g_steam_asked = false;
    char dir[PLAT_PATH_MAX * 2], exe[PLAT_PATH_MAX * 2];
    snprintf(dir, sizeof dir, "%s/steam-art", cfg_game_dir());
    SDL_CreateDirectory(dir);
    int drawn = art_all(ren, exe_dir, dir);
    rt_log("launcher: Steam's library images drawn: %d of 5 in %s", drawn, dir);
    if (!shortcut_target(exe, sizeof exe)) return;
    const char *args[] = {"add", "--name", kTitle, "--exe", exe, "--dir", exe_dir, drawn == 5 ? "--art" : nullptr, dir, nullptr};
    tool_start(exe_dir, TOOL_JOB_STEAM, "prepare/steam.py", args);
}

// Steam open: steam.py writes nothing then, since Steam writes its own list over the file while it runs.
void steam_add_note(const ToolState &job, char *note, size_t cap, bool *failed) {
    int users = 0, skipped = 0;
    *failed = job.job == TOOL_JOB_STEAM && job.phase == TOOL_FAILED;
    note[0] = 0;
    if (job.job == TOOL_JOB_STEAM && job.phase == TOOL_DONE && sscanf(job.line, "%d %d", &users, &skipped) >= 1) {
        if (skipped) {
            *failed = true;
            snprintf(note, cap, menu_text(UI_TOOLS_STEAM_PARTIAL), users, users + skipped);
        } else {
            snprintf(note, cap, "%s", menu_text(UI_TOOLS_STEAM_DONE));
        }
    } else if (*failed && !strncmp(job.line, "running", 7)) {
        snprintf(note, cap, "%s", menu_text(UI_TOOLS_STEAM_RUNNING));
    } else if (*failed) {
        snprintf(note, cap, menu_text(UI_TOOLS_FAILED),
                 !strncmp(job.line, "nosteam", 7) ? menu_text(UI_TOOLS_STEAM_NONE) : job.line);
    }
}
