// The game clock the shared runtime reads (host.h frame_step_*), for Mario Kart World: counted from presents, and
// for the A/B blocks from the phase MKW_SEQ_UNTIL waits for. totk-pc-recomp's resolution.c and frame_rate.c (patch
// sites and fixed addresses of TotK) have no MKW counterpart.
//
// Frame rate (MKW_FPS, Screen tab): the game picks its present interval each frame in its frame object's per-frame
// virtual (1.0.0: main+0x3a9e28, column main+0x329fc70 slot 28; 1.8.0: main+0x69cbb0, column main+0x367a9e0 slot 28;
// version.c) from the time it measured for the frame, and its game clock (1.0.0: [main+0x33e6ae8]) advances by that
// interval: a frame at interval 1 is 1/60 s of game time. Its wait for the GPU
// counts only through the GPU timestamps (vk_exec_xfer.c MKW_REPORT_GPU_END): with the submit's time instead, a
// machine near 30 fps stayed at interval 1 and the race ran at half speed (Adrià 09/11/2026: "como si estuviera en
// modo 60 yendo a 30"). [obj+0x210] = 1 or 2 is the game's own fixed interval, which skips that choice; any other
// non-zero value skips it too and keeps the interval in [+0x214] as it is (main+0x3aa034), so 20 and 15 fps (3 and 4)
// need no patch: both words are written before each call. MKW_FPS: auto (the game's own choice while it holds 30 fps,
// fps_auto.c's 3 or 4 below that in a race; auto_want), 60, 30, 20, 15, or game (the game's own choice, 1-2: the
// console's, for A/B).
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "vk.h"
#include "vk_antilag.h"
#include "vk_reflex_frame.h"
#include "cfg.h"
#include "hacks.h"
#include "host.h"
#include "version.h"

#define FRAME_FIXED 0x210                         // frame object: fixed interval, 0 = the game picks
#define FRAME_INTERVAL 0x214                      // frame object: the interval of this frame
#define OUT_OF_RACE_MAX 2                         // 30 fps: the slowest interval outside a race
#define FRAME_MEASURED 0x128                      // frame object: the time measured for the last frame (ticks)
#define FRAME_HOST 0xfa0                          // patch page offset of host_frame_update (patches.c)
#define SPEED_WINDOW_NS 5000000000ull

static _Atomic uint64_t ticks;   // game time since the first present, in 60 Hz ticks whatever MKW_LOGIC_HZ is
static uint32_t ticks_acc;       // 60 Hz ticks owed times the step rate, below it (the vsync thread alone writes it)
static int ticks_hz;
// Game steps of 1/MKW_LOGIC_HZ s since the first present: MKW_FPS=auto's game time (auto_interval). In 60 Hz ticks a
// frame at 120 Hz interval 1 advanced 0 or 1 tick by turns, and fps_auto.c, taking 0 for its interval's 8.3 ms, saw
// 25 ms of game time in each 16.7: no loss, so no up from a race at 0.83x on 10 ms frames.
static _Atomic uint64_t steps;

// MKW has no save-load point: the A/B blocks (MKW_AB, perf.c rt_ab) count from the phase MKW_SEQ_UNTIL waits for
// (the race's start in tools/run/race.sh), so both halves measure the same scene.
int64_t frame_step_world_us(void) { return seqwatch_since_us(); }

// The A/B blocks' clock (perf.c rt_ab): frame_step_world_us when MKW_SEQ_UNTIL is set (our scripts), else from the
// first frame of the first race. A player's run of a release has no MKW_SEQ_UNTIL: the world clock never started and
// every frame was A, so MKW_AB=<s> with a switch at "ab" measured nothing (#590).
int64_t frame_ab_clock_us(void) {
    static int seq = -1;
    static _Atomic uint64_t race_t0;
    if (seq < 0) {
        const char *u = cfg_get("MKW_SEQ_UNTIL");
        seq = u && *u;
    }
    if (seq) return seqwatch_since_us();
    uint64_t t0 = atomic_load_explicit(&race_t0, memory_order_acquire);
    if (!t0) {
        if (!race_scene_on()) return -1;
        uint64_t none = 0, now = kern_now_ns();
        atomic_compare_exchange_strong(&race_t0, &none, now);
        t0 = atomic_load_explicit(&race_t0, memory_order_acquire);
    }
    return (int64_t)((kern_now_ns() - t0) / 1000);
}

