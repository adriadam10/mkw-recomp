// The start screen's update (launcher_update.h). The work is done by setup/recomp-update, a program shared with other
// recomps (github.com/adriadam10/recomp-update, MIT): it asks GitHub, downloads, checks, puts the new files in place and
// takes them back out for Undo; a thread of ours reads its lines, as launcher_setup.cpp does prepare.py's.
//   Windows  each top entry of the new package (mkw.exe, its DLLs, setup/, licenses/) takes the place of the one next to
//            the program, which goes to update-previous/; if one cannot, all go back.
//   Linux    the new AppImage replaces $APPIMAGE, kept as <AppImage>.previous, and this process becomes it (execv): its
//            AppRun copies the new mkw over this one, which a running mkw would refuse (text file busy).
// Before either swap (and before an Undo), every player's saves are zipped into <game>/backups/ (backup_saves).
// The mark update-done next to the program tells the next start to remove what is left and set up again what changed.
// The offer itself follows hookshot's host/hos_update.c (GPL-3.0, idea only).
#include <SDL3/SDL.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <filesystem>
#include <string>
#include <thread>
#include <vector>
#else
#include <unistd.h>
#endif

#include "ui/launcher/launcher_players.h"
#include "ui/launcher/launcher_proc.h"
#include "ui/launcher/launcher_update.h"
#include "ui/launcher/launcher_setup.h"

extern "C" {
#include "cfg.h"
#include "platform/platform.h"
void rt_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
extern const char rt_port_version[];
}

static SDL_Mutex *g_lock;
static UpdateState g_state;
static SDL_Process *g_proc;
static bool g_preparing;    // g_proc is the new package's prepare.py --next, not recomp-update
static bool g_manual_check;
static char g_dest[1200];   // where the download goes
static char g_game[1200];   // the game folder the update is set up in, beside the version played
static char g_cache[1220];  // its cache/, where recomp-update keeps until when GitHub wants no more questions

static bool read_lines(const char *path, char *a, size_t acap, char *b, size_t bcap);

static void set_state(void (*fn)(UpdateState &, const char *), const char *arg) {
    SDL_LockMutex(g_lock);
    fn(g_state, arg);
    SDL_UnlockMutex(g_lock);
}

static void fail(UpdateState &s, const char *why) {
    s.phase = UPDATE_FAILED;
    snprintf(s.error, sizeof s.error, "%s", why);
}

// The package's recomp-update; a source checkout has no update (it is updated with git).
bool update_tool(const char *exe_dir, char *tool, size_t cap) {
#ifdef _WIN32
    snprintf(tool, cap, "%s/setup/recomp-update.exe", exe_dir);
#else
    snprintf(tool, cap, "%s/setup/recomp-update", exe_dir);
#endif
    return plat_file_exists(tool);
}

static const char *update_repo(void) {
    const char *repo = getenv("MKW_UPDATE_REPO");   // tests, forks
    return repo && *repo ? repo : "adriadam10/mkw-recomp";
}

// What a test or the player set for the update, under the names recomp-update reads. The token stays out of MKW_*, which
// the runner records in reports.
void update_env(void) {
    const char *const names[][2] = {{"MKW_UPDATE_API", "RECOMP_UPDATE_API"}, {"MKWRECOMP_GITHUB_TOKEN", "RECOMP_UPDATE_TOKEN"}};
    for (const auto &n : names)
        if (const char *v = getenv(n[0])) SDL_SetEnvironmentVariable(SDL_GetEnvironment(), n[1], v, true);
}

// What the update replaces: the program's folder, or the AppImage.
static const char *replaced(const char *exe_dir) {
#ifdef _WIN32
    return exe_dir;
#else
    (void)exe_dir;
    return getenv("APPIMAGE");
#endif
}

