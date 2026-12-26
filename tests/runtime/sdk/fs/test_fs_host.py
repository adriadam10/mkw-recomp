"""The host save storage of runtime/sdk/fs/fs_host.c, cut from the real source and run over a file system kept in
memory (files, directories, hard links, links to files and to directories, and paths another process holds):

- RecompLauncher's old profile (0.1.18 and older, #1096): copied into the new game folder when that one has no
  account yet, account.uid last; temp, cache and save-tx stay behind, an entry already there (a restored save) is
  kept, and the old profile is never touched.
- removing a tree: a link goes as a link (unlink for one to a file, rmdir for one to a directory), the first path
  that cannot go is kept with its OS error, and the removal is retried every 50 ms for 2 s while something holds it.
- the backups of replaced saves: named by UTC time and always sorted after the newest (a suffix in the same
  millisecond), only the newest three kept; a clock gmtime cannot convert names it 1900-00-00, not stack garbage.
- a commit: the changed files copied and the unchanged ones hard-linked to the committed save, the replaced save to a
  backup; a commit that changes nothing makes no backup; one whose swap is refused (a file held in the committed
  save) waits as ready-<n> and the next start finishes it.
- the last run's working copy (#1317): deleted at start with the older leftovers that can go; one that cannot go does
  not close the game, which works in a new folder.
- a save folder that is a link to another drive (#1154, save/<uid> or save itself): accepted, the commit lands in the
  link's target with its staging beside it, the link stays, and the replaced save is copied to save-backup.

Usage: uv run pytest tests/runtime/sdk/fs/test_fs_host.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[4]
SOURCE = ROOT / "runtime/sdk/fs/fs_host.c"

HARNESS = r"""
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define FS_R_INVALID_ARGUMENT 0x2ee202u
enum { PLAT_FS_OK, PLAT_FS_NOT_FOUND, PLAT_FS_EXISTS, PLAT_FS_NOT_EMPTY, PLAT_FS_BUSY, PLAT_FS_ERROR };
enum { PLAT_FS_MISSING = -1, PLAT_FS_FILE, PLAT_FS_DIR, PLAT_FS_LINK };
typedef struct { void *p; } PlatMutex;
typedef struct { void *p; } PlatCond;
#define PLAT_MUTEX_INIT {0}
#define PLAT_COND_INIT {0}
typedef struct { uint64_t volume, file_id, size, write_time, create_time; } PlatFileId;

// the logs a test reads: recovery results and refusals; the rest carries timings
static void rt_log(const char *f, ...) {
    if (strncmp(f, "host save recovery", 18) && strncmp(f, "fs: save commit:", 16) && strncmp(f, "fs: cannot", 10) &&
        strncmp(f, "fs: the save folder", 19))
        return;
    va_list ap;
    va_start(ap, f);
    printf("log: ");
    vprintf(f, ap);
    printf("\n");
    va_end(ap);
}
static void rt_fatal(const char *f, ...) { printf("fatal: %s\n", f); exit(3); }

// threads and atomics: one thread
static int32_t plat_xchg32(volatile int32_t *p, int32_t v) { int32_t o = *p; *p = v; return o; }
static int64_t plat_xchg64(volatile int64_t *p, int64_t v) { int64_t o = *p; *p = v; return o; }
static int32_t plat_cas32(volatile int32_t *p, int32_t e, int32_t v) { int32_t o = *p; if (o == e) *p = v; return o; }
static int64_t plat_cas64(volatile int64_t *p, int64_t e, int64_t v) { int64_t o = *p; if (o == e) *p = v; return o; }
static int32_t plat_inc32(volatile int32_t *p) { return ++*p; }
static int32_t plat_dec32(volatile int32_t *p) { return --*p; }
static uint64_t plat_now_ns(void) { return 0; }
static void plat_mutex_lock(PlatMutex *m) { (void)m; }
static void plat_mutex_unlock(PlatMutex *m) { (void)m; }
static void plat_cond_wait(PlatCond *c, PlatMutex *m) { (void)c, (void)m; }
static void plat_cond_broadcast(PlatCond *c) { (void)c; }
static int plat_thread_spawn(void (*fn)(void *), void *arg, const char *n, size_t s) { (void)n, (void)s; fn(arg); return 1; }
static int sleeps;
static void plat_sleep_ms(uint32_t ms) { (void)ms; sleeps++; }

