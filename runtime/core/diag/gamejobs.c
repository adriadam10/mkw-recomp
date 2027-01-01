// MKW_GAME_JOBS=<list> (measurement, off by default): when each job of the game's engine ran, on which thread, for how
// long and with how much processor time, to <list>.out for tools/run/gamejobs.py.
//
// Why: a frame of the game is a graph of jobs (its 40 modules, the actors, physics, the draw lists) that its threads take
// from shared queues. A sampling profile says which functions are hot, and by function the work is flat (the first one
// 4.8 %, 28/12/2026); it does not say which jobs the frame waited for, which ran beside others for free, or when a thread
// had nothing to do.
//
// How, with the game code as it is: the engine's job loop calls an object of its owner's before and after every job
// (state + 0xe0: an emptied profiler hook of the game's, or none). The function a job worker runs when it wakes is only
// called through a pointer, so it can be replaced (rt_dispatch_override): there every state of the graph the worker is
// about to work on, the one of the thread that started it too, gets an object of ours. The rest of the frame is followed
// the same way, at functions that are only called through a pointer.
//
// The list says where these are in one version of the game, a line each (# starts a comment), with a name:
//   version 190              the game it is for: with another one, or without this line, nothing is followed
//   jobs main+0xOFF NAME     what a job worker runs when it wakes: x0 is its thread, whose jobs are followed
//   thread main+0xOFF NAME   what another engine thread runs when it wakes: x0 is that thread
//   span main+0xOFF NAME     any other function that is only called through a pointer
//   apart main+0xOFF 0x10    the owners of this class (by its virtual table) are used again for other work, the object
//                            at owner + 0x10: a job is told by the class of that object, whichever owner it has
//   apart main+0xOFF 0x10 number   or the 32-bit number there: a job is told by the owner and that number
//   name main+0xOFF NAME     what the reader calls the jobs that run this function. What the name shows of a job's owner
//                            tells it from another at the same address too: {3} its fourth word, {4"} the name that the
//                            object at the fifth holds (an actor gone, another in its place)
// A line may end in "by x1" or "by x0+0x10": the calls told apart by the register, or by the 64 bits at that address.
// Lines "waits ..." are the reader's.
//
// The file, tab-separated; a kind and a thread have their line before the first record that names them:
//   K <kind> span main+0xOFF NAME <the value of "by">
//   K <kind> job <its colour> <its owner> <the function it runs> <the first words of its owner>...
//     a word: "a string", main+0xOFF, a number; of an object of the game's, >its first word and ="the name it holds"
//   T <thread> <host thread id> <the engine's name for it, or ->
//   R <thread> <host ms, plat_now_ns's clock> <kind,start,wall,cpu>...   in 100 ns, start from the line's ms; a thread's
//     records in the order they ended, so what ran inside another comes before it
//   D <thread> <records lost so far, the ring being full>
// Each thread writes to a ring of its own and one of the lowest priority empties them; it holds no lock while it writes,
// and a new kind is described before the lock is taken: a worker of the game used to stand still for up to 5.5 ms behind
// the two (4 processors, 30/12/2026). MKW_JOB_TIMES=ab records in the B blocks of MKW_AB only: what the recording costs.
#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cfg.h"
#include "cpu.h"
#include "dispatch.h"
#include "gamelib.h"
#include "host.h"
#include "platform/platform.h"

enum {
    RING = 8192,     // records of a thread waiting to be written: a race's busiest makes some thousands a second
    DEPTH = 24,      // jobs inside jobs
    KINDS = 65536,   // filled to three quarters: some 15 new ones a second in a race, actors that come and go
    SPANS = 128,
    APART = 16,
    NAMES = 256,     // of functions, that show something of the owner
    WORDS = 8,       // of an owner, described
    KEYED = 5,       // of them, those that tell it from another at the same address
    EVERY_MS = 100,
};

// The engine's (1.8.0, 1.9.0): a thread, a job worker, a graph and the state of who works on it
enum { THREAD_NAME = 0x20, WORKER_STATE = 0xd8, WORKER_GRAPH = 0x218, GRAPH_STATES = 0x30, GRAPH_STATE = 0x38 };
enum { STATE_HOOK = 0xe0, JOB_OWNER = 0, JOB_COLOUR = 8, JOB_BEGINS = 0xc };   // JOB_*: of the hook's second argument

