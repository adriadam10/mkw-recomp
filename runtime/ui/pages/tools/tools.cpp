// pages::tools: the start screen's Tools page (ui/launcher/launcher.cpp page_tools) and the last run's notice, with
// the same calls: tool_start (saves.py in a child process), save_import_pick / save_import_poll (saves.py import),
// plat_open_folder, shortcut_desktop and steam_add (launcher_shortcuts.h), sysinfo_text and plat_clipboard_set for a
// bug report, lastrun_state / lastrun_dismiss. This file gathers the snapshot tools_view.cpp draws and carries out what
// it answers with.
#include <stdio.h>
#include <string.h>

#include <string>

#include "pages_env.h"
#include "shell.h"
#include "tools_view.h"
#include "ui/launcher/launcher_players.h"
#include "ui/launcher/launcher_setup.h"
#include "ui/launcher/launcher_shortcuts.h"

extern "C" {
#include "benchmark.h"
#include "cfg.h"
#include "platform/platform.h"
#include "sysinfo.h"
#include "ui_text.h"
extern const char rt_port_version[];
}

namespace pages {

namespace {

ToolsView g_view;
bool g_tools;

}  // namespace

void tools(kit::Ui &ui, const ShellCtx &ctx, PageRect r) {
    (void)ui;
    ToolsView &v = g_view;
    const std::string &exe = env::exe_dir();
    static char bench_text[20000];   // the newest result, read as the page opens
    if (ctx.entered) {
        g_tools = setup_available(exe.c_str()) != 0;
        char line[128] = "";
        bench_last(bench_text, sizeof bench_text, line, sizeof line);
        v.bench_last = line;
        v.bench_copied = false;
    }
    char player[PLAT_PATH_MAX * 2];
    launcher_player_dir(player, sizeof player);
    v.job = tool_state();
    v.player_name = launcher_player_name();
    v.player_dir = player[0] != 0;
    v.version = rt_port_version;
    v.last = lastrun_state();
    v.setup_tools = g_tools;
    char note[1400];
    save_import_note(v.job, v.player_name.c_str(), note, sizeof note, &v.import_bad);
    v.import_note = note;
    steam_add_note(v.job, note, sizeof note, &v.steam_bad);
    v.steam_note = note;

    const ToolsOut out = tools_view(ui, v, r);

    char backups[PLAT_PATH_MAX + 16];
    snprintf(backups, sizeof backups, "%s/backups", cfg_game_dir());
    if (out.backup && v.player_dir) {
        const std::string name = launcher_player_name();
        const char *args[] = {"backup", "--profile", player, "--dest", backups, "--name", name.c_str(), nullptr};
        tool_start(exe.c_str(), TOOL_JOB_BACKUP, "prepare/saves.py", args);
    }
    if (out.import_save && v.player_dir) save_import_pick(shell_window(), menu_text(UI_TOOLS_IMPORT));
    save_import_poll(exe.c_str(), player, backups, v.player_name.c_str());
    if (out.open_saves && v.player_dir) plat_open_folder(player);
    if (out.open_backups) {
        plat_file_mkdir_p(backups);
        plat_open_folder(backups);
    }
    if (out.shortcut) {
        note[0] = 0;
        shortcut_desktop(exe.c_str(), note, sizeof note);
        v.shortcut_note = note;
    }
    if (out.steam) steam_add();
    if (out.bench) bench_ask(1), ctx.play(ctx.self);
    if (out.bench_copy) v.bench_copied = plat_clipboard_set(bench_text);
    if (out.updates) ctx.open(ctx.self, "update");
    if (out.report) {
        // what a bug report needs, on the clipboard to paste into the form the button opens
        static char info[16384];
        const bool copied = sysinfo_text(info, sizeof info) > 0 && plat_clipboard_set(info);
        v.report_note = menu_text(copied ? UI_TOOLS_REPORT_COPIED : UI_MENU_ACTION_FAILED);
        env::open_url(std::string("https://github.com/") + env::report_repo() + "/issues/new?template=bug_report.yml");
    }
    if (out.open_log) {
        char dir[PLAT_PATH_MAX];
        if (sysinfo_log_folder(dir, sizeof dir)) plat_open_folder(dir);
    }
    if (out.lastrun_open) {
        char url[300];
        if (v.last.kind == LASTRUN_KNOWN) snprintf(url, sizeof url, "https://github.com/%s/issues/%d", env::known_repo(), v.last.issue);
        else snprintf(url, sizeof url, "https://github.com/%s/issues/new?template=bug_report.yml", env::report_repo());
        env::open_url(url);
    }
    if (out.lastrun_dismiss) lastrun_dismiss();
}

}  // namespace pages