// the clock: 2026-12-07 12:00:00.500 UTC unless gmtime_fails
static int gmtime_fails;
static uint64_t plat_unix_time_ns(void) { return 1796644800500000000ull; }
static int plat_gmtime(int64_t s, struct tm *t) {
    (void)s;
    if (gmtime_fails) return 0;
    memset(t, 0, sizeof *t);
    t->tm_year = 126, t->tm_mon = 11, t->tm_mday = 7, t->tm_hour = 12;
    return 1;
}

// the file system: nodes by path; files share a content (hard links); busy > 0 refuses that many changes, < 0 all
typedef struct { char data[64]; int len, refs; } Content;
typedef struct { char path[200], target[200]; int kind, content, busy, to_dir, used; } Node;
static Node nodes[256];
static Content contents[256];
static int ncontents;
static int find(const char *p) {
    for (int i = 0; i < 256; i++)
        if (nodes[i].used && !strcmp(nodes[i].path, p)) return i;
    return -1;
}
static int parent_ok(const char *p) {
    char q[200];
    snprintf(q, sizeof q, "%s", p);
    char *s = strrchr(q, '/');
    if (!s || s == q) return 1;
    *s = 0;
    int i = find(q);
    return i >= 0 && nodes[i].kind == PLAT_FS_DIR;
}
static int add(const char *p, int kind) {
    for (int i = 0; i < 256; i++)
        if (!nodes[i].used) {
            memset(&nodes[i], 0, sizeof nodes[i]);
            snprintf(nodes[i].path, sizeof nodes[i].path, "%s", p);
            nodes[i].kind = kind, nodes[i].used = 1, nodes[i].content = -1;
            return i;
        }
    exit(4);
}
static int refused(Node *n) {
    if (!n->busy) return 0;
    if (n->busy > 0) n->busy--;
    return 1;
}
static int under(const char *p, const char *dir) {
    size_t k = strlen(dir);
    return !strncmp(p, dir, k) && (p[k] == '/' || !p[k]);
}
static int plat_fs_kind(const char *p) { int i = find(p); return i < 0 ? PLAT_FS_MISSING : nodes[i].kind; }
// links with a target are followed wherever they are on the path; a link without one leads nowhere
static int plat_fs_real_path(const char *p, char *out, size_t cap) {
    char cur[200];
    snprintf(cur, sizeof cur, "%s", p);
    for (int hops = 0, again = 1; again && hops < 8; hops++) {
        again = 0;
        for (int i = 0; i < 256; i++)
            if (nodes[i].used && nodes[i].kind == PLAT_FS_LINK && under(cur, nodes[i].path)) {
                if (!nodes[i].target[0]) return 0;
                char rest[200];
                snprintf(rest, sizeof rest, "%s", cur + strlen(nodes[i].path));
                snprintf(cur, sizeof cur, "%s%s", nodes[i].target, rest);
                again = 1;
                break;
            }
    }
    if (find(cur) < 0) return 0;
    return snprintf(out, cap, "%s", cur) < (int)cap;
}
// the first path component is the drive: a rename never crosses one
static int same_drive(const char *a, const char *b) {
    size_t n = strcspn(a + 1, "/");
    return n == strcspn(b + 1, "/") && !strncmp(a, b, n + 1);
}
static int plat_file_exists(const char *p) { return plat_fs_kind(p) == PLAT_FS_FILE; }
static int plat_fs_os_error(void) { return 5; }
static int plat_fs_mkdir(const char *p) {
    if (find(p) >= 0) return PLAT_FS_EXISTS;
    if (!parent_ok(p)) return PLAT_FS_NOT_FOUND;
    add(p, PLAT_FS_DIR);
    return 0;
}
static void drop(int i) {
    if (nodes[i].content >= 0) contents[nodes[i].content].refs--;
    nodes[i].used = 0;
}
static int plat_fs_unlink(const char *p) {
    int i = find(p);
    if (i < 0) return PLAT_FS_NOT_FOUND;
    if (nodes[i].kind == PLAT_FS_DIR || (nodes[i].kind == PLAT_FS_LINK && nodes[i].to_dir)) return PLAT_FS_ERROR;
    if (refused(&nodes[i])) return PLAT_FS_BUSY;
    drop(i);
    return 0;
}
static int plat_fs_rmdir(const char *p) {
    int i = find(p);
    if (i < 0) return PLAT_FS_NOT_FOUND;
    if (nodes[i].kind == PLAT_FS_FILE || (nodes[i].kind == PLAT_FS_LINK && !nodes[i].to_dir)) return PLAT_FS_ERROR;
    for (int k = 0; k < 256; k++)
        if (nodes[k].used && k != i && under(nodes[k].path, p)) return PLAT_FS_NOT_EMPTY;
    if (refused(&nodes[i])) return PLAT_FS_BUSY;
    drop(i);
    return 0;
}
static int plat_fs_rename(const char *from, const char *to, int durable) {
    (void)durable;
    if (find(from) < 0) return PLAT_FS_NOT_FOUND;
    if (find(to) >= 0) return PLAT_FS_EXISTS;
    if (!same_drive(from, to)) return PLAT_FS_ERROR;
    if (!parent_ok(to)) return PLAT_FS_NOT_FOUND;
    for (int k = 0; k < 256; k++)
        if (nodes[k].used && under(nodes[k].path, from) && refused(&nodes[k])) return PLAT_FS_BUSY;
    char f[200];
    snprintf(f, sizeof f, "%s", from);
    for (int k = 0; k < 256; k++)
        if (nodes[k].used && under(nodes[k].path, f)) {
            char rest[200];
            snprintf(rest, sizeof rest, "%s", nodes[k].path + strlen(f));
            snprintf(nodes[k].path, sizeof nodes[k].path, "%s%s", to, rest);
        }
    return 0;
}
static int plat_fs_list(const char *dir, int (*cb)(const char *, int, uint64_t, void *), void *ctx) {
    int i = find(dir);
    if (i < 0 || nodes[i].kind != PLAT_FS_DIR) return PLAT_FS_NOT_FOUND;
    size_t k = strlen(dir);
    for (int j = 0; j < 256; j++)
        if (nodes[j].used && under(nodes[j].path, dir) && nodes[j].path[k] && !strchr(nodes[j].path + k + 1, '/'))
            cb(nodes[j].path + k + 1, nodes[j].kind, nodes[j].content >= 0 ? (uint64_t)contents[nodes[j].content].len : 0, ctx);
    return 0;
}
typedef struct PlatFile { int content; } PlatFile;
static PlatFile *handle(int c) { PlatFile *f = malloc(sizeof *f); f->content = c; return f; }
static PlatFile *plat_fs_open(const char *p, int write, int *err) {
    (void)write, (void)err;
    int i = find(p);
    return i < 0 || nodes[i].kind != PLAT_FS_FILE ? NULL : handle(nodes[i].content);
}
static PlatFile *plat_fs_create(const char *p, int *err) {
    (void)err;
    if (find(p) >= 0 || !parent_ok(p)) return NULL;
    int i = add(p, PLAT_FS_FILE);
    nodes[i].content = ncontents++, contents[nodes[i].content].refs = 1;
    return handle(nodes[i].content);
}
static void plat_file_close(PlatFile *f) { free(f); }
static int64_t plat_file_pread(PlatFile *f, void *buf, uint32_t n, uint64_t off) {
    Content *c = &contents[f->content];
    if (off >= (uint64_t)c->len) return 0;
    int64_t k = c->len - (int64_t)off < (int64_t)n ? c->len - (int64_t)off : (int64_t)n;
    memcpy(buf, c->data + off, (size_t)k);
    return k;
}
static int64_t plat_file_pwrite(PlatFile *f, const void *buf, uint32_t n, uint64_t off) {
    Content *c = &contents[f->content];
    memcpy(c->data + off, buf, n);
    if ((int)(off + n) > c->len) c->len = (int)(off + n);
    return n;
}
static int plat_file_fsync(PlatFile *f) { (void)f; return 1; }
static int plat_file_id(PlatFile *f, PlatFileId *id) {
    memset(id, 0, sizeof *id);
    id->volume = 1, id->file_id = (uint64_t)f->content, id->size = (uint64_t)contents[f->content].len;
    return 1;
}
static int plat_fs_link(const char *existing, const char *p) {
    int i = find(existing);
    if (i < 0 || find(p) >= 0 || !parent_ok(p)) return PLAT_FS_ERROR;
    int k = add(p, PLAT_FS_FILE);
    nodes[k].content = nodes[i].content, contents[nodes[k].content].refs++;
    return 0;
}
static void plat_fs_sync_dir(const char *p) { (void)p; }
static int bench;
static int bench_on(void) { return bench; }   // benchmark.c
static void plat_fs_busy_reason(const char *dir, char *out, size_t cap) { (void)dir; snprintf(out, cap, "held"); }