// Game time in 60 Hz ticks whatever MKW_LOGIC_HZ is: the input script, the movie skip and the codec count in them
// (lhz120, 19/11/2026: the script counted steps of 1/120 s and pressed A at half the game time, skipping the intro).
uint64_t frame_step_ticks(void) { return atomic_load_explicit(&ticks, memory_order_relaxed); }

// MKW_LOGIC_HZ (60 by default): the vsync thread ticks N times a second and each game step is 1/N s
// (patches.c set logichz), so the game logic runs N steps a second instead of 60. 60 when unset or out of 30..480, and
// when the game version has no logichz set (frame_logic_hz_60): ticks at N with steps of 1/60 would run it N/60 fast.
// Also 60 where the game counts its inputs in 1/60 s frames: with MKW_LAN on, the whole run (the LAN game keeps its
// consoles in step frame by frame), and in time trial (race_scene.c: the ghosts keep one input per frame).
// MKW_LOGIC_HZ_TT=1 (a test, not a setting) keeps N in time trial too: its timer is the only one the race shows, so
// it measures whether the race follows game time at N (ghosts saved then would not replay at 60).
// Only from the environment, a test like MKW_LOGIC_HZ_TT, and a value an earlier version's menu wrote to mkw.ini
// (0.1.16-0.1.18) is ignored. What the menu offers is an MKW_FPS over 60: this at 120 with MKW_FREE_FPS below, in 1.9.0
// alone (the other versions' logichz set lacks the sites it needs), read at start, as the set is in the code or not.
static int hz, hz_tt, fps_free, free_on = -1;

// What MKW_FPS asks for beyond the game's own rates: "monitor" (the display's refresh), "unlimited", or a number that is
// none of the console's. 0: one of those (60, 30, 20, 15) or auto, game.
#define FREE_FPS_TOP 480   // the shortest step the game is given is 1/480 s (frame_free_image)
enum { FPS_MONITOR = -1 };
static int fps_free_asked(const char *v) {
    if (!strcmp(v, "monitor")) return FPS_MONITOR;
    if (!strcmp(v, "unlimited")) return FREE_FPS_TOP;
    int n = atoi(v);
    return n <= 30 || n == 60 ? 0 : n < FREE_FPS_TOP ? n : FREE_FPS_TOP;
}

// The start screen asks too, with no game code loaded, and loading it there would keep a new setup from replacing it
int frame_fps_free_here(void) {
    int v = rt_game_version_loaded();
    return v ? v == 190 : -1;
}

void frame_logic_hz_60(void) { hz = 60, fps_free = 0; }
void frame_logic_hz_reread(void) { hz = 0, free_on = -1; }

int frame_logic_hz(void) {
    if (!hz) {
        const char *v = cfg_get("MKW_LOGIC_HZ");
        if (v && !cfg_from_env("MKW_LOGIC_HZ")) {
            if (atoi(v) != 60)
                rt_log("game: logic_hz = %s in mkw.ini ignored: 60 Hz (the other rates are not finished)", v);
            v = NULL;
        }
        fps_free = !v && fps_free_asked(cfg_value("MKW_FPS")) && frame_fps_free_here() > 0;
        if (fps_free && cfg_bool("MKW_LAN")) {
            fps_free = 0;
            rt_log("game: MKW_FPS=%s with MKW_LAN on: no more than 60, as the LAN game counts in 1/60 s frames", cfg_value("MKW_FPS"));
        }
        int n = v ? atoi(v) : fps_free ? 120 : 60;
        hz = n >= 30 && n <= 480 ? n : 60;
        hz_tt = rt_knob("LOGIC_HZ_TT", "0");   // a test switch, not a menu setting: no row in the settings table
        if (hz != 60 && cfg_bool("MKW_LAN")) {
            rt_log("game: MKW_LOGIC_HZ=%d with MKW_LAN on: 60 Hz, as the LAN game counts in 1/60 s frames", hz);
            hz = 60;
        }
    }
    return hz != 60 && !hz_tt && race_scene_time_trial() ? 60 : hz;
}