// How the name of this package ends (tools/build/release.py). A -noavx2 package (it carries setup/cpu-level) updates to
// the same kind: the normal one would not start on its CPU.
static const char *package_end(const char *exe_dir) {
    char p[1300], level[16];
    snprintf(p, sizeof p, "%s/setup/cpu-level", exe_dir);
    bool v2 = read_lines(p, level, sizeof level, nullptr, 0) && !strcmp(level, "v2");
#ifdef _WIN32
    return v2 ? "-windows-x64-noavx2.zip" : "-windows-x64.zip";
#elif defined(__aarch64__)
    (void)v2;
    return "-aarch64.AppImage";
#else
    return v2 ? "-x86_64-noavx2.AppImage" : "-x86_64.AppImage";
#endif
}

// Packaged and replaceable: on Linux only the AppImage (APPIMAGE, set by its runtime), whose folder takes the download.
// dest is the folder recomp-update downloads to.
static bool installable(const char *exe_dir, char *dest, size_t cap) {
    char tool[1200];
    if (!update_tool(exe_dir, tool, sizeof tool)) return false;
#ifdef _WIN32
    snprintf(dest, cap, "%s/update", exe_dir);
    return true;
#else
    const char *app = replaced(exe_dir);
    if (!app || !*app || strlen(app) >= cap) return false;
    snprintf(dest, cap, "%s", app);
    char *cut = strrchr(dest, '/');
    if (!cut) return false;
    snprintf(cut, cap - (size_t)(cut - dest), "/.mkw-recomp-update");
    return true;
#endif
}

// The mark of a finished download, <dest>/ready: its tag and the package's path. A later start that is offered the
// same release sets it up beside again (prepare.py --next resumes, or finds it done) instead of downloading it again.
static void ready_mark(char *p, size_t cap) {
    snprintf(p, cap, "%s/ready", g_dest);
}

// One event line of the new package's prepare.py --next (its header lists them).
static void on_prepare_line(UpdateState &s, char *line, char *arg) {
    if (!strcmp(line, "step") && arg) {
        int i = setup_step_index(arg);
        if (i >= 0) s.step = i, s.done = s.total = 0;
    } else if (!strcmp(line, "progress") && arg) {
        sscanf(arg, "%lld %lld", &s.done, &s.total);
    } else if (!strcmp(line, "error") && arg) {
        char *why = strchr(arg, ' ');
        snprintf(s.error, sizeof s.error, "%s", why && why[1] ? why + 1 : arg);
    }
}

// One event line of recomp-update (its --help lists them) or of the new package's prepare.py --next (its header does).
static void on_line(char *line) {
    rt_log("update: %s", line);
    char *arg = strchr(line, ' ');
    if (arg) *arg++ = 0;
    SDL_LockMutex(g_lock);
    UpdateState &s = g_state;
    if (g_preparing) {
        on_prepare_line(s, line, arg);
    } else if (!strcmp(line, "update") && arg) {
        long long b = 0;
        if (sscanf(arg, "%95s %lld", s.tag, &b) == 2) s.bytes = b, s.phase = UPDATE_OFFER;
    } else if (!strcmp(line, "latest")) {
        s.phase = g_manual_check ? UPDATE_CURRENT : UPDATE_IDLE;
    } else if (!strcmp(line, "progress") && arg) {
        sscanf(arg, "%lld %lld", &s.done, &s.total);
    } else if (!strcmp(line, "ready") && arg) {
        snprintf(s.path, sizeof s.path, "%s", arg);
        s.phase = UPDATE_READY;
    } else if (!strcmp(line, "error") && arg && (s.phase != UPDATE_CHECKING || g_manual_check)) {
        fail(s, arg);
    }
    SDL_UnlockMutex(g_lock);
}

static bool spawn(const char *const *args, bool preparing);
static bool write_lines(const char *path, const char *a, const char *b);

