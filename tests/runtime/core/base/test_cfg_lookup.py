"""cfg_get, cfg_value and cfg_from_env (runtime/core/base/cfg.c) keep where a name was found, and still answer as a search
of the environment, mkw.ini's keys and the device profile's defaults does each time.
Why: a race looked 3,000 settings up a second, each a search of the whole environment, four for an unset name, and of the
table's 677 rows: 1.1 % of the game's active CPU (21/12/2026). The whole of cfg.c is built with a file in memory; the
answers are compared with the plain search after every change of a random run (the environment, cfg_set, cfg_reset,
another mkw.ini), on a desktop, on a Steam Deck and in Big Picture; a repeated lookup reads the environment no more; and
readers on other threads never see an older value after a newer one while keys are added.
Usage: uv run pytest tests/runtime/core/base/test_cfg_lookup.py
"""

import os
import subprocess

import pytest
import srccut

RT = srccut.ROOT / "runtime"
SOURCE = RT / "core/base/cfg.c"
HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#ifdef _WIN32
#include <windows.h>
#else
#include <pthread.h>
#endif
static int env_reads;
static char *counted_getenv(const char *name) { __atomic_add_fetch(&env_reads, 1, __ATOMIC_RELAXED); return getenv(name); }
#define getenv counted_getenv
#include "cfg.inc"
#undef getenv

static const char *ini;   // the file cfg_load reads
void rt_log(const char *fmt, ...) { (void)fmt; }
void rt_fatal(const char *fmt, ...) { fprintf(stderr, "fatal: %s\n", fmt); exit(2); }
void plat_mutex_lock(PlatMutex *m) { (void)m; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; }
int plat_exe_path(char *out, size_t cap) { return snprintf(out, cap, "/x/mkw") < (int)cap; }
int plat_file_exists(const char *path) { (void)path; return 0; }
uint8_t *plat_file_read(const char *path, uint64_t *size) { (void)path; return ini ? *size = strlen(ini), (uint8_t *)strdup(ini) : NULL; }
int plat_file_write_atomic(const char *path, const void *data, size_t size) { (void)path, (void)data, (void)size; return 1; }

static void put_env(const char *name, const char *value) {   // as plat_setenv
#ifdef _WIN32
    _putenv_s(name, value ? value : "");
#else
    if (value && *value) setenv(name, value, 1); else unsetenv(name);
#endif
    cfg_env_changed();
}

// The search cfg_get made at each call before.
static const char *plain(const char *name) {
    const char *e = getenv(name);
    if (e) return e;
    for (int i = 0; i < n_entries; i++)
        if (!strcasecmp(entries[i].key, name + PREFIX_LEN)) {
            if (entries[i].value) return entries[i].value;
            break;
        }
    if (profile_of()) {
        for (size_t i = 0; i < sizeof DECK / sizeof *DECK; i++)
            if (!strcasecmp(DECK[i].key, name + PREFIX_LEN)) return DECK[i].value;
    } else if (cfg_steam_console() && !strcasecmp(name, "MKW_FULLSCREEN")) return "1";
    return NULL;
}
static int same(const char *a, const char *b) { return a && b ? !strcmp(a, b) : a == b; }

static const char *const NAMES[] = {"MKW_FULLSCREEN", "MKW_fullscreen", "MKW_WINDOW_SIZE", "MKW_VK_PRESENT", "MKW_RESOLUTION",
    "MKW_VOLUME", "MKW_HDR_PEAK", "MKW_VK_SHARED_LIMIT", "MKW_TRACE_WPAGE", "MKW_STICK_DEADZONE", "MKW_NOT_A_ROW", "MKW_LANG"};
#define N_NAMES (int)(sizeof NAMES / sizeof *NAMES)

static int check(int step, int op) {
    for (int i = 0; i < N_NAMES; i++) {
        const char *want = plain(NAMES[i]), *got = cfg_get(NAMES[i]);
        const CfgMeta *m = cfg_meta(NAMES[i]);
        const char *val = m ? cfg_value(NAMES[i]) : NULL, *wval = !m ? NULL : want && *want ? want : m->def;
        if (same(want, got) && same(val, wval) && cfg_from_env(NAMES[i]) == (getenv(NAMES[i]) != NULL)) continue;
        printf("step %d op %d: %s is %s, cfg_get %s, cfg_value %s\n", step, op, NAMES[i], want ? want : "(unset)",
               got ? got : "(unset)", val ? val : "(none)");
        return 1;
    }
    return 0;
}