// The rate MKW_LOGIC_HZ set at start, time trial or not (core/hacks/lock.c reports it: it cannot change live)
int frame_logic_hz_set(void) {
    frame_logic_hz();
    return hz;
}

// This run started with a free frame rate (an MKW_FPS over 60); frames made between the game's have no steady interval
// to divide then
int frame_fps_free(void) {
    frame_logic_hz();
    return fps_free;
}

// The number MKW_FPS holds a free frame rate at, 0 for the monitor's and unlimited: frame generation goes with a number
// alone, as its frames need room left on the display and images at an even distance
int frame_fps_cap(void) {
    int n = frame_fps_free() ? fps_free_asked(cfg_value("MKW_FPS")) : 0;
    return n > 0 && n < FREE_FPS_TOP ? n : 0;
}

int frame_fps_free_chosen(void) { return fps_free_asked(cfg_value("MKW_FPS")) != 0; }

// The menu's note: a free rate was chosen or left since the start. From one free rate to another it is live. Not where it
// can never be in effect: a restart would not bring it
int frame_fps_after_restart(void) {
    return frame_fps_free_here() > 0 && !cfg_bool("MKW_LAN") && frame_fps_free() != frame_fps_free_chosen();
}

// MKW_FPS in effect: "auto" out of the races of a run at a free rate, and where that is not in effect. "auto" too while a plugin
// holds the hacks' lock (core/hacks/lock.c, plugin API 7), whatever mkw.ini,
// the environment or the menu says. A fixed rate the PC does not hold runs the race in slow motion, since each frame
// advances its interval and no more (#442, #446: 60 forced on 20-25 ms frames); in a session the plugin keeps fair
// that player falls behind the others, while auto keeps 1.00x down to 15 fps. Logged when the lock overrides a value.
static const char *fps_setting(void) {
    const char *v = cfg_value("MKW_FPS");
    static int told;
    int over = hacks_locked() && strcmp(v, "auto");
    if (over != told) {
        told = over;
        rt_log("game: frame rate %s (MKW_FPS %s)", over ? "automatic while a plugin holds the hacks' lock" : "as set",
               v);
    }
    return hacks_locked() || frame_fps_free() || (fps_free_asked(v) && frame_logic_hz_set() == 60) ? "auto" : v;
}

// Game speed, for tools/run/summary.py: game seconds per real second over each window, and how often the interval
// changed. Below 1 the game runs in slow motion. With MKW_AB, each line ends with the sums of each side in races since
// the start (real and game seconds, seconds at 30 fps or slower), for tools/run/ab.py: two decimals cannot tell 0.9989x
// from 0.9998x, and the 5 s windows straddle the blocks (fal-219-2, 26/11/2026)
static _Atomic uint64_t free_total_ns;   // MKW_FREE_FPS: the images' game time so far
static struct { uint64_t t0, prev; uint32_t clock0, clock_prev; unsigned frames, changes; int interval; } sp;
static struct { double real, game, slow; } sp_ab[2];