typedef struct { uint64_t start, end; uint32_t cpu, kind; } Record;

typedef struct Lane {   // a thread
    struct Lane *next;
    uint32_t id, tid, depth, lost, told;
    int named;
    struct { uint64_t key, start, cpu; uint32_t kind; } open[DEPTH];
    uint64_t head, tail, seen;   // written by the thread; by the writer, seen up to where this pass goes
    Record ring[RING];
} Lane;

typedef struct { uint64_t addr, off; GuestFn fn; uint32_t kind; int by, deref; char what, name[63]; } Span;

static int mode;
static RtLoaded game;                 // main
static uint64_t hook[2], hook_vt[4];  // the object the job loop calls: its vtable, whose first slot is on_job
static Span span[SPANS];
static int nspans;
static struct { uint64_t class, off; int number; } apart[APART];
static int naparts;
static struct { uint64_t fn; uint8_t word, held; } shown[NAMES];   // a bit for each {N} and {N"} of its name
static int nshown;
static uint64_t kinds[KINDS];         // the key of kind i + 1; 0 free
static int nkinds;
static FILE *out;
static PlatMutex lock = PLAT_MUTEX_INIT;   // new kinds and lanes, and the lines that say what they are
static struct { char *s; size_t n, cap; } said;   // those lines, until the writer takes them
static Lane *lanes;
static _Thread_local Lane *mine;

// ---- kinds: what a record is of

static int in_main(uint64_t a) { return a - game.base < game.size; }

static uint64_t mixed(uint64_t h, uint64_t v) {
    h = (h ^ v) * 0x9e3779b97f4a7c15ull;
    return h ^ h >> 32;
}

static uint32_t kind_at(uint64_t key, int add) {   // 0: not there, or no room for it
    uint32_t i = (uint32_t)(key >> 40) % KINDS;
    for (int n = 0; n < KINDS; n++, i = (i + 1) % KINDS) {
        uint64_t k = __atomic_load_n(&kinds[i], __ATOMIC_ACQUIRE);
        if (k == key) return i + 1;
        if (k) continue;
        if (!add || nkinds >= KINDS / 4 * 3) return 0;
        if (++nkinds == KINDS / 4 * 3) rt_log("game jobs: %d kinds of work, no room for more (MKW_GAME_JOBS)", nkinds);
        __atomic_store_n(&kinds[i], key, __ATOMIC_RELEASE);
        return i + 1;
    }
    return 0;
}

// What starts with an address of main is a table or an object, whose bytes may look like a text; 0: something else
static uint64_t first_of(uint64_t a) {
    uint64_t v;
    return plat_mem_read(a, &v, 8) && in_main(v) ? v : 0;
}

static int text_at(uint64_t a, size_t least, char *s, size_t cap) {   // a C string there, printable
    size_t n = 0;
    for (size_t got = 0, more; n == got && n + 1 < cap; got += more) {   // to a page's end at a time: the next may be missing
        more = 4096 - (a + n) % 4096;
        if (more > cap - 1 - n) more = cap - 1 - n;
        if (!plat_mem_read(a + n, s + n, more)) break;
        while (n < got + more && s[n] >= ' ' && s[n] < 0x7f) n++;
        if (n < got + more && !s[n]) return n >= least && !first_of(a);
    }
    return 0;
}

// Which of an object's first words points to a string, 0 for none: the engine's modules, actors and threads hold their
// name there
static int name_in(uint64_t object, char *s, size_t cap) {
    uint64_t p;
    for (int i = 1; i < WORDS; i++)
        if (plat_mem_read(object + 8 * (uint64_t)i, &p, 8) && p >= 0x10000 && text_at(p, 3, s, cap)) return i;
    return 0;
}

typedef struct { char s[1600]; size_t n; } Line;   // a kind's: its words are 100 characters at most, a name 62

__attribute__((format(printf, 2, 3))) static void put(Line *l, const char *f, ...) {
    va_list ap;
    va_start(ap, f);
    int n = vsnprintf(l->s + l->n, sizeof l->s - l->n, f, ap);
    va_end(ap);
    l->n += n > 0 && (size_t)n < sizeof l->s - l->n ? (size_t)n : 0;
}

