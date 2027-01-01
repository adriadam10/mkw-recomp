// The driver of tools/cpu/fn_diff.py: whole lifted functions against Unicorn, on the same registers and memory.
//
// Unicorn runs a case first. A case that reaches memory outside the arena and the image, writes the image, or does not
// return within MAX_INSNS says nothing about the lifter and is dropped; the rest runs in the lifted C, at the same
// addresses (the arena Unicorn sees is another host buffer mapped at the C's address), and has to leave the same
// X0-X30, SP, V0-V31, arena and stack. NZCV is not compared: the lifter drops the flags at a return on purpose.
#include <setjmp.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <sys/wait.h>
#include <unicorn/unicorn.h>
#include <unistd.h>
#include "cpu.h"
#include "fn_table.h"   // g_fns (every lifted function, by address) and g_images, written by fn_diff.py

enum { ARENA = 0x20000, STACK = 0x10000, SPAN = ARENA + STACK, MAX_INSNS = 20000, TEMPLATES = 8 };
// Below 2^39, as the game's memory: the objects are the build's, and their page marks table (cpu.h RT_MARKS_BASE) ends there
#define ARENA_AT 0x6000000000ull
#define THREAD_AT (ARENA_AT + 0x100)   // the console's thread-local region: [+0x1f8] the thread object, its handle at +0x1b0
#define RETURN_AT 0x6100000000ull   // the return address: Unicorn stops there

volatile int g_fnprof;
static sigjmp_buf g_out;
enum { RAN, FAULTED, CALLED, SPUN };
void fnprof_hit(uint64_t a, uint64_t b, uint64_t d) { (void)a, (void)b, (void)d; }
void rt_dispatch(Cpu *c) {   // an indirect call, or one to another module through its PLT
    int lo = 0, hi = g_fn_count - 1;
    while (lo < hi) {
        int mid = (lo + hi) / 2;
        if (g_fns[mid].address < c->pc) lo = mid + 1;
        else hi = mid;
    }
    if (g_fns[lo].address != c->pc) siglongjmp(g_out, CALLED);
    g_fns[lo].fn(c);
}
void rt_sj_owner(Cpu *c, GuestFn f, uint64_t lo, uint64_t hi) { (void)c, (void)f, (void)lo, (void)hi; siglongjmp(g_out, CALLED); }
void rt_spin_gate(Cpu *c, uint64_t head) { (void)c, (void)head; }
void rt_udf(Cpu *c, uint64_t pc) { (void)c, (void)pc; siglongjmp(g_out, FAULTED); }
void rt_svc(Cpu *c, uint32_t imm, uint64_t pc) { (void)c, (void)imm, (void)pc; siglongjmp(g_out, CALLED); }
uint64_t rt_ticks(void) { siglongjmp(g_out, CALLED); }
void rt_fpcr_directed(const Cpu *c) { (void)c; }
uint8_t rt_patch_on[4096];   // all 0: the game's own code, as Unicorn runs it
static void on_signal(int sig) { siglongjmp(g_out, sig == SIGALRM ? SPUN : FAULTED); }

static uint64_t g_seed;
static uint64_t rnd(void) {   // splitmix64
    uint64_t z = (g_seed += 0x9e3779b97f4a7c15ull);
    z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
    z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
    return z ^ (z >> 31);
}
static uint32_t rnd_float(void) {
    static const float some[] = {0.0f, 1.0f, -1.0f, 0.5f, 2.0f, 1e-3f, 100.0f, 3.1415927f};
    float f = rnd() & 1 ? some[rnd() & 7] : (float)((int64_t)(rnd() % 2000001) - 1000000) / 9973.0f;
    uint32_t u;
    memcpy(&u, &f, 4);
    return u;
}
static uint64_t rnd_pointer(void) { return ARENA_AT + 0x4000 + (rnd() % ((ARENA - 0x10000) / 16)) * 16; }
static uint64_t rnd_word(void) {   // what an object of the game holds: pointers, small numbers, floats, flags
    switch (rnd() % 8) {
    case 0: case 1: case 2: return rnd_pointer();
    case 3: return rnd() % 9;
    case 4: return rnd() % 5 | (rnd() % 5) << 32;
    case 5: case 6: return rnd_float() | (uint64_t)rnd_float() << 32;
    default: return rnd() % 4 ? 0 : rnd();
    }
}

static void check(uc_err e, const char *what) {
    if (e == UC_ERR_OK) return;
    fprintf(stderr, "fn_diff: %s: %s\n", what, uc_strerror(e));
    exit(2);
}
static void *map(uint64_t at, size_t size, int prot) {
    int fixed = at ? MAP_FIXED_NOREPLACE : 0;
    void *p = mmap((void *)at, size, prot, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | fixed, -1, 0);
    if (p == MAP_FAILED || (at && p != (void *)at)) { perror("fn_diff: mmap"); exit(2); }
    return p;
}