#include "fs_host.inc"

static void mkfile(const char *p, const char *text) {
    char d[200];
    snprintf(d, sizeof d, "%s", p);
    for (char *s = d + 1; *s; s++)
        if (*s == '/') *s = 0, plat_fs_mkdir(d), *s = '/';
    PlatFile *f = plat_fs_create(p, NULL);
    plat_file_pwrite(f, text, (uint32_t)strlen(text), 0);
    plat_file_close(f);
}
static void mklink(const char *p, int to_dir) { nodes[add(p, PLAT_FS_LINK)].to_dir = to_dir; }
static void mklink_to(const char *p, const char *target) {
    int i = add(p, PLAT_FS_LINK);
    nodes[i].to_dir = 1;
    snprintf(nodes[i].target, sizeof nodes[i].target, "%s", target);
}
static int cmp_nodes(const void *a, const void *b) { return strcmp(((const Node *)a)->path, ((const Node *)b)->path); }
// every path under prefix: a file with its text, and its link count past 1
static void dump(const char *prefix) {
    static Node s[256];
    int n = 0;
    for (int i = 0; i < 256; i++)
        if (nodes[i].used && under(nodes[i].path, prefix)) s[n++] = nodes[i];
    qsort(s, (size_t)n, sizeof *s, cmp_nodes);
    for (int i = 0; i < n; i++) {
        printf("%s", s[i].path);
        if (s[i].kind == PLAT_FS_DIR) printf("/");
        if (s[i].kind == PLAT_FS_LINK) printf(" (link)");
        if (s[i].kind == PLAT_FS_FILE) {
            Content *c = &contents[s[i].content];
            printf(" %.*s", c->len, c->data);
            if (c->refs > 1) printf(" x%d", c->refs);
        }
        printf("\n");
    }
}
// leaves 0x7f on the stack the next call's locals take (an uninitialised struct tm then shows)
static void dirty_stack(void) {
    volatile unsigned char b[8192];
    for (size_t i = 0; i < sizeof b; i++) b[i] = 0x7f;
}
static void roots(void) {
    strcpy(save_root, "/p/save/u"), strcpy(tx_root, "/p/save-tx"), strcpy(work_root, "/p/save-tx/work");
    strcpy(new_root, "/p/save-tx/new"), strcpy(old_root, "/p/save-tx/old"), strcpy(backup_root, "/p/save-backup");
}