static void word_put(Line *l, uint64_t v) {
    char s[64];
    int data = in_main(v) && v - game.base >= game.text_end, far = !in_main(v) && v >= 0x10000;
    if ((data || far) && text_at(v, data ? 1 : 3, s, sizeof s)) {
        put(l, "\t\"%s\"", s);
        return;
    }
    uint64_t first = data || far ? first_of(v) : 0;
    if (in_main(v)) put(l, "\tmain+%#" PRIx64, v - game.base);
    else put(l, "\t%" PRIx64, v);
    if (first) put(l, ">main+%#" PRIx64, first - game.base);
    if (first && name_in(v, s, sizeof s)) put(l, "=\"%s\"", s);
}

static void say(const char *s, size_t n) {   // with the lock
    if (said.cap - said.n < n) {
        size_t cap = 2 * said.cap + n + 65536;
        char *p = realloc(said.s, cap);
        if (!p) return;
        said.s = p, said.cap = cap;
    }
    memcpy(said.s + said.n, s, n);
    said.n += n;
}

// A kind and its line after its number; the thread that reads the kind in the table waits for no line, the writer does
static uint32_t kind_new(uint64_t key, const Line *l) {
    char number[32];
    plat_mutex_lock(&lock);
    int before = nkinds;
    uint32_t k = kind_at(key, 1);
    if (nkinds > before) say(number, (size_t)snprintf(number, sizeof number, "K\t%u\t", k)), say(l->s, l->n), say("\n", 1);
    plat_mutex_unlock(&lock);
    return k;
}

// The name the object holds, as a number: the word that points to it is looked for once a class, whose objects have it
// at the same place, and then read as the game does
static uint64_t name_key(uint64_t object) {
    static uint64_t known[256];   // by class: its address, and the word in the low bits
    char s[64];
    uint64_t class = LD64(object), key = 0, *at = &known[class / 8 % 256], k = __atomic_load_n(at, __ATOMIC_RELAXED);
    if (k - class >= WORDS) __atomic_store_n(at, k = class + (uint64_t)name_in(object, s, sizeof s), __ATOMIC_RELAXED);
    uint64_t text = k > class ? LD64(object + 8 * (k - class)) : 0;
    for (uint64_t i = 0; text >= 0x10000 && i < sizeof s && LD8(text + i); i++) key = mixed(key, LD8(text + i));
    return key;
}

static uint32_t kind_of_job(uint64_t owner, uint32_t colour) {
    uint64_t at = owner & ~1ull, whose = owner, work = 0;
    int number = -1;   // the owner's word that holds one, of 32 bits: what is beside it is nobody's
    for (int i = 0; i < naparts; i++) {
        if (LD64(at) != apart[i].class) continue;
        if (apart[i].number) number = (int)(apart[i].off / 8), work = LD32(at + apart[i].off);
        else if ((work = LD64(at + apart[i].off))) work = LD64(work), whose = 0;
    }
    uint64_t key = mixed(mixed(colour, whose), work), class = LD64(at), run = in_main(class) ? LD64(class + 0x10) : 0;
    unsigned word = (1u << KEYED) - 1, held = 0;
    for (int i = 0; i < nshown; i++)
        if (shown[i].fn == run) word |= shown[i].word, held |= shown[i].held;
    for (int i = 0; i < WORDS; i++) {
        if (!((word | held) >> i & 1) || i == number) continue;
        uint64_t w = LD64(at + 8 * (uint64_t)i);
        if (in_main(w)) key = mixed(key, w + (uint64_t)i);   // the rest may change between two frames
        else if (held >> i & 1 && w >= 0x10000) key = mixed(key, name_key(w));
    }
    key += !key;
    uint32_t k = kind_at(key, 0);
    if (k || nkinds >= KINDS / 4 * 3) return k;
    Line l = {.n = 0};
    put(&l, "job\t%08x\t%" PRIx64, colour, owner);
    word_put(&l, run);
    for (int i = 0; i < WORDS; i++) {
        uint64_t w;
        word_put(&l, i == number ? work : plat_mem_read(at + 8 * (uint64_t)i, &w, 8) ? w : 0);
    }
    return kind_new(key, &l);
}