static void speed_note(int interval) {
    static int ab = -1;
    if (ab < 0) {
        const char *e = cfg_get("MKW_AB");
        ab = e && *e && atof(e) > 0;
    }
    uint64_t now = kern_now_ns(), at = rt_main_addr(rt_version()->game_clock);
    if (!at) return;
    uint32_t clock = *(const volatile uint32_t *)(uintptr_t)at;
    int n = frame_logic_hz();
    static int was_free;
    if (was_free != frame_free()) was_free = !was_free, sp.t0 = 0, sp.frames = sp.changes = 0;   // another clock
    if (was_free) clock = (uint32_t)(atomic_load_explicit(&free_total_ns, memory_order_relaxed) / 1000000ull * (uint64_t)n / 1000);
    if (!sp.t0) {
        sp.t0 = sp.prev = now, sp.clock0 = sp.clock_prev = clock, sp.interval = interval;
        return;
    }
    sp.frames++;
    if (interval != sp.interval) sp.changes++, sp.interval = interval;
    if (ab && race_scene_on() && frame_ab_clock_us() >= 0) {
        int b = rt_ab();
        double dt = (double)(now - sp.prev) / 1e9;
        sp_ab[b].real += dt, sp_ab[b].game += (double)(uint32_t)(clock - sp.clock_prev) / n;
        if (interval * 60 >= 2 * n) sp_ab[b].slow += dt;
    }
    sp.prev = now, sp.clock_prev = clock;
    if (now - sp.t0 < SPEED_WINDOW_NS) return;
    double real = (double)(now - sp.t0) / 1e9;
    char sides[256] = "";   // 6 numbers of up to 20 characters past 75 of text
    if (ab && sp_ab[0].real + sp_ab[1].real > 0)
        snprintf(sides, sizeof sides,
                 "; in races A %.3f s game %.3f s at 30 or slower %.3f s, B %.3f s game %.3f s at 30 or slower %.3f s",
                 sp_ab[0].real, sp_ab[0].game, sp_ab[0].slow, sp_ab[1].real, sp_ab[1].game, sp_ab[1].slow);
    rt_log("game: speed %.2fx over %.1f s (%u frames, %u interval changes, MKW_FPS %s)%s",
           (double)(clock - sp.clock0) / n / real, real, sp.frames, sp.changes, fps_setting(), sides);
    sp.t0 = now, sp.clock0 = clock, sp.frames = sp.changes = 0;
}

static _Atomic int last_interval = 1;

// MKW_FREE_FPS=1 (with MKW_LOGIC_HZ over 60; an MKW_FPS over 60 sets both): the frame rate is free and the game's time is the
// clock's. Each image is one step as long as the image before took, instead of a whole number of 1/N s, where an image
// 0.1 ms late lost half the rate (120, 60, 40, 30). Below 50 fps it takes the console's steps, 1/60 s each and as many as
// the clock asks for. patches.c host_logic_copy hands the steps to the game. At most MKW_FPS images a second
// (frame_free_max).
#define FREE_STEP_MAX (1.0 / 50)
static int free_mode(void) {
    if (free_on < 0) {
        free_on = rt_knob("FREE_FPS", frame_fps_free() ? "1" : "0");
        if (free_on) rt_log("game: free frame rate in races, each step as long as its image (MKW_FREE_FPS)");
    }
    return free_on && frame_logic_hz_set() != 60;
}

// The menus and the loads too, but for a movie and a cup's opening, which take the console's interval
// (host_frame_update). MKW_FREE_MENUS=0 (a test, not a setting) keeps it to the races. With it on from the start most
// loads of a course ended in a null read at main+0x678280 (lib1, lib5, car1-car3, lungo1, 24/12/2026): a list there lets
// go of an object once three images saw it, and a load that presents nothing made 400 a second. Its age counts 60 Hz
// frames now (recomp/logic-frames-190.tsv 0x678984) and the vsync thread holds such a load (gfx_present.c
// vsync_thread_tick_ns).
static int menus_free(void) {
    static int on = -1;
    if (on < 0) on = rt_knob("FREE_MENUS", "1");
    return on && !ov_movie_playing() && !skip_opening_playing();
}

int frame_free(void) { return free_mode() && (race_scene_on() || menus_free()) && frame_logic_hz() != 60; }

// The most 1/60 s steps of an image: out of a race the console's 2 (OUT_OF_RACE_MAX), as no menu or load ever saw more
int frame_free_steps_max(void) { return race_scene_on() ? FREE_STEPS_MAX : 2; }

// Read live: from one free rate to another nothing restarts. The console's rate while a plugin holds the hacks' lock, for
// the same race on every PC, and in a run that began at a free rate once a console's one is chosen. A test with
// MKW_LOGIC_HZ has its own rate for it.
double frame_free_max(void) {
    if (race_countdown() || hacks_locked()) return 60;
    const char *v = cfg_value("MKW_FPS");
    int max = fps_free_asked(v);
    if (max == FPS_MONITOR) {
        double refresh = vk_present_refresh_hz();   // 0: unknown yet, or a system that does not tell
        return refresh < 30 ? 60 : refresh < FREE_FPS_TOP ? refresh : FREE_FPS_TOP;   // 59.94, 143.98: not a round one
    }
    if (!max && (max = atoi(v)) <= 0) max = frame_fps_free() ? 60 : frame_logic_hz_set();
    return max < FREE_FPS_TOP ? max : FREE_FPS_TOP;
}

