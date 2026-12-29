// The full-screen movies (the end credits, the intro, the cups' titles) keep real time below 60 fps (1.8.0 and 1.9.0,
// set movierate, recomp/patches-mkw-180.txt and -190.txt; #1178, cause found by wazerxo).
//
// The game asks its movie player for `speed` 1/60 s of pictures each frame. The small movies of a race pass 2 on a frame
// that lasts two ticks, and have room for two pictures a frame; the full-screen ones pass a fixed 1.0 and have room for
// one. So below 60 fps the movie falls behind its music, and the game pauses the music each time it is 20 pictures
// ahead (1.8.0 main+0x77c9f0): half a second of silence every 1.6 s of the credits at 40 fps. Here they get the small
// ones' two: the speed is the frame's ticks (the three `fmov #1.0`) and the player is made with room for two. The player
// keeps what it could not take for the next frames. Two is the most the player can take: its making cuts a larger number
// to 2 (1.9.0 main+0x835c58) and it has two places for their buffers (+0x170, +0x178), another object after them. So
// below 30 fps the movie still falls behind.
//
// Room for two is four decoded pictures instead of two, 11 MB more at 2560x1440 (the cups' movies), and the player's
// 179 MiB, all the game has for it, are shared out to the byte: a texture was not made and the game read address 0x100
// (cred1, 28/12/2026). 140 of them are the decoder's work memory, which the console's hardware fills and ours does not
// ask for (ov_codec.c ov_vp9_work): MOVIE_MORE of those go to the pictures.
//
// The credits' names (1.8.0 main+0x24e9a10) move one step per call and start at the 941st, whatever the frame lasts:
// they take the frame's ticks too, or the last ones would be cut when the movie ends. At 60 fps every value is the
// console's.
#include <string.h>

#include "hacks.h"
#include "host.h"
#include "movie_rate.h"

#define MOVIE_SPEED_S0_HOST 0xc30   // patch page offsets (set movierate): fmov s0, #1.0
#define MOVIE_SPEED_S1_HOST 0xc20   // fmov s1, #1.0
#define CREDITS_COUNT_HOST 0xc10    // ldr w8, [x19, #0x444] of the names' step
#define MOVIE_ROOM_HOST 0xc00       // mov w0, #0x1a0 of the player's making (1.8.0 main+0x806880)

enum {
    PICTURES_MAX = 2,           // a frame's pictures, as the small movies' players take
    MOVIE_MORE = 0x1000000,     // bytes: two more pictures of 2560x1440 NV12 are 0xa8c000
    MOVIE_WORK = 0x10,          // in the making's stack frame: the size of the decoder's work memory (8 bytes)
    MOVIE_ROOM = 0x38,          // and its pictures a frame (int)
    CREDITS_CALLS = 0x444,      // the page's calls since its state began
    CREDITS_FIRST = 0x3ad,      // the count the names start at
    CREDITS_Y = 0x4c79c,        // how far the names have gone, a float
    CREDITS_SPEED = 0x4c7a8,    // and their step of 1/60 s
};

static int movie_ticks(int interval) { return interval < 1 ? 1 : interval > PICTURES_MAX ? PICTURES_MAX : interval; }

// A slow PC also loses game time: a frame of two ticks that took 2.2 (speed 0.9x). The music goes on in real time, so the
// movie and the names take one tick more a frame while they are LATE_START behind, until less than one. A frame the game
// asks twice for gets the same answer; after a pause or a load they do not catch up.
#define LATE_START 3.0
typedef struct { uint64_t ticks, ns; double real, late; int paying, out; } MovieClock;

static int movie_due(MovieClock *m, uint64_t ticks, double real, int interval) {
    if (m->out && ticks == m->ticks) return m->out;
    double passed = real - m->real, late = m->late + passed - (double)(ticks - m->ticks);
    if (!m->out || passed > 60 || passed < 0) late = 0, m->paying = 0;
    if (late < -1) late = -1;
    m->paying = late >= (m->paying ? 1 : LATE_START);
    m->ticks = ticks, m->real = real, m->late = late - m->paying;
    return m->out = movie_ticks(interval) + m->paying;
}