static uint32_t kind_of_span(const Span *s, const Cpu *c) {
    if (s->by < 0) return s->kind;
    uint64_t v = c->x[s->by];
    if (s->deref) v = v ? LD64(v + s->off) : 0;
    uint64_t key = mixed(s->addr, v);
    uint32_t k = kind_at(key + !key, 0);
    if (k || nkinds >= KINDS / 4 * 3) return k ? k : s->kind;
    Line l = {.n = 0};
    put(&l, "span\tmain+%#" PRIx64 "\t%s", s->addr - game.base, s->name);
    word_put(&l, v);
    return kind_new(key + !key, &l);
}

// ---- records, on the game's threads

static void lane_say(const Lane *l, const char *name) {   // with the lock
    char s[128];
    say(s, (size_t)snprintf(s, sizeof s, "T\t%u\t%u\t%s\n", l->id, l->tid, name));
}

static Lane *lane(void) {
    static uint32_t n;
    if (mine) return mine;
    Lane *l = calloc(1, sizeof *l);
    if (!l) return NULL;
    plat_mutex_lock(&lock);
    l->id = ++n, l->tid = plat_thread_id();
    lane_say(l, "-");
    l->next = lanes;
    __atomic_store_n(&lanes, l, __ATOMIC_RELEASE);
    plat_mutex_unlock(&lock);
    return mine = l;
}

static void lane_name(uint64_t thread) {   // the engine's name of the thread object
    Lane *l = lane();
    uint64_t at = 0;
    char s[64];
    if (!l || l->named) return;
    l->named = 1;
    if (!plat_mem_read(thread + THREAD_NAME, &at, 8) || !at || !text_at(at, 1, s, sizeof s)) return;
    plat_mutex_lock(&lock);
    lane_say(l, s);
    plat_mutex_unlock(&lock);
}

static int begins(uint64_t key, uint32_t kind) {
    Lane *l = lane();
    if (!l || l->depth == DEPTH) return 0;
    l->open[l->depth].key = key, l->open[l->depth].kind = kind;
    l->open[l->depth].cpu = plat_self_cpu_ns();
    l->open[l->depth++].start = plat_now_ns();   // last: what it took to get here is not the job's
    return 1;
}

static uint32_t ns_32(uint64_t ns) { return ns > UINT32_MAX ? UINT32_MAX : (uint32_t)ns; }

static void ends(uint64_t key) {
    Lane *l = mine;
    if (!l || !l->depth) return;
    uint64_t end = plat_now_ns(), cpu = plat_self_cpu_ns();
    uint32_t d = l->depth;
    while (d && l->open[d - 1].key != key) d--;
    if (!d) return;     // its begin came before the hook, or in a block without recording
    l->depth = --d;     // with what was open inside it: its end never came
    if (l->head - __atomic_load_n(&l->tail, __ATOMIC_ACQUIRE) == RING) {
        __atomic_fetch_add(&l->lost, 1, __ATOMIC_RELAXED);
        return;
    }
    l->ring[l->head % RING] = (Record){l->open[d].start, end, ns_32(cpu - l->open[d].cpu), l->open[d].kind};
    __atomic_store_n(&l->head, l->head + 1, __ATOMIC_RELEASE);
}

static void on_job(Cpu *c) {   // x0 the hook, x1 what its state says of the job
    uint64_t job = c->x[1];
    if (!LD8(job + JOB_BEGINS)) ends(job);
    else if (RT_KNOB_ON(mode)) begins(job, kind_of_job(LD64(job + JOB_OWNER), LD32(job + JOB_COLOUR)));
}

// Once per wake: the states of a graph are made with the game's hook, or none, and keep what they were given
static void follow_jobs(uint64_t worker) {
    uint64_t graph = LD64(worker + WORKER_GRAPH), ours = (uint64_t)(uintptr_t)hook;
    if (!graph) return;
    uint64_t list = LD64(graph + GRAPH_STATE), class = LD64(worker + WORKER_STATE);
    int n = (int)LD32(graph + GRAPH_STATES);
    for (int i = 0; list && i < n && i < 64; i++) {
        uint64_t s = LD64(list + 8 * (uint64_t)i);
        if (s && LD64(s) == class && LD64(s + STATE_HOOK) != ours) ST64(s + STATE_HOOK, ours);
    }
}

