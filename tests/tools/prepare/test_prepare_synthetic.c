// The runtime's side of the synthetic game (test_prepare_synthetic.py): loads the library prepare.py built, maps the
// program's image where the generator placed it, relocates it and calls one function.
// Usage: host LIBRARY IMAGE FUNCTION_OFFSET N
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

#include "gamelib.h"

static const RtGame *game;

static void map(uint64_t at, size_t size) {
    void *p = mmap((void *)at, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
    if (p != (void *)at) {
        perror("mmap");
        exit(2);
    }
}

void rt_dispatch(Cpu *c) {
    for (int m = 0; m < game->nmodules; m++) {
        const RtGameModule *g = &game->modules[m];
        for (uint64_t i = 0; i < *g->count; i++)
            if (g->addrs[i] == c->pc) {
                g->fns[i](c);
                return;
            }
    }
    fprintf(stderr, "no function at %#llx\n", (unsigned long long)c->pc);
    exit(3);
}

void rt_svc(Cpu *c, uint32_t imm, uint64_t pc) {
    (void)pc;
    if (imm != 0x55) exit(4);
    c->x[0] = c->x[0] * 3 + 1;
}

void rt_udf(Cpu *c, uint64_t pc) {
    (void)c;
    fprintf(stderr, "an instruction the lifter does not know at %#llx\n", (unsigned long long)pc);
    exit(5);
}

void rt_sj_owner(Cpu *c, GuestFn body, uint64_t lo, uint64_t hi) { (void)lo, (void)hi, body(c); }
void rt_spin_gate(Cpu *c, uint64_t head) { (void)c, (void)head; }
uint64_t rt_ticks(void) { return 0; }
void rt_fpcr_directed(const Cpu *c) { (void)c; }
void fnprof_hit(uint64_t addr, uint64_t lr, uint64_t x0) { (void)addr, (void)lr, (void)x0; }

int main(int argc, char **argv) {
    if (argc != 5) return 1;
    void *lib = dlopen(argv[1], RTLD_LAZY);
    const RtGame *(*tables)(void) = lib ? (const RtGame *(*)(void))dlsym(lib, RT_GAME_ENTRY) : NULL;
    if (!tables) {
        fprintf(stderr, "%s\n", dlerror());
        return 1;
    }
    game = tables();
    if (game->abi != RT_GAME_ABI || game->nmodules != 1) return 1;
    uint64_t base = game->modules[0].base, stack = 0x6000000000ull;
    map(RT_MARKS_BASE, 1u << 27);
    map(stack, 1u << 20);
    map(base, game->modules[0].size);
    FILE *f = fopen(argv[2], "rb");
    if (!f || !fread((void *)base, 1, game->modules[0].size, f)) return 1;
    fclose(f);
    static Cpu c;
    c.sp = stack + (1u << 20) - 4096;
    c.pc = base + strtoull(argv[3], NULL, 0);
    c.x[0] = strtoull(argv[4], NULL, 0);
    rt_dispatch(&c);
    printf("%llu\n", (unsigned long long)c.x[0]);
    return 0;
}