// The downloaded package's prepare.py --next: the update set up in setup-next/ beside the version played, at low
// priority, while the player plays on (#429: before, the download was installed at once and the new version's start
// set everything up, with no way back to the version in place). Linux: the new AppImage's own entry (AppRun
// --prepare-next), which runs its tools without copying its mkw over the running one.
static void prepare_next(void) {
    UpdateState s = update_state();
    const char *ver = s.tag[0] == 'v' ? s.tag + 1 : s.tag;   // prepare.py --port, the version as the build spells it
#ifdef _WIN32
    char python[1300], script[1300];
    snprintf(python, sizeof python, "%s/setup/python/python.exe", s.path);
    snprintf(script, sizeof script, "%s/setup/src/tools/prepare/nextsetup.py", s.path);
    bool can = plat_file_exists(script);   // a package from before --next: its start sets up as before
    snprintf(script, sizeof script, "%s/setup/src/tools/prepare/prepare.py", s.path);
    const char *args[] = {python, SETUP_PY_FLAGS, script, "--game", g_game, "--runtime", s.path, "--next", "--port", ver, nullptr};
#else
    bool can = true;   // only newer releases are offered, and every one since this has the AppRun entry
    const char *args[] = {s.path, "--prepare-next", "--game", g_game, "--port", ver, nullptr};
#endif
    SDL_LockMutex(g_lock);
    g_state.phase = can && g_game[0] ? UPDATE_PREPARING : UPDATE_PREPARED;
    g_state.step = -1, g_state.done = g_state.total = 0, g_state.error[0] = 0;
    SDL_UnlockMutex(g_lock);
    if (!can || !g_game[0]) return;
    rt_log("update: setting %s up beside this version in %s", s.tag, g_game);
    if (!spawn(args, true)) {
        SDL_LockMutex(g_lock);
        g_state.phase = UPDATE_PREPARED;
        snprintf(g_state.error, sizeof g_state.error, "%s", SDL_GetError());
        SDL_UnlockMutex(g_lock);
    }
}

static int SDLCALL reader(void *) {
    SDL_IOStream *out = SDL_GetProcessOutput(g_proc);
    char line[2048];
    size_t n = 0;
    char c;
    for (;;) {
        if (SDL_ReadIO(out, &c, 1) != 1) {   // the pipe does not block: no data yet is not the end
            if (SDL_GetIOStatus(out) != SDL_IO_STATUS_NOT_READY) break;
            SDL_Delay(20);
            continue;
        }
        if (c == '\r') continue;
        if (c != '\n') {
            if (n + 1 < sizeof line) line[n++] = c;
            continue;
        }
        line[n] = 0;
        n = 0;
        on_line(line);
    }
    int code = -1;
    proc_wait(g_proc, true, &code);
    SDL_DestroyProcess(g_proc);
    bool prepare = false;
    char mark[1300], tag[96], path[1200];
    ready_mark(mark, sizeof mark);
    SDL_LockMutex(g_lock);
    g_proc = nullptr;
    if (g_preparing) {   // done or not, the update can be installed: a failure leaves its start to set up as before
        g_state.phase = UPDATE_PREPARED;
        if (code && !g_state.error[0]) snprintf(g_state.error, sizeof g_state.error, "stopped (code %d)", code);
    } else {
        // Unexpected EOF or a failed automatic check stays quiet. The Tools page keeps a manual result.
        if (g_state.phase == UPDATE_CHECKING) {
            if (g_manual_check) fail(g_state, "the update check stopped");
            else g_state.phase = UPDATE_IDLE;
        }
        if (g_state.phase == UPDATE_FETCHING) fail(g_state, code ? "the download stopped" : "no package came");
        // offered a release already downloaded by an earlier start: set up beside again, no download
        if (g_state.phase == UPDATE_OFFER && read_lines(mark, tag, sizeof tag, path, sizeof path) &&
            !strcmp(tag, g_state.tag) && SDL_GetPathInfo(path, nullptr)) {
            snprintf(g_state.path, sizeof g_state.path, "%s", path);
            g_state.phase = UPDATE_READY;
        }
        prepare = g_state.phase == UPDATE_READY;
    }
    UpdateState s = g_state;
    SDL_UnlockMutex(g_lock);
    rt_log("update: ended with code %d", code);
    if (prepare) {
        write_lines(mark, s.tag, s.path);
        prepare_next();
    }
    return 0;
}

static bool spawn(const char *const *args, bool preparing) {
    g_preparing = preparing;
    g_proc = proc_spawn(args, true);
    if (!g_proc) {
        rt_log("update: cannot start %s: %s", args[0], SDL_GetError());
        return false;
    }
    SDL_DetachThread(SDL_CreateThread(reader, "update", nullptr));
    return true;
}