static void on_span(Cpu *c) {   // called at the address of the game's function, with its arguments
    uint64_t at = c->pc;
    Span *s = span;
    while (s->addr != at) s++;
    if (!s->fn) s->fn = rt_dispatch_original(at);
    if (s->what != 's') lane_name(c->x[0]);
    if (s->what == 'j') follow_jobs(c->x[0]);
    int open = RT_KNOB_ON(mode) && begins(at, kind_of_span(s, c));
    s->fn(c);
    if (open) ends(at);
}

// For the profiler, which has stopped the thread: the kind of what it is in, 0 for nothing followed
uint32_t gamejobs_running(uint32_t tid) {
    for (const Lane *l = __atomic_load_n(&lanes, __ATOMIC_ACQUIRE); l; l = l->next)
        if (l->tid == tid) return l->depth ? l->open[l->depth - 1].kind : 0;
    return 0;
}

// ---- the writer

static void lane_write(Lane *l) {
    uint64_t at = l->tail;
    while (at < l->seen) {
        uint64_t from = l->ring[at % RING].start / 100;
        fprintf(out, "R\t%u\t%" PRIu64 ".%04" PRIu64, l->id, from / 10000, from % 10000);
        for (int n = 0; at < l->seen && n < 256; n++, at++) {
            const Record *r = &l->ring[at % RING];
            fprintf(out, "\t%u,%" PRId64 ",%" PRIu64 ",%u", r->kind, (int64_t)(r->start / 100 - from),
                    (r->end - r->start) / 100, r->cpu / 100);
        }
        fputc('\n', out);
    }
    __atomic_store_n(&l->tail, at, __ATOMIC_RELEASE);
    uint32_t lost = __atomic_load_n(&l->lost, __ATOMIC_RELAXED);
    if (lost != l->told) fprintf(out, "D\t%u\t%u\n", l->id, l->told = lost);
}

static void write_all(void) {
    Lane *all = __atomic_load_n(&lanes, __ATOMIC_ACQUIRE);
    for (Lane *l = all; l; l = l->next) l->seen = __atomic_load_n(&l->head, __ATOMIC_ACQUIRE);
    plat_mutex_lock(&lock);   // after the records were counted: whoever made one had said what its kind is
    char *s = said.s;
    size_t n = said.n;
    said.s = NULL, said.n = said.cap = 0;
    plat_mutex_unlock(&lock);
    fwrite(s, 1, n, out);
    free(s);
    for (Lane *l = all; l; l = l->next) lane_write(l);
    fflush(out);   // a killed run loses what came after the last one
}

static void writer(void *arg) {
    (void)arg;
    plat_thread_set_priority_tid(plat_thread_id(), -2);
    for (;;) {
        plat_sleep_ms(EVERY_MS);
        write_all();
    }
}

// ---- the list

static int is_function(uint64_t a) {
    const RtGameModule *m = rt_game()->modules;
    uint64_t lo = 0, hi = *m->count;
    while (lo < hi) {
        uint64_t mid = lo + (hi - lo) / 2;
        if (m->addrs[mid] < a) lo = mid + 1;
        else hi = mid;
    }
    return lo < *m->count && m->addrs[lo] == a;
}

static int name_add(uint64_t fn, const char *name) {   // what it shows of the owner
    unsigned word = 0, held = 0;
    for (const char *s = name; (s = strchr(s, '{')); s++) {
        unsigned i = (unsigned)(s[1] - '0');
        if (i < WORDS && s[2] == '}') word |= 1u << i;
        else if (i < WORDS && s[2] == '"' && s[3] == '}') held |= 1u << i;
    }
    if (word | held) {
        if (nshown == NAMES) return -1;
        shown[nshown].fn = fn, shown[nshown].word = (uint8_t)word, shown[nshown++].held = (uint8_t)held;
    }
    return 0;
}