static int g_ids[31 + 1 + 32 + 2];   // X0-X30, SP, V0-V31, the two thread pointers
static uc_engine *open_unicorn(void *arena) {
    uc_engine *uc;
    check(uc_open(UC_ARCH_ARM64, UC_MODE_ARM, &uc), "open");
    check(uc_ctl_set_cpu_model(uc, UC_CPU_ARM64_MAX), "cpu model");
    for (int i = 0; i < IMAGES; i++) {
        const Image *m = &g_images[i];
        check(uc_mem_map_ptr(uc, m->base, m->size, UC_PROT_READ | UC_PROT_EXEC, (void *)m->base), "map an image");
    }
    check(uc_mem_map_ptr(uc, ARENA_AT, SPAN, UC_PROT_READ | UC_PROT_WRITE, arena), "map the arena");
    check(uc_mem_map(uc, RETURN_AT, 0x1000, UC_PROT_READ | UC_PROT_EXEC), "map the return address");
    uint64_t cpacr = 3u << 20;
    check(uc_reg_write(uc, UC_ARM64_REG_CPACR_EL1, &cpacr), "enable the FP registers");
    for (int i = 0; i < 29; i++) g_ids[i] = UC_ARM64_REG_X0 + i;
    g_ids[29] = UC_ARM64_REG_X29, g_ids[30] = UC_ARM64_REG_X30, g_ids[31] = UC_ARM64_REG_SP;
    for (int i = 0; i < 32; i++) g_ids[32 + i] = UC_ARM64_REG_V0 + i;
    g_ids[64] = UC_ARM64_REG_TPIDR_EL0, g_ids[65] = UC_ARM64_REG_TPIDRRO_EL0;
    return uc;
}
static void pointers(void **at, Cpu *c) {
    for (int i = 0; i < 31; i++) at[i] = &c->x[i];
    at[31] = &c->sp;
    for (int i = 0; i < 32; i++) at[32 + i] = &c->v[i];
    at[64] = &c->tpidr, at[65] = &c->tpidrro;
}
static void fill(Cpu *c) {
    memset(c, 0, sizeof *c);
    int plain = rnd() % 3 == 0;   // one case in three: every argument a pointer
    for (int i = 0; i < 30; i++) c->x[i] = i > 8 ? rnd() : plain || i == 0 || rnd() % 2 ? rnd_pointer() : rnd_word();
    c->x[30] = RETURN_AT;
    c->sp = ARENA_AT + ARENA + STACK / 2;
    c->tpidr = rnd_pointer(), c->tpidrro = THREAD_AT;
    for (int i = 0; i < 32; i++)
        for (int k = 0; k < 4; k++) c->v[i] |= (__uint128_t)rnd_float() << (32 * k);
}
static int run_lifted(GuestFn f, Cpu *c) {
    struct itimerval on = {.it_value = {.tv_sec = 1}}, off = {0};
    int how = sigsetjmp(g_out, 1);
    if (!how) {
        __builtin_ia32_ldmxcsr(0x1f80);   // as FPCR above: the lifted code sets the host's mode
        setitimer(ITIMER_REAL, &on, NULL);
        f(c);
    }
    setitimer(ITIMER_REAL, &off, NULL);
    return how;
}

static int differs(const Cpu *a, const Cpu *u, const uint8_t *am, const uint8_t *um, char *s, size_t n) {
    for (int i = 0; i < 31; i++)
        if (a->x[i] != u->x[i])
            return snprintf(s, n, "x%d %#llx, Unicorn %#llx", i, (unsigned long long)a->x[i], (unsigned long long)u->x[i]);
    if (a->sp != u->sp) return snprintf(s, n, "sp %#llx, Unicorn %#llx", (unsigned long long)a->sp, (unsigned long long)u->sp);
    for (int i = 0; i < 32; i++)
        if (a->v[i] != u->v[i])
            return snprintf(s, n, "v%d %016llx%016llx, Unicorn %016llx%016llx", i, (unsigned long long)(a->v[i] >> 64),
                            (unsigned long long)a->v[i], (unsigned long long)(u->v[i] >> 64), (unsigned long long)u->v[i]);
    if (!memcmp(am, um, SPAN)) return 0;
    int k = 0;
    while (am[k] == um[k]) k++;
    return snprintf(s, n, "%s+%#x %02x, Unicorn %02x", k < ARENA ? "arena" : "stack", k < ARENA ? k : k - ARENA, am[k], um[k]);
}