// MKW_FREE_SLOW=K (a test): the free rate's clock runs K times slower, so a GPU that makes 60 images a second gives the
// game the short, uneven steps of one that makes K times as many (#1543: a player at 145 fps, a Radeon 660M at 60)
static int free_slow(void) {
    static int k;
    if (!k) {
        const char *e = cfg_get("MKW_FREE_SLOW");   // not rt_knob: that one only says on or off
        k = e ? atoi(e) : 1;
        if (k < 1) k = 1;
        if (k > 1) rt_log("game: free frame rate on a clock %d times slower (MKW_FREE_SLOW)", k);
    }
    return k;
}

// The images' real lengths jitter by a millisecond or two: smoothed, with what the smoothing owes the clock paid back,
// so the sum stays the clock's. *console: the 1/60 s steps of an image that takes those, 0 for one step of its length.
double frame_free_image(int *console) {
    static uint64_t last;
    static double smooth = 1.0 / 60, owed;
    uint64_t now = kern_now_ns();
    double real = last ? (double)(now - last) / 1e9 * turbo_speed() / free_slow() : 1.0 / 60;
    if (last && now - last > 1000000000ull) real = smooth = 1.0 / 60, owed = 0;   // another race, or a long stop
    last = now;
    const int most = frame_free_steps_max();   // a longer image (a load, a stall) runs in slow motion, as at a fixed rate
    if (real > most / 60.0) real = most / 60.0;
    if (real < 1.0 / FREE_FPS_TOP) real = 1.0 / FREE_FPS_TOP;
    if (real > 2 * smooth || smooth > 2 * real) smooth = real;   // another rate (a scene change): no slow approach
    smooth += (real - smooth) * 0.1;
    double dt;
    *console = 0;
    if (race_countdown() || hacks_locked() || smooth > FREE_STEP_MAX) {
        int k = (int)((real + owed) * 60.0 + 0.5);
        *console = k < 1 ? 1 : k > most ? most : k;
        dt = *console / 60.0;
        owed += real - dt;
        if (owed < -1.0 / 60 || owed > 1.0 / 60) owed = 0;
    } else {
        dt = smooth + owed * 0.05;
        if (dt < 1.0 / FREE_FPS_TOP) dt = 1.0 / FREE_FPS_TOP;
        if (dt > most / 60.0) dt = most / 60.0;
        owed += real - dt;
    }
    atomic_fetch_add_explicit(&free_total_ns, (uint64_t)(dt * 1e9), memory_order_relaxed);
    return dt;
}

int frame_present_interval(void) { return atomic_load_explicit(&last_interval, memory_order_relaxed); }

void frame_step_present(uint64_t display_ns, int interval) {
    (void)display_ns;
    atomic_store_explicit(&last_interval, interval > 0 ? interval : 1, memory_order_relaxed);
    // interval steps of 1/N s in 60 Hz ticks; N changes on entering or leaving time trial, so the remainder restarts
    uint32_t n = (uint32_t)frame_logic_hz();
    if (frame_free()) {   // the ticks are the images' own time
        static uint64_t told;
        uint64_t t = atomic_load_explicit(&free_total_ns, memory_order_relaxed) * 60 / 1000000000ull;
        if (t > told) atomic_fetch_add_explicit(&ticks, t - told, memory_order_relaxed), told = t;
        speed_note(interval);
        return;
    }
    if ((int)n != ticks_hz) ticks_hz = (int)n, ticks_acc = 0;
    ticks_acc += 60u * (interval > 0 ? (uint32_t)interval : 1u);
    atomic_fetch_add_explicit(&steps, interval > 0 ? (uint64_t)interval : 1u, memory_order_relaxed);
    atomic_fetch_add_explicit(&ticks, ticks_acc / n, memory_order_relaxed);
    ticks_acc %= n;
    speed_note(interval);
}