static int line_add(const char *line) {   // 1: followed; 0: not a line for here; -1: refused
    char what[8] = "", name[128] = "";
    unsigned long long off;
    int at = 0;
    if (*line == '#' || sscanf(line, "%7s main+%llx %n", what, &off, &at) < 2 || !strcmp(what, "waits")) return 0;
    if (!strcmp(what, "name")) return name_add(game.base + off, line + at);
    if (!strcmp(what, "apart")) {
        char kind[8] = "";
        unsigned long long field;
        if (!at || sscanf(line + at, "%llx %7s", &field, kind) < 1 || (*kind && strcmp(kind, "number")) ||
            naparts == APART || off >= game.size || field % 8)
            return -1;
        apart[naparts].class = game.base + off, apart[naparts].number = *kind != 0, apart[naparts++].off = field;
        return 1;
    }
    Span s = {.addr = game.base + off, .by = -1, .what = what[0]};
    snprintf(name, sizeof name, "%s", at ? line + at : "");
    name[strcspn(name, "\t\r\n")] = 0;
    char *by = strstr(name, " by x");
    int reg = -1, end = 0;
    unsigned long long field = 0;
    if (by && sscanf(by, " by x%d%n+%llx%n", &reg, &end, &field, &end) >= 1 && !by[end] && reg >= 0 && reg < 29) {
        s.by = reg, s.off = field, s.deref = strchr(by, '+') != NULL;
        *by = 0;
    }
    snprintf(s.name, sizeof s.name, "%.62s", name);
    if ((strcmp(what, "jobs") && strcmp(what, "thread") && strcmp(what, "span")) || nspans == SPANS || !is_function(s.addr) ||
        !rt_dispatch_override(s.addr, on_span))
        return -1;
    Line l = {.n = 0};
    put(&l, "span\tmain+%#llx\t%s\t-", off, s.name);
    s.kind = kind_new(mixed(s.addr, ~0ull), &l);
    span[nspans++] = s;
    return 1;
}

// The offsets above are the same in these versions only, and the list's are one version's: with another's, some of its
// addresses start functions too, which would run what this file does with a worker on whatever they are given
static int list_fits(FILE *f, const char *path) {
    char line[256];
    int wants = 0, has = rt_game()->version;
    while (!wants && fgets(line, sizeof line, f)) sscanf(line, "version %d", &wants);
    rewind(f);
    int known = has == 180 || has == 190;
    if (!known) rt_log("game jobs: off: the engine of the game's version %d is not known here, 180's and 190's are", has);
    else if (wants != has) rt_log("game jobs: off: no line \"version %d\", the game's, in %s (MKW_GAME_JOBS)", has, path);
    return known && wants == has;
}

// With main relocated, before the dispatch table is built (hostfn_seal)
void gamejobs_init(void) {
    const char *path = cfg_get("MKW_GAME_JOBS");
    if (!path || !*path) return;
    char name[1100], line[256];
    snprintf(name, sizeof name, "%s.out", path);
    FILE *f = fopen(path, "r");
    int fits = f && list_fits(f, path);
    if (!f || (fits && !(out = fopen(name, "w"))))
        rt_log("game jobs: cannot %s %s: off (MKW_GAME_JOBS)", f ? "write" : "read", f ? name : path);
    if (!out) {
        if (f) fclose(f);
        return;
    }
    setvbuf(out, NULL, _IOFBF, 1 << 20);
    game = *ldr_module(0);
    hook[0] = (uint64_t)(uintptr_t)hook_vt;
    hook_vt[0] = hostfn_register("<game job begins or ends>", on_job);
    mode = rt_knob("JOB_TIMES", "1");
    plat_self_cpu_ns();   // it takes its measure of the clock now, and not in a frame
    while (fgets(line, sizeof line, f))
        if (line_add(line) < 0)
            rt_log("game jobs: left out, no such function here or a bad line: %.*s", (int)strcspn(line, "\r\n"), line);
    fclose(f);
    if (!nspans || !plat_thread_spawn(writer, NULL, "game jobs", 0)) rt_log("game jobs: nothing to follow in %s", path);
    else rt_log("game jobs: %d functions of %s and the jobs they run, to %s (MKW_GAME_JOBS)", nspans, path, name);
}