bool updates_managed_externally(void) {
    const char *launcher = SDL_getenv("RECOMPLAUNCHER");
    return launcher && !strcmp(launcher, "1");
}

void update_check_start(const char *exe_dir, bool manual) {
    if (updates_managed_externally()) return;
    if (!manual && !cfg_bool("MKW_UPDATE_CHECK")) return;
    if (!g_lock) g_lock = SDL_CreateMutex();
    SDL_LockMutex(g_lock);
    if (g_proc || g_state.phase == UPDATE_READY || g_state.phase == UPDATE_PREPARING ||
        g_state.phase == UPDATE_PREPARED) {
        SDL_UnlockMutex(g_lock);
        return;
    }
    char tool[1200];
    if (!installable(exe_dir, g_dest, sizeof g_dest) || !update_tool(exe_dir, tool, sizeof tool)) {
        if (manual) {
            g_state = UpdateState{};
            fail(g_state, "this installation cannot check for updates");
        }
        SDL_UnlockMutex(g_lock);
        return;
    }
    snprintf(g_game, sizeof g_game, "%s", cfg_game_dir() ? cfg_game_dir() : "");
    snprintf(g_cache, sizeof g_cache, "%s/cache", g_game[0] ? g_game : exe_dir);
    g_manual_check = manual;
    g_state = UpdateState{};
    g_state.phase = UPDATE_CHECKING;
    g_state.step = -1;
    SDL_UnlockMutex(g_lock);
    update_env();
    const char *as = getenv("MKW_UPDATE_AS");   // a test: compare as that version
    const char *args[] = {tool, "check", "--repo", update_repo(), "--package", package_end(exe_dir), "--version",
                          as && *as ? as : rt_port_version, "--cache", g_cache, nullptr};
    if (!spawn(args, false)) {
        if (manual) set_state(fail, SDL_GetError());
        else g_state.phase = UPDATE_IDLE;
    }
}

void update_fetch_start(const char *exe_dir) {
    UpdateState s = update_state();
    char tool[1200];
    // offered, or a download that failed and is tried again (its release is still known)
    bool again = s.phase == UPDATE_FAILED && s.tag[0] && s.bytes > 0;
    if ((s.phase != UPDATE_OFFER && !again) || g_proc || !update_tool(exe_dir, tool, sizeof tool)) return;
    SDL_LockMutex(g_lock);
    g_state.phase = UPDATE_FETCHING;
    g_state.done = 0, g_state.total = s.bytes;
    SDL_UnlockMutex(g_lock);
    const char *args[] = {tool, "fetch", "--repo", update_repo(), "--package", package_end(exe_dir), "--tag", s.tag,
                          "--at", replaced(exe_dir), "--name", "mkw-recomp", "--cache", g_cache,
#ifdef _WIN32
                          "--has", "mkw.exe",
#endif
                          nullptr};
    if (!spawn(args, false)) set_state(fail, SDL_GetError());
}

UpdateState update_state(void) {
    if (!g_lock) return g_state;
    SDL_LockMutex(g_lock);
    UpdateState s = g_state;
    SDL_UnlockMutex(g_lock);
    return s;
}

// The small files of the update (its mark, a kept version's tag), through SDL: it takes the UTF-8 paths, which fopen
// reads in the ANSI code page on Windows.
static bool write_lines(const char *path, const char *a, const char *b) {
    SDL_IOStream *io = SDL_IOFromFile(path, "wb");
    if (!io) return false;
    bool ok = SDL_IOprintf(io, "%s\n%s\n", a, b) > 0;
    return SDL_CloseIO(io) && ok;
}

// The file's first two lines into a and b (b may be NULL); false when the file is not there.
static bool read_lines(const char *path, char *a, size_t acap, char *b, size_t bcap) {
    char *data = (char *)SDL_LoadFile(path, nullptr);
    a[0] = 0;
    if (b) b[0] = 0;
    if (!data) return false;
    size_t n = strcspn(data, "\r\n");
    snprintf(a, acap, "%.*s", (int)n, data);
    if (b) {
        const char *s = data + n + strspn(data + n, "\r\n");
        snprintf(b, bcap, "%.*s", (int)strcspn(s, "\r\n"), s);
    }
    SDL_free(data);
    return true;
}