// MKW_FRAME_TRACE=1 (diagnosis, juego/velocidad): one line per frame with what the game's interval choice reads. The
// frame object keeps [+0xf0] the tick its last frame ended, [+0x128] the measured time (the CPU up to after its update,
// raised by main+0x13e174 to the GPU timestamp of the frame's last counter report minus [+0xf0], read with
// nvnDeviceGetTimestampInNanoseconds), [+0xe8] the whole CPU frame, [+0x214] the interval and [+0x218] the accumulated
// lateness. Times in ms.
static void frame_trace(uint64_t obj, uint64_t t0) {
    static int on = -1;
    static uint64_t prev;
    if (on < 0) on = rt_knob("FRAME_TRACE", "0");
    if (!on) return;
    uint64_t now = kern_now_ns(), ts = nvn_timestamp_last;
    const uint8_t *f = (const uint8_t *)(uintptr_t)obj;
    uint64_t end = *(const uint64_t *)(f + 0xf0);
    double tk = RT_TICK_NS / 1e6;
    rt_log("frame: period %.2f call %.2f meas %.2f cpu %.2f ts %.2f iv %u acc %.2f", (now - prev) / 1e6,
           (now - t0) / 1e6, (double)*(const int64_t *)(f + 0x128) * tk, (double)*(const int64_t *)(f + 0xe8) * tk,
           ts ? ((double)ts - (double)end) * tk : 0.0,
           *(const uint32_t *)(f + 0x214), (double)*(const int64_t *)(f + 0x218) * tk);
    prev = now;
}

// The interval counts vsync ticks of MKW_LOGIC_HZ (n): MKW_FPS's rates are n/fps ticks (120 Hz: 30 fps is 4). A rate
// above 60 that divides n too (120 at 120 Hz: 1, a step an image); unknown, it was the game's own choice (lhz120-190e)
static int fixed_interval(const char *fps, int n) {
    static const struct { const char *name; int iv; } t[] = {{"60", 1}, {"30", 2}, {"20", 3}, {"15", 4}};
    for (unsigned i = 0; i < sizeof t / sizeof t[0]; i++)
        if (!strcmp(fps, t[i].name)) return (t[i].iv * n + 30) / 60;
    int rate = atoi(fps);
    return rate > 60 && n % rate == 0 ? n / rate : 0;
}

// MKW_FPS=auto: the frame's interval from the time the game measured for the last one ([+0x128], ticks), logged
// when it changes with the median that moved it.
static int auto_interval(uint64_t obj) {
    static FpsAuto a;
    static int ready;
    static uint64_t last;   // when the last frame began: the real period, which the game's measure can fall short of
    static uint64_t last_steps;   // the game's steps then: the game time the last frame advanced (its present interval)
    int n = frame_logic_hz();   // its ticks: back to 60 in time trial starts it over
    if (!ready || a.hz != n) fps_auto_reset(&a), a.hz = n, ready = 1;
    // MKW_FPS_AUTO_LOSS: 1 (default) an up needs game time lost (fps_auto.c), 0 the median alone as before, ab the
    // median alone in MKW_AB's A blocks, for an A/B inside one run. There each block starts the controller over at
    // interval 1: carried over, an up of A's (held until a 2 s median fits the faster interval with 15 % to spare) would
    // decide B's block too
    static int loss_mode = -1, side = -1;
    if (loss_mode < 0) {
        const char *e = cfg_get("MKW_FPS_AUTO_LOSS");
        loss_mode = rt_knob("FPS_AUTO_LOSS", "1");
        if (e && *e && strcmp(e, "0") && strcmp(e, "1") && strcmp(e, "ab") && loss_mode < 4)
            rt_log("game: MKW_FPS_AUTO_LOSS=%s is not 0, 1, ab, ab2 or ab3: 1", e), loss_mode = 1;
        if (loss_mode != 1)
            rt_log("game: auto moves up on the median alone%s (MKW_FPS_AUTO_LOSS)", loss_mode ? " in the A blocks" : "");
    }
    int ab = loss_mode >= 2, b = RT_KNOB_ON(loss_mode);
    if (ab && b != side) {
        if (side >= 0) {
            if (a.iv != 1)
                rt_log("game: auto interval %d -> 1 (an %s block: the controller starts over)", a.iv, b ? "B" : "A");
            fps_auto_reset(&a), a.hz = n;
        }
        side = b;
    }
    a.median_up = !b;
    fps_auto_cap(&a, race_scene_on() ? 0 : OUT_OF_RACE_MAX * n / 60);   // 20 and 15 only in a race (host_frame_update)
    uint64_t now = kern_now_ns(), t = atomic_load_explicit(&steps, memory_order_relaxed);
    double ms = (double)*(const int64_t *)(uintptr_t)(obj + FRAME_MEASURED) * RT_TICK_NS / 1e6;
    double real = last ? (now - last) / 1e6 / turbo_speed() : 0, game = last ? (t - last_steps) * 1000.0 / n : -1;
    last = now, last_steps = t;
    double lost = a.lost;   // game time lost up to the frame before (fps_auto.c): what an up answers
    int prev = a.iv, iv = fps_auto_step(&a, ms, real, game);
    if (iv != prev)
        rt_log("game: auto interval %d -> %d (frame %.1f ms, real %.1f ms, game time lost %.0f ms%s)", prev, iv, ms,
               real, lost, !ab ? "" : b ? "; B" : "; A");
    return iv;
}