static void worker(int me, int workers, int cases, uint64_t seed) {
    uint8_t *am = map(ARENA_AT, SPAN, PROT_READ | PROT_WRITE), *um = map(0, SPAN, PROT_READ | PROT_WRITE);
    uint8_t *tmpl = map(0, (size_t)SPAN * TEMPLATES, PROT_READ | PROT_WRITE);
    g_seed = seed;
    for (int t = 0; t < TEMPLATES; t++) {   // from no zeros of its own to mostly zeros: a free mutex, a null pointer
        uint64_t *w = (uint64_t *)(tmpl + (size_t)SPAN * t);
        for (size_t i = 0; i < SPAN / 8; i++) w[i] = (int)(rnd() % 100) < t * 12 ? 0 : rnd_word();
        w[(THREAD_AT + 0x1f8 - ARENA_AT) / 8] = ARENA_AT + 0x1000;
        w[(0x1000 + 0x1b0) / 8] = 0x1234;
    }
    uc_engine *uc = open_unicorn(um);
    static Cpu a, u;
    static void *up[66];
    pointers(up, &u);
    static const int sigs[] = {SIGSEGV, SIGBUS, SIGFPE, SIGILL, SIGTRAP, SIGALRM};
    for (int i = 0; i < 6; i++) signal(sigs[i], on_signal);
    long ran = 0, dropped = 0, indirect = 0;
    int fns = 0, bad = 0;
    for (int f = me; f < g_fn_count; f += workers) {
        if (!g_fns[f].check) continue;
        int ok = 0, wrong = 0;
        for (int k = 0; k < cases && !wrong; k++) {
            g_seed = seed ^ g_fns[f].address * 0x2545f4914f6cdd1dull ^ (uint64_t)k << 56;   // a case is its function and number
            const uint8_t *t = tmpl + (size_t)SPAN * (k % TEMPLATES);
            fill(&a);
            u = a;
            memcpy(um, t, SPAN);
            check(uc_reg_write_batch(uc, g_ids, up, 66), "write the registers");
            uint64_t zero = 0;   // a function of the case before may have written the FP mode (flush to zero)
            check(uc_reg_write(uc, UC_ARM64_REG_NZCV, &zero), "clear the flags");
            check(uc_reg_write(uc, UC_ARM64_REG_FPCR, &zero), "clear the FP mode");
            check(uc_reg_write(uc, UC_ARM64_REG_FPSR, &zero), "clear the FP exceptions");
            uc_err e = uc_emu_start(uc, g_fns[f].address, RETURN_AT, 0, MAX_INSNS);
            uint64_t pc = 0;
            uc_reg_read(uc, UC_ARM64_REG_PC, &pc);
            if (e != UC_ERR_OK || pc != RETURN_AT) { dropped++; continue; }
            check(uc_reg_read_batch(uc, g_ids, up, 66), "read the registers");
            memcpy(am, t, SPAN);
            int how = run_lifted(g_fns[f].fn, &a);
            if (how == CALLED) { indirect++; continue; }
            char s[200] = "";
            if (how) snprintf(s, sizeof s, how == SPUN ? "the C does not return" : "the C faults");
            else if (!differs(&a, &u, am, um, s, sizeof s)) { ok++; continue; }
            printf("BAD %#llx case %d: %s\n", (unsigned long long)g_fns[f].address, k, s);
            wrong = 1;
        }
        ran += ok, fns += ok > 0 || wrong, bad += wrong;
    }
    printf("SUM %d %d %ld %ld %ld\n", fns, bad, ran, dropped, indirect);
    fflush(stdout);
    _exit(0);
}

int main(int argc, char **argv) {
    if (argc != 4) { fprintf(stderr, "usage: fn_diff WORKERS CASES SEED (run by tools/cpu/fn_diff.py)\n"); return 2; }
    int workers = atoi(argv[1]), cases = atoi(argv[2]);
    map(RT_MARKS_BASE, 1ull << 27, PROT_READ | PROT_WRITE);
    g_seed = strtoull(argv[3], NULL, 0);
    for (int i = 0; i < IMAGES; i++) {
        const Image *m = &g_images[i];
        void *at = map(m->base, m->size, PROT_READ | PROT_WRITE);
        FILE *f = fopen(m->file, "rb");
        if (!f || !fread(at, 1, m->size, f)) { fprintf(stderr, "fn_diff: cannot read %s\n", m->file); return 2; }
        fclose(f);
        // The game's variables are zero in the file: objects of the arena instead, half of them odd, which is also a
        // C++ guard of a static already built
        for (uint64_t *w = (uint64_t *)((char *)at + m->size) - m->bss / 8; w < (uint64_t *)((char *)at + m->size); w++)
            if (!*w) *w = rnd_pointer() | (rnd() & 1);
        mprotect(at, m->size, PROT_READ);
    }
    setvbuf(stdout, NULL, _IOLBF, 0);   // whole lines, so the workers' do not mix
    for (int i = 0; i < workers; i++)
        if (!fork()) worker(i, workers, cases, strtoull(argv[3], NULL, 0));
    int failed = 0, st;
    while (wait(&st) > 0) failed |= !WIFEXITED(st) || WEXITSTATUS(st);
    return failed;
}