// The mark the next start reads (update_just_installed): the version now in place and the one it replaced.
static bool write_mark(const char *exe_dir, const char *tag, const char *replaced) {
    char p[1200];
    snprintf(p, sizeof p, "%s/update-done", exe_dir);
    return write_lines(p, tag, replaced);
}

// Runs recomp-update to its end: what it does to the files (install, undo) takes milliseconds. False: why says what failed.
static bool run_update(const char *const *args, char *why, size_t cap) {
    snprintf(why, cap, "the update stopped");
    SDL_Process *p = proc_spawn(args, true);
    if (!p) return snprintf(why, cap, "%s", SDL_GetError()), false;
    size_t n = 0;
    int code = -1;
    char *said = (char *)proc_read(p, &n, &code);
    if (said) {
        said[strcspn(said, "\r\n")] = 0;
        rt_log("update: %s", said);
        if (!strncmp(said, "error ", 6)) snprintf(why, cap, "%s", said + 6);
        SDL_free(said);
    }
    SDL_DestroyProcess(p);
    return code == 0;
}

// Every player's saves zipped into <game>/backups/ (tools/prepare/saves.py, as the Tools page's Back up) before an
// update or an Undo changes the program: a version that damages a save at its first start leaves this copy, with no
// step for the player to remember (#1106 asked them to back up by hand). The profile is a few MB; the wait is capped
// so a stuck backup never holds the update, and a failed one is logged, not fatal: the swap does not touch the profile.
static void backup_saves(const char *exe_dir, const char *why) {
    char base[1200], dest[1300], python[1200], script[1200], name[160];
    launcher_profile_base(base, sizeof base);
    if (!base[0] || !setup_tool(exe_dir, "prepare/saves.py", python, script, sizeof python)) return;
    snprintf(dest, sizeof dest, "%s/backups", cfg_game_dir());
    snprintf(name, sizeof name, "%s-%s", why, rt_port_version);
    const char *args[] = {python, SETUP_PY_FLAGS, script, "backup", "--profile", base, "--dest", dest, "--name", name, nullptr};
    SDL_Process *p = proc_spawn(args, false);
    if (!p) {
        rt_log("update: save backup not started: %s", SDL_GetError());
        return;
    }
    int code = -1;
    Uint64 end = SDL_GetTicks() + 30000;
    while (!proc_wait(p, false, &code) && SDL_GetTicks() < end) SDL_Delay(50);
    if (code != 0) rt_log("update: save backup of %s %s (exit %d): the update goes on", base,
                          SDL_GetTicks() >= end ? "timed out" : "failed", code);
    else rt_log("update: saves of %s backed up to %s", base, dest);
    SDL_DestroyProcess(p);
}

int update_apply(const char *exe_dir) {
    UpdateState s = update_state();
    if (s.phase != UPDATE_PREPARED && s.phase != UPDATE_READY) return 0;
    backup_saves(exe_dir, "before-update-from");
    char mark[1300];
    ready_mark(mark, sizeof mark);
    SDL_RemovePath(mark);   // installed: no later start sets it up beside again
    char tool[1200], why[1700];
    const char *at = replaced(exe_dir);
    if (!at || !update_tool(exe_dir, tool, sizeof tool)) {
        set_state(fail, "not started from the package");
        return 0;
    }
    const char *args[] = {tool, "install", "--at", at, "--name", "mkw-recomp", "--keep", rt_port_version, nullptr};
    if (!run_update(args, why, sizeof why)) {
        set_state(fail, why);
        return 0;
    }
    write_mark(exe_dir, s.tag, rt_port_version);
    rt_log("update: %s installed, starting it", s.tag);
    return 1;
}