// MKW_FPS=auto's interval to write, 0 for the game's own choice. While the controller fits 30 fps (interval 1 or 2) the
// game picks 1 or 2 each frame from its own lateness, as on the console: a PC at 45-55 fps alternates them at 1.00x
// (v0.1.11, fl124a). A whole interval there held such a PC at 30, since 60 needs a 2 s median under 14.2 ms, and 60
// forced ran it in slow motion (#442, #446: auto at 2 on 20-25 ms frames; v0.1.12). Below 30 the game's choice stops
// at 2 and the race ran at 0.75-0.83x (Radeon 660M, 36 ms frames), so there the controller's 3 or 4 (only in a race).
// Frame generation keeps the controller's whole interval: its factor follows the game's interval (vk_framegen.c fits),
// which would change from one frame to the next. Not where the screen can show no made frame (vk_fg_can_show).
// At MKW_LOGIC_HZ other than 60 the game's own choice is wrong: it compares its frame with 1/60 s, so a 12 ms frame
// got interval 1 at 120 Hz, 1/120 s of game time, and the game ran at half speed; the controller's interval always.
static int auto_want(uint64_t obj) {
    int iv = auto_interval(obj);
    if (vk_fg_can_show() || frame_logic_hz() != 60) return iv;
    return iv > OUT_OF_RACE_MAX && race_scene_on() ? iv : 0;
}

// Out of a race at N Hz: the console's 60 images a second, and its 30 for two seconds once a second of images took
// longer than 22 ms each. The controller (auto_interval) went to 30 on a load and stayed there, as what it measures
// holds the wait for the present: the menus ran at 30-50 fps and a course took 3 s more to load (28/12/2026).
#define MENU_LATE_S .022
static int menu_want(int n) {
    static uint64_t last;
    static double sum;
    static int images, slow;
    uint64_t now = kern_now_ns();
    double real = last ? (double)(now - last) / 1e9 * turbo_speed() : 0;
    last = now;
    if (real > .25) sum = 0, images = 0;   // a stall, or a race in between
    else sum += real, images++;
    if (slow ? sum >= 2 : sum >= 1) slow = !slow && sum > images * MENU_LATE_S, sum = 0, images = 0;
    return (slow ? OUT_OF_RACE_MAX : 1) * n / 60;
}