static int random_run(void) {
    static const char *const INIS[] = {"volume = 30\nfullscreen = 0\n", "not_a_row = 7\nhdr_peak = 900\nlang =\n", "", NULL};
    static const char *const VALUES[] = {"0", "1", "720", "text"};
    unsigned r = 12345;
#define RND(n) ((r = r * 1103515245u + 12345u) >> 16) % (n)
    if (check(-1, -1)) return 1;
    for (int step = 0; step < 4000; step++) {
        int op = RND(16);
        const char *name = NAMES[RND(N_NAMES)], *value = VALUES[RND(4)];
        if (op < 4) put_env(name, value);
        else if (op < 8) put_env(name, NULL);
        else if (op < 12) cfg_set(name, value);
        else if (op < 15) { const char *key = name + PREFIX_LEN; cfg_reset(&key, 1); }
        else ini = INIS[RND(4)], cfg_load("mkw.ini");
        if (check(step, op)) return 1;
    }
    printf("same\n");
    return 0;
}

static int kept(void) {
    cfg_set("MKW_VOLUME", "50");
    put_env("MKW_HDR_PEAK", "700");
    check(0, 0);
    env_reads = 0;
    for (int k = 0; k < 1000; k++)
        for (int i = 0; i < N_NAMES; i++) {
            cfg_get(NAMES[i]), cfg_from_env(NAMES[i]);
            if (cfg_meta(NAMES[i])) cfg_value(NAMES[i]);
        }
    int before = env_reads;
    cfg_set("MKW_VOLUME", "51");   // a new value of a known key: seen at once, with no search either
    int seen = !strcmp(cfg_get("MKW_VOLUME"), "51");
    printf("%d %d %d\n", before, env_reads, seen);
    return 0;
}

static int stop, wrong, reads;
static void reader(void) {
    int last = 0;
    while (!__atomic_load_n(&stop, __ATOMIC_ACQUIRE)) {
        int v = atoi(cfg_value("MKW_VOLUME"));
        if (v < last) __atomic_store_n(&wrong, 1, __ATOMIC_RELAXED);
        last = v;
        cfg_get("MKW_TRACE_WPAGE");
        __atomic_add_fetch(&reads, 1, __ATOMIC_RELAXED);
    }
}
#ifdef _WIN32
static DWORD WINAPI thread(void *a) { (void)a; reader(); return 0; }
#else
static void *thread(void *a) { (void)a; reader(); return NULL; }
#endif
static int threads(void) {
    char name[32], value[16];
    cfg_set("MKW_VOLUME", "1");
#ifdef _WIN32
    HANDLE t[3];
    for (int i = 0; i < 3; i++) t[i] = CreateThread(NULL, 0, thread, NULL, 0, NULL);
#else
    pthread_t t[3];
    for (int i = 0; i < 3; i++) pthread_create(&t[i], NULL, thread, NULL);
#endif
    for (int i = 2; i < 40000 || (__atomic_load_n(&reads, __ATOMIC_RELAXED) < 40000 && i < 4000000); i++) {
        snprintf(value, sizeof value, "%d", i), cfg_set("MKW_VOLUME", value);
        if (i % 100 == 0 && i < 40000) snprintf(name, sizeof name, "MKW_NEW_%d", i), cfg_set(name, "1");   // the list grows
    }
    __atomic_store_n(&stop, 1, __ATOMIC_RELEASE);
#ifdef _WIN32
    for (int i = 0; i < 3; i++) WaitForSingleObject(t[i], INFINITE);
#else
    for (int i = 0; i < 3; i++) pthread_join(t[i], NULL);
#endif
    printf("%s\n", wrong ? "an older value" : reads < 1000 ? "too few reads" : "in order");
    return 0;
}

int main(int argc, char **argv) {
    (void)argc;
    return !strcmp(argv[1], "random") ? random_run() : !strcmp(argv[1], "kept") ? kept() : threads();
}
"""
MACHINES = {"desktop": {}, "deck": {"MKW_DEVICE_PROFILE": "deck"}, "big picture": {"SteamGamepadUI": "1"}}


@pytest.fixture(scope="module")
def probe(tmp_path_factory: pytest.TempPathFactory):
    flags = ("-std=gnu11", "-O1", *(f"-I{RT / d}" for d in ("", "cpu", "core/base", "core/boot")))
    flags += () if os.name == "nt" else ("-pthread",)
    cut = SOURCE.read_text(encoding="utf-8")
    exe = srccut.build(tmp_path_factory.mktemp("cfg_lookup"), HARNESS, {"cfg.inc": cut}, "cfg_lookup", flags)

    def run(what: str, machine: str = "desktop") -> str:
        drop = ("MKW_", "STEAM", "GAMESCOPE")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)} | MACHINES[machine]
        r = subprocess.run([str(exe), what], capture_output=True, text=True, timeout=60, env=env)
        assert r.returncode in (0, 1), r.stderr
        return r.stdout.strip()

    return run


@pytest.mark.parametrize("machine", MACHINES)
def test_every_change_is_seen_as_a_plain_search_sees_it(probe, machine: str) -> None:
    assert probe("random", machine) == "same"


@pytest.mark.parametrize("machine", MACHINES)
def test_a_repeated_lookup_reads_the_environment_no_more(probe, machine: str) -> None:
    assert probe("kept", machine) == "0 0 1"


def test_readers_see_values_in_order_while_keys_are_added(probe) -> None:
    assert probe("threads") == "in order"