int main(int argc, char **argv) {
    bench = argc > 2 && !strcmp(argv[2], "benchmark");
    (void)argc;
    const char *s = argv[1];
    plat_fs_mkdir("/p");
    if (!strcmp(s, "migrate")) {   // argv[2]: fresh, restored, has-account, no-account
        const char *w = argv[2];
        if (strcmp(w, "no-account")) mkfile("/old/account.uid", "u1");
        mkfile("/old/save/0001/slot0", "s1"), mkfile("/old/mkw.ini", "ini"), mkfile("/old/temp/t", "x");
        mkfile("/old/cache/c", "x"), mkfile("/old/save-tx/work/a", "x");
        if (!strcmp(w, "restored")) mkfile("/new/save/0002/slot0", "r");
        if (!strcmp(w, "has-account")) mkfile("/new/account.uid", "u2");
        fs_host_migrate_profile("/old", "/new");
        dump("/new");
        printf("old:\n");
        dump("/old");
    }
    if (!strcmp(s, "remove")) {   // a tree with links to a file and to a directory and argv[2]: a held file
        mkfile("/t/a", "1"), mkfile("/t/d/b", "2");
        mkfile("/target/keep", "3");
        mklink("/t/file-link", 0), mklink("/t/dir-link", 1);
        if (!strcmp(argv[2], "held")) nodes[find("/t/d/b")].busy = -1;
        int r = remove_tree("/t");
        printf("result %d failed %s error %d\n", r, remove_failed, *remove_failed ? remove_error : 0);
        dump("/t");
        dump("/target");
    }
    if (!strcmp(s, "retry")) {   // a file held for argv[2] tries (-1: always)
        mkfile("/t/d/b", "2");
        nodes[find("/t/d/b")].busy = atoi(argv[2]);
        int r = remove_tree_retry("/t");
        printf("result %d sleeps %d failed %s\n", r, sleeps, remove_failed);
    }
    if (!strcmp(s, "backup")) {   // the replaced save to save-backup; argv[2]: none, same-ms, many, no-clock
        roots();
        const char *w = argv[2];
        mkfile("/p/save-tx/old/a", "old");
        plat_fs_mkdir("/p/save-backup");
        if (!strcmp(w, "same-ms") || !strcmp(w, "many")) plat_fs_mkdir("/p/save-backup/20261207-120000-500");
        if (!strcmp(w, "many")) {
            plat_fs_mkdir("/p/save-backup/20261201-090000-000"), plat_fs_mkdir("/p/save-backup/20261205-090000-000");
            plat_fs_mkdir("/p/save-backup/20261207-120000-500-001"), plat_fs_mkdir("/p/save-backup/notes");
        }
        gmtime_fails = !strcmp(w, "no-clock");
        dirty_stack();
        rotate_backup();
        dump("/p/save-backup");
    }
    if (!strcmp(s, "work")) {   // the start after a run that left its working copy; argv[2]: tries it is held for
        roots();
        mkfile("/p/save/u/a", "1"), mkfile("/p/save-tx/work/Play/account.sav", "old");
        mkfile("/p/save-tx/work-2/a", "older"), mkfile("/p/save-tx/work-3/a", "stuck");
        plat_fs_mkdir("/p/save-backup");
        nodes[find("/p/save-tx/work-3/a")].busy = -1;
        nodes[find("/p/save-tx/work/Play/account.sav")].busy = atoi(argv[2]);
        save_recover();
        work_create();
        dump("/p/save-tx");
    }
    if (!strcmp(s, "commit")) {   // a commit of the working copy; argv[2]: changed, unchanged, held, benchmark
        roots();
        const char *w = argv[2];
        mkfile("/p/save/u/a", "1"), mkfile("/p/save/u/b", "2");
        mkfile("/p/save-tx/work/a", "1"), mkfile("/p/save-tx/work/b", strcmp(w, "unchanged") ? "3" : "2");
        plat_fs_mkdir("/p/save-backup");
        save_dirty = 1;
        if (!strcmp(w, "held")) nodes[find("/p/save/u/b")].busy = -1;
        uint32_t r = bench ? save_commit() : save_commit_locked();   // before the printf: MSVC's ABI evaluates its arguments right to left
        printf("result %u newest %s\n", r, newest_save());
        if (!strcmp(w, "held")) {   // the next start, nothing held any more
            nodes[find("/p/save/u/b")].busy = 0;
            save_recover();
        }
        dump("/p");
    }
    if (!strcmp(s, "linked")) {   // a commit with the save on drive /sync; argv[2]: uid (save/u a link), dir (save one)
        roots();
        const char *w = argv[2];
        int dir = !strcmp(w, "dir");
        mkfile(dir ? "/sync/saves/u/a" : "/sync/u/a", "1"), mkfile(dir ? "/sync/saves/u/b" : "/sync/u/b", "2");
        mkfile("/p/save-tx/work/a", "1"), mkfile("/p/save-tx/work/b", "3");
        plat_fs_mkdir("/p/save-backup");
        if (dir) mklink_to("/p/save", "/sync/saves");
        else plat_fs_mkdir("/p/save"), mklink_to("/p/save/u", "/sync/u");
        printf("save dir accepted %d\n", make_dir("/p/save"));
        printf("followed %d\n", save_follow_link("/p/save", "u"));
        make_dirs(tx_root);   // then storage_init's staging names, from the tx_root it chose
        snprintf(new_root, sizeof new_root, "%s/new", tx_root), snprintf(old_root, sizeof old_root, "%s/old", tx_root);
        save_dirty = 1;
        uint32_t r = bench ? save_commit() : save_commit_locked();
        printf("result %u newest %s\n", r, newest_save());
        dump("/p");
        dump("/sync");
    }
    return 0;
}
"""


@pytest.fixture(scope="module")
def exe(tmp_path_factory: pytest.TempPathFactory) -> Path:
    cuts = {
        "fs_host.inc": "#define PATH_CAP 1100\nstatic char save_root[1100], work_root[1100];\n"
        "static void need(int c, const char *m) { if (!c) rt_fatal(m); }\n"
        + srccut.between(SOURCE, "typedef struct { char *name;", "typedef struct { Listed *e; int n, next")
        + srccut.between(SOURCE, "// ---- directory listings", "// ---- storage roots")
    }
    flags = ("-std=gnu11", "-Wall", "-Werror", "-Wno-unused-function", "-Wno-unused-variable")
    return srccut.build(tmp_path_factory.mktemp("fs_host"), HARNESS, cuts, flags=flags)


def out(exe: Path, *args: str) -> list[str]:
    r = srccut.run(exe, *args)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout.splitlines()


OLD = [
    "old:",
    "/old/",
    "/old/account.uid u1",
    "/old/cache/",
    "/old/cache/c x",
    "/old/mkw.ini ini",
    "/old/save/",
    "/old/save-tx/",
    "/old/save-tx/work/",
    "/old/save-tx/work/a x",
    "/old/save/0001/",
    "/old/save/0001/slot0 s1",
    "/old/temp/",
    "/old/temp/t x",
]


def test_old_profile_is_copied_without_temp_cache_or_save_tx(exe: Path) -> None:
    # #1096: the new game folder gets the account, the save and the settings; the old profile stays as it was
    assert out(exe, "migrate", "fresh") == [
        "/new/",
        "/new/account.uid u1",
        "/new/mkw.ini ini",
        "/new/save/",
        "/new/save/0001/",
        "/new/save/0001/slot0 s1",
        *OLD,
    ]


def test_a_save_already_in_the_new_folder_is_kept(exe: Path) -> None:
    # a save RecompLauncher restored stays; the rest comes over
    assert out(exe, "migrate", "restored") == [
        "/new/",
        "/new/account.uid u1",
        "/new/mkw.ini ini",
        "/new/save/",
        "/new/save/0002/",
        "/new/save/0002/slot0 r",
        *OLD,
    ]


def test_no_copy_over_an_account_or_without_one(exe: Path) -> None:
    assert out(exe, "migrate", "has-account")[:2] == ["/new/", "/new/account.uid u2"]
    assert out(exe, "migrate", "has-account")[2] == "old:"
    assert out(exe, "migrate", "no-account")[0] == "old:"


def test_links_go_as_links_and_their_targets_stay(exe: Path) -> None:
    assert out(exe, "remove", "free") == ["result 0 failed  error 0", "/target/", "/target/keep 3"]


def test_the_first_path_that_cannot_go_is_kept(exe: Path) -> None:
    # the held file and the folders above it stay; everything else goes
    assert out(exe, "remove", "held") == [
        "result -1 failed /t/d/b error 5",
        "/t/",
        "/t/d/",
        "/t/d/b 2",
        "/target/",
        "/target/keep 3",
    ]


@pytest.mark.parametrize(
    ("held", "line"),
    [
        ("0", "result 0 sleeps 0 failed "),
        ("3", "result 0 sleeps 3 failed "),  # let go after three tries
        ("-1", "result -1 sleeps 40 failed /t/d/b"),  # 2 s, then the path for the fatal's message
    ],
)
def test_removal_is_retried_while_held(exe: Path, held: str, line: str) -> None:
    assert out(exe, "retry", held) == [line]


STUCK = ["/p/save-tx/work-3/", "/p/save-tx/work-3/a stuck"]


def test_the_last_runs_working_copy_goes_and_older_leftovers_that_can(exe: Path) -> None:
    lines = out(exe, "work", "0")
    assert [ln for ln in lines if ln.startswith("log: fs")] == []
    assert sorted(ln for ln in lines if ln.startswith("/")) == [
        "/p/save-tx/",
        *STUCK,
        "/p/save-tx/work/",
        "/p/save-tx/work/a 1",
    ]


def test_a_working_copy_that_cannot_go_does_not_close_the_game(exe: Path) -> None:  # #1317
    lines = out(exe, "work", "-1")
    assert [ln for ln in lines if ln.startswith("log: fs")] == [
        "log: fs: cannot delete the old save working copy: /p/save-tx/work/Play/account.sav (OS error 5); "
        "this run's is /p/save-tx/work-2"
    ]
    assert sorted(ln for ln in lines if ln.startswith("/")) == [
        "/p/save-tx/",
        "/p/save-tx/work-2/",
        "/p/save-tx/work-2/a 1",
        *STUCK,
        "/p/save-tx/work/",
        "/p/save-tx/work/Play/",
        "/p/save-tx/work/Play/account.sav old",
    ]


@pytest.mark.parametrize(
    ("case", "lines"),
    [
        (
            "none",
            ["/p/save-backup/", "/p/save-backup/20261207-120000-500/", "/p/save-backup/20261207-120000-500/a old"],
        ),
        # the same millisecond as the newest: a suffix sorts it after
        (
            "same-ms",
            [
                "/p/save-backup/",
                "/p/save-backup/20261207-120000-500/",
                "/p/save-backup/20261207-120000-500-001/",
                "/p/save-backup/20261207-120000-500-001/a old",
            ],
        ),
        # past a suffixed one too; three kept, the oldest two pruned, names not starting with a digit left alone
        (
            "many",
            [
                "/p/save-backup/",
                "/p/save-backup/20261207-120000-500/",
                "/p/save-backup/20261207-120000-500-001/",
                "/p/save-backup/20261207-120000-500-002/",
                "/p/save-backup/20261207-120000-500-002/a old",
                "/p/save-backup/notes/",
            ],
        ),
        # gmtime refused the clock: a zeroed date, not the stack's bytes
        (
            "no-clock",
            ["/p/save-backup/", "/p/save-backup/19000100-000000-500/", "/p/save-backup/19000100-000000-500/a old"],
        ),
    ],
)
def test_replaced_saves_rotate_through_sorted_backups(exe: Path, case: str, lines: list[str]) -> None:
    assert out(exe, "backup", case) == lines


def test_commit_copies_changed_files_links_the_rest_and_backs_up_the_old_save(exe: Path) -> None:
    lines = out(exe, "commit", "changed")
    assert lines[0] == "result 0 newest /p/save/u"
    backup = [ln for ln in lines if ln.startswith("/p/save-backup/2")]
    assert [ln.split("/", 4)[-1] for ln in backup] == ["", "a 1 x2", "b 2"]
    assert "/p/save/u/a 1 x2" in lines  # the same file as the backup's
    assert "/p/save/u/b 3" in lines
    # the working copy stays the save mount's root; no staging, finished commit or replaced save is left
    assert [ln for ln in lines if ln.startswith("/p/save-tx/")] == [
        "/p/save-tx/",
        "/p/save-tx/work/",
        "/p/save-tx/work/a 1",
        "/p/save-tx/work/b 3",
    ]


def test_a_benchmark_leaves_the_save_as_it_was(exe: Path) -> None:
    lines = out(exe, "commit", "benchmark")
    assert lines[0].startswith("result 0")
    assert "/p/save/u/b 2" in lines  # the working copy has b 3
    assert not [ln for ln in lines if ln.startswith("/p/save-backup/2")]


def test_a_commit_that_changes_nothing_makes_no_backup(exe: Path) -> None:
    lines = out(exe, "commit", "unchanged")
    assert lines[0] == "result 0 newest /p/save/u"
    assert "/p/save-backup/" in lines
    assert not [ln for ln in lines if ln.startswith("/p/save-backup/2")]
    assert "/p/save/u/b 2" in lines


def test_a_held_save_keeps_the_commit_waiting_until_the_next_start(exe: Path) -> None:
    lines = out(exe, "commit", "held")
    assert lines[0].startswith("log: fs: save commit: the committed save cannot be replaced (held)")
    assert lines[1] == "result 0 newest /p/save-tx/ready-0000000001"
    assert lines[2] == "log: host save recovery: completed a finished commit"
    assert "/p/save/u/b 3" in lines
    assert [ln.split("/", 4)[-1] for ln in lines if ln.startswith("/p/save-backup/2")] == ["", "a 1 x2", "b 2"]


@pytest.mark.parametrize(
    ("case", "save", "stage"),
    [("uid", "/sync/u", "/sync/.mkw-save-tx-u/"), ("dir", "/sync/saves/u", "/sync/saves/.mkw-save-tx-u/")],
)
def test_a_save_folder_linked_to_another_drive_takes_the_commit_and_stays_a_link(
    exe: Path, case: str, save: str, stage: str
) -> None:
    lines = out(exe, "linked", case)
    assert lines[:3] == [
        "save dir accepted 1",
        f"log: fs: the save folder /p/save/u is a link to {save}; commits are staged in {stage[:-1]}",
        "followed 1",
    ]
    assert lines[3] == f"result 0 newest {save}"
    # the link is where the player put it, and the save it points to has the commit
    assert ("/p/save/u (link)" if case == "uid" else "/p/save (link)") in lines
    assert f"{save}/a 1" in lines  # unchanged: hard-linked to the replaced save, which then went to another drive
    assert f"{save}/b 3" in lines
    # staging left empty beside the save; the replaced save copied (not renamed) into the profile's save-backup
    assert stage in lines and not [ln for ln in lines if ln.startswith(stage) and ln != stage]
    assert [ln.split("/", 4)[-1] for ln in lines if ln.startswith("/p/save-backup/2")] == ["", "a 1", "b 2"]