// Real time in 1/60 s, as fast as the turbo makes the game's
static int due_now(MovieClock *m) {
    uint64_t now = kern_now_ns();
    double real = m->real + (m->ns ? (double)(now - m->ns) * 60e-9 * turbo_speed() : 0);
    uint64_t ticks = frame_step_ticks();
    if (m->out && ticks == m->ticks) return m->out;
    m->ns = now;
    // Steps of 1/120 s (MKW_FPS=120): the interval counts those, so the frame's 1/60 s come from the game's clock
    int interval = frame_logic_hz() == 60 ? frame_present_interval() : (int)(ticks - m->ticks);
    return movie_due(m, ticks, real, interval);
}

// The count of 1/60 s for the game's count of calls. `y` moves the ticks past the first; the game's code adds that one.
static int credits_step(int calls, int ticks, float speed, float *y) {
    static int last, extra;   // one page at a time, on the thread that steps it
    if (calls < last) extra = 0;
    last = calls;
    extra += ticks - 1;
    int count = calls + extra;
    if (count >= CREDITS_FIRST && ticks > 1) *y += speed * (float)(ticks - 1);
    return count;
}

// A full-screen player (one picture a frame) about to be made: room for two, with memory of the decoder's. 1 if so.
static int movie_room(uint8_t *frame) {
    int32_t room;
    uint64_t work;
    memcpy(&room, frame + MOVIE_ROOM, sizeof room);
    memcpy(&work, frame + MOVIE_WORK, sizeof work);
    if (room != 1 || work < 2 * MOVIE_MORE) return 0;
    work -= MOVIE_MORE, room = PICTURES_MAX;
    memcpy(frame + MOVIE_WORK, &work, sizeof work);
    memcpy(frame + MOVIE_ROOM, &room, sizeof room);
    return 1;
}

static void host_movie_room(Cpu *c) {
    if (movie_room((uint8_t *)(uintptr_t)c->sp)) mem_mark(c->sp + MOVIE_WORK, MOVIE_ROOM + 4 - MOVIE_WORK);
    c->x[0] = 0x1a0;
}

static void set_speed(Cpu *c, int reg) {
    static MovieClock clock;
    float speed = (float)due_now(&clock);
    c->v[reg] = 0;
    memcpy(&c->v[reg], &speed, sizeof speed);
}

static void host_movie_speed_s0(Cpu *c) { set_speed(c, 0); }
static void host_movie_speed_s1(Cpu *c) { set_speed(c, 1); }

static void host_credits_count(Cpu *c) {
    uint8_t *page = (uint8_t *)(uintptr_t)c->x[19];
    float y, speed;
    memcpy(&y, page + CREDITS_Y, sizeof y);
    memcpy(&speed, page + CREDITS_SPEED, sizeof speed);
    static MovieClock clock;
    int ticks = due_now(&clock);
    c->x[8] = (uint32_t)credits_step(*(const int32_t *)(page + CREDITS_CALLS), ticks, speed, &y);
    if (ticks == 1) return;
    memcpy(page + CREDITS_Y, &y, sizeof y);
    mem_mark(c->x[19] + CREDITS_Y, sizeof y);
}

void movie_rate_host(uint64_t patch_page) {
    rt_register_host(patch_page + MOVIE_SPEED_S0_HOST, host_movie_speed_s0);
    rt_register_host(patch_page + MOVIE_SPEED_S1_HOST, host_movie_speed_s1);
    rt_register_host(patch_page + CREDITS_COUNT_HOST, host_credits_count);
    rt_register_host(patch_page + MOVIE_ROOM_HOST, host_movie_room);
}