// The game thread, once per frame: MKW_FPS into the fixed interval, then the game's own function. saved: the game's
// value before the first forced frame, put back with MKW_FPS=game.
static void host_frame_update(Cpu *c) {
    static int saved = -1;
    uint32_t *fixed = (uint32_t *)(uintptr_t)(c->x[0] + FRAME_FIXED);
    const char *fps = fps_setting();   // auto while a plugin holds the hacks' lock
    // A full-screen movie (a cup opening) goes at the game's own choice, 60 or 30 as on the console, whatever MKW_FPS
    // says: at 15 it played at 15 and its skip (core/hacks/skip.c, presses counted in 60 Hz ticks) never landed
    // (gp15a, vis2: "no end of the movie after 600 ticks"; Adrià 15/11/2026: "el vídeo no se salta y se ve laggeado")
    // A cup opening goes at 1 from its file's open until its decoder closes (core/hacks/skip.c): opened at 2 or 4 it
    // was not skipped in 7 of 9 runs, at 1 in none of 13 (dn2), and the movie itself shows its pictures at their rate
    int movie = ov_movie_playing(), opening = skip_opening_playing();
    static int was_movie, was_opening;
    if (movie != was_movie) rt_log("game: %s", movie ? "a movie plays: the game picks the interval" : "movie over");
    if (opening != was_opening) rt_log("game: %s", opening ? "a cup opening: interval 1" : "cup opening over");
    was_movie = movie, was_opening = opening;
    // At n Hz a cup opening goes at n / 60 (the console's 1), and a movie or MKW_FPS=game at auto's (auto_want), which
    // out of a race is menu_want's
    int n = frame_logic_hz(), menu = n != 60 && free_mode() && !race_scene_on() && (movie || !strcmp(fps, "game") || !strcmp(fps, "auto"));
    int want = opening                       ? (n + 59) / 60
             : menu                          ? menu_want(n)
             : movie || !strcmp(fps, "game") ? (n != 60 ? auto_want(c->x[0]) : 0)
             : !strcmp(fps, "auto")          ? auto_want(c->x[0])
                                             : fixed_interval(fps, n);
    // 20 and 15 only in a race (race_scene.c): menus and loads go at 30 at most, as on the console (Adrià 15/11/2026);
    // a menu counting in 1/60 s steps risks at 3 or 4 what the cup opening showed
    static int was_capped;
    int cap = OUT_OF_RACE_MAX * n / 60, capped = want > cap && !race_scene_on();
    if (capped != was_capped)
        rt_log("game: interval %d %s %d (out of a race)", want, capped ? "capped at" : "no longer capped at", cap);
    was_capped = capped;
    if (capped) want = cap;
    // With the free frame rate the menus stay at the console's 60 images a second
    if (want > 0 && want < n / 60 && free_mode() && !race_scene_on()) want = n / 60;
    if (frame_free()) want = frame_free_begin();
    if (want) {
        if (saved < 0) {
            saved = (int)*fixed;
            rt_log("game: present interval fixed at %d (MKW_FPS %s; the game's value was %d)", want, fps, saved);
        }
        *fixed = (uint32_t)want;
        *(uint32_t *)(uintptr_t)(c->x[0] + FRAME_INTERVAL) = (uint32_t)want;   // 3 and 4: the game leaves it
    } else if (saved >= 0) {
        *fixed = (uint32_t)saved;
        saved = -1;
        rt_log("game: present interval chosen by the game again (MKW_FPS %s)", fps);
    }
    uint64_t obj = c->x[0];
    vk_rfx_frame_start(vk_be_next_frame_id());   // NVIDIA Reflex: its sleep, then the simulation starts (vk_reflex_frame.c)
    vk_al_frame_start(vk_be_next_frame_id());    // AMD Anti-Lag 2: the input stage, where the driver waits (vk_antilag.c)
    uint64_t t0 = kern_now_ns();
    lat_mark("frame update start");
    rt_call(c, rt_main_addr(rt_version()->frame_update), 1, obj);
    lat_mark("frame update end");
    vk_rfx_frame_end();
    frame_trace(obj, t0);
}

void frame_rate_host(uint64_t patch_page) { rt_register_host(patch_page + FRAME_HOST, host_frame_update); }

// After the loader relocated main: the vtable slot calls host_frame_update instead.
void frame_rate_init(uint64_t patch_page) {
    const RtVersion *v = rt_version();
    uint64_t at = rt_main_addr(v->frame_slot), fn = rt_main_addr(v->frame_update);
    if (!at || !fn) {
        rt_log("game: no frame update address for game version %s: MKW_FPS has no effect", v->display);
        return;
    }
    uint64_t *slot = (uint64_t *)(uintptr_t)at;
    if (*slot != fn) {
        rt_log("game: vtable slot %#llx holds %#llx, not the frame update: MKW_FPS has no effect",
               (unsigned long long)at, (unsigned long long)*slot);
        return;
    }
    *slot = patch_page + FRAME_HOST;
}