int update_previous(const char *exe_dir, char *tag, unsigned cap) {
    if (updates_managed_externally()) return 0;
    char p[1200];
    // read here, and not asked of recomp-update: the Tools page wants it every frame
#ifdef _WIN32
    snprintf(p, sizeof p, "%s/update-previous/version", exe_dir);
#else
    const char *app = replaced(exe_dir);
    if (!app) return tag[0] = 0, 0;
    snprintf(p, sizeof p, "%s.previous", app);
    if (!plat_file_exists(p)) return tag[0] = 0, 0;
    snprintf(p, sizeof p, "%s.previous.version", app);
#endif
    read_lines(p, tag, cap, nullptr, 0);
    return tag[0] != 0;
}

int update_revert(const char *exe_dir, char *why, unsigned cap) {
    char tag[96];
    if (!update_previous(exe_dir, tag, sizeof tag)) return snprintf(why, cap, "no version kept"), 0;
    backup_saves(exe_dir, "before-undo-from");
    char tool[1200];
    if (!update_tool(exe_dir, tool, sizeof tool)) return snprintf(why, cap, "no recomp-update in this package"), 0;
    const char *args[] = {tool, "undo", "--at", replaced(exe_dir), "--name", "mkw-recomp", "--version", rt_port_version, nullptr};
    if (!run_update(args, why, cap)) return 0;
    write_mark(exe_dir, tag, rt_port_version);   // as an update: the next start sets up again what differs
    rt_log("update: back to %s, starting it", tag);
    return 1;
}

void update_relaunch(const char *exe_dir) {
#ifdef _WIN32
    char exe[1200];
    snprintf(exe, sizeof exe, "%s/mkw.exe", exe_dir);
    const char *args[] = {exe, nullptr};
    SDL_Process *p = proc_spawn(args, false);
    if (!p) rt_log("update: cannot start %s: %s", exe, SDL_GetError());
    else SDL_DestroyProcess(p);   // it keeps running: only our handle goes
#else
    (void)exe_dir;
    const char *app = getenv("APPIMAGE");
    if (!app) return;
    char *const args[] = {(char *)app, nullptr};
    execv(app, args);
    rt_log("update: cannot start %s", app);
#endif
}

#ifdef _WIN32
// The files replaced by a version up to 0.1.28, which left each one beside the new as <name>.old: kept in update-previous/
// for Undo, where recomp-update puts them itself. That version may still be closing (Windows refuses to move a running
// exe): each one is tried again for 20 s, on a thread of its own.
static void keep_old_files(const char *exe_dir, const char *version) {
    namespace fs = std::filesystem;
    const fs::path dir = fs::u8path(exe_dir), keep = dir / "update-previous";
    std::vector<fs::path> olds;
    std::error_code ec;
    for (const auto &e : fs::directory_iterator(dir, ec))
        if (e.path().extension() == ".old") olds.push_back(e.path());
    if (olds.empty()) return;
    std::thread([keep, olds, tag = std::string(version)] {
        std::error_code err;
        fs::remove_all(keep, err);   // what Windows still holds of it stays, and the folder with it
        fs::create_directories(keep, err);
        for (const fs::path &p : olds)
            for (int i = 0; i < 20; i++) {
                fs::rename(p, keep / p.stem(), err);
                if (!err) break;
                SDL_Delay(1000);
            }
        write_lines((keep / "version").u8string().c_str(), tag.c_str(), "");
    }).detach();
}
#endif

int update_just_installed(const char *exe_dir, char *tag, unsigned cap) {
    if (updates_managed_externally()) return 0;
    char p[1200];
    snprintf(p, sizeof p, "%s/update-done", exe_dir);
    char before[96];   // the version it replaced
    if (!read_lines(p, tag, cap, before, sizeof before)) return 0;
    SDL_RemovePath(p);
#ifdef _WIN32
    keep_old_files(exe_dir, before);
#endif
    char tool[1200];
    const char *at = replaced(exe_dir);
    if (at && update_tool(exe_dir, tool, sizeof tool)) {   // what the update left: nobody waits for it
        const char *args[] = {tool, "clean", "--at", at, "--name", "mkw-recomp", nullptr};
        SDL_Process *c = proc_spawn(args, false);
        if (c) SDL_DestroyProcess(c);
    }
    rt_log("update: %s installed by the previous run", tag);
    return 1;
}
