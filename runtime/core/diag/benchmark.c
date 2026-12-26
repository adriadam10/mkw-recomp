// MKW_BENCHMARK=1 (--benchmark, or Tools > Benchmark on the start screen): a Grand Prix that starts and drives by itself
// (MKW_QUICK_RACE=gp, the game's own Smart Steering and Auto-Accelerate) on one course with one seed, and the time of
// each of FRAMES frames of it. Every frame is one step of 1/60 s of the game (MKW_FPS=60) and nothing waits for the
// clock (the turbo), so each PC draws the same frames, as many a second as it can. The player's graphics settings stay
// as they are: they are what is measured, and the text lists them. The save is read and never written (fs_host.c), the
// player's buttons do nothing (input.c), and at the end the start screen comes back with the result.
#include "benchmark.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#include "bench_stats.h"
#include "cfg.h"
#include "gfx.h"
#include "host.h"
#include "platform/platform.h"
#include "sysinfo.h"
#include "version.h"

extern const char rt_port_version[];
void gfx_window_request_close(void);
void gfx_window_request_to_start(void);

#define VERSION 1        // of what is measured: results of two versions do not compare
#define SETTLE 120       // frames after the end of the course's flyover (tools/runner/launch.py's start), not measured
#define FRAMES 3600      // a minute of the race
#define ARRIVE_S 600     // no race by then: given up
#define COURSE "Race_Cinema_A_00"

static const char *const env[][2] = {
    {"MKW_QUICK_RACE", "gp"}, {"MKW_GP_COURSE", COURSE}, {"MKW_SEED", "1"},
    {"MKW_SEQ_UNTIL", "-WaitIntroMovie,IsSequenceFlag"},
    {"MKW_FPS", "60"}, {"MKW_LOGIC_HZ", "60"}, {"MKW_TURBO", "on"}, {"MKW_TURBO_SPEED", "8"},
    {"MKW_SKIP_MOVIES", "1"}, {"MKW_CLASSIC_GP", "0"}, {"MKW_FRAMEGEN", "off"}, {"MKW_VK_PRESENT", "immediate"},
    {"MKW_LAN", "0"}, {"MKW_VR", "off"},
};

int bench_on(void) {
    static int on = -1;
    if (on < 0) on = cfg_get("MKW_BENCHMARK") && !strcmp(cfg_get("MKW_BENCHMARK"), "1");
    return on;
}

void bench_ask(int yes) { plat_setenv("MKW_BENCHMARK", yes ? "1" : ""); }

void bench_env(void) {
    const char *e = getenv("MKW_BENCHMARK");
    if (!e || strcmp(e, "1")) return;
    for (size_t i = 0; i < sizeof env / sizeof *env; i++) plat_setenv(env[i][0], env[i][1]);
}

void bench_env_clear(void) {
    if (!bench_on()) return;
    plat_setenv("MKW_BENCHMARK", "");
    for (size_t i = 0; i < sizeof env / sizeof *env; i++) plat_setenv(env[i][0], "");
}

static int result_path(char *out, size_t n) {
    return snprintf(out, n, "%s/benchmark.txt", cfg_game_dir()) < (int)n;
}

static void put_result(const BenchStats *s, uint32_t frames) {
    static char text[20000], info[16384];
    char when[32] = "", path[PLAT_PATH_MAX + 32];
    const time_t now = time(NULL);
    const struct tm *tm = localtime(&now);
    if (tm) strftime(when, sizeof when, "%Y-%m-%d %H:%M", tm);
    sysinfo_text(info, sizeof info);
    const int n = snprintf(text, sizeof text,
                           "%.1f fps, 1 %% low %.1f, 0.1 %% low %.1f\n"
                           "MKW Recomp benchmark %d, %s, port %s, game %s\n"
                           "99 %% of frames under %.1f ms, the slowest %.1f ms, %u hitches (%u frames in %.1f s)\n%s",
                           s->fps, s->low1, s->low01, VERSION, when, rt_port_version, rt_version()->display, s->p99_ms,
                           s->worst_ms, s->hitches, frames, s->seconds, info);
    if (n < 0) return;
    const size_t len = (size_t)n < sizeof text ? (size_t)n : sizeof text - 1;
    if (!result_path(path, sizeof path) || !plat_file_write_atomic(path, text, len))
        rt_log("benchmark: cannot write %s", path);
    rt_log("benchmark: %.*s", (int)strcspn(text, "\n"), text);
    fwrite(text, 1, len, stdout);
}

static void leave(void) {
    if (rt_from_start_screen()) gfx_window_request_to_start();
    else gfx_window_request_close();
}

void bench_frame(uint64_t interval_ns) {
    static uint32_t us[FRAMES], seen, over;
    static uint64_t t0;
    if (!bench_on() || over) return;
    if (!t0) t0 = kern_now_ns();
    if (seqwatch_since_us() < 0) {   // not on the start line yet
        if (kern_now_ns() - t0 > ARRIVE_S * 1000000000ull) {
            rt_log("benchmark: no race after %d s: given up", ARRIVE_S);
            over = 1;
            leave();
        }
        return;
    }
    if (++seen <= SETTLE) return;
    us[seen - SETTLE - 1] = (uint32_t)(interval_ns / 1000);
    if (seen < SETTLE + FRAMES) return;
    over = 1;
    BenchStats s;
    if (bench_stats(us, FRAMES, &s)) put_result(&s, FRAMES);
    leave();
}

int bench_last(char *text, size_t n, char *line, size_t line_n) {
    char path[PLAT_PATH_MAX + 32];
    uint64_t got = 0;
    char *t = result_path(path, sizeof path) ? (char *)plat_file_read(path, &got) : NULL;
    if (!t) return 0;
    snprintf(text, n, "%.*s", (int)got, t);
    snprintf(line, line_n, "%.*s", (int)strcspn(text, "\n"), text);
    free(t);
    return text[0] != 0;
}
