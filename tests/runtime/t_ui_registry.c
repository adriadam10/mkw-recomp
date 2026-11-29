// The UI registry (runtime/ui/shell/registry.c) and the plugins' "ui" extension (runtime/plugin/ui_ext.c, the ABI of
// runtime/plugin/mkw_ui.h), built alone by test_ui_registry.py with the rest of the runtime stubbed below: the limits
// and the validation of what a plugin passes, registrations coming and going, the build pass and its events, a
// canvas's checked triangles, the extension's lookup (also from a plugin API table that ends before `extension`), the
// start screen's load point (only enabled mods, only libraries whose file names the export) and, with the platform's
// real plat_guard_run (-DT_REAL_GUARD: win32_mem.c + win32_jmp.c, or linux_mem.c + linux_share.c), faults in a build, a canvas's draw
// and mkw_ui_init, in a process that never called mem_init: the start screen's situation.
// Usage: t_ui_registry game|launcher   Prints "ok" and exits 0, else the failed check.
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "mkw_ui.h"
#include "registry.h"
#include "ui_ext.h"
#include "platform/platform.h"

#define CHECK(c)                                                                                                       \
    do {                                                                                                               \
        if (!(c)) { printf("failed: %s (line %d)\n", #c, __LINE__); return 1; }                                        \
    } while (0)

// ---- the runtime around the two files
static int locks;   // held now: a callback of a plugin's must see 0
void plat_mutex_lock(PlatMutex *m) { (void)m; locks++; }
void plat_mutex_unlock(PlatMutex *m) { (void)m; locks--; }
uint64_t plat_now_ns(void) { static uint64_t t; return t += 1000; }
#ifndef T_REAL_GUARD
int plat_guard_run(void (*fn)(void *arg), void *arg, PlatCrash *why) { (void)why; fn(arg); return 1; }
#elif !defined(_WIN32)
void alt_stack(void) {}   // linux.c's signal stack for the thread: the handler runs on the thread's own here
#endif

static int logged;
static char last_log[1024];
void rt_log(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(last_log, sizeof last_log, fmt, ap);
    va_end(ap);
    logged++;
}
const char rt_port_version[] = "0.0.0-test";
const char *menu_lang(void) { return "en"; }
static const char *mods_list = "";
const char *cfg_get(const char *name) { return !strcmp(name, "MKW_MODS") ? mods_list : NULL; }
const char *cfg_game_dir(void) { return "game"; }
void player_active_dir(const char *base, char *out, size_t cap) { snprintf(out, cap, "%s/players/2", base); }
void player_name(const char *dir, char *out) { (void)dir; strcpy(out, "Tester"); }
static char set_dir[256], set_key[64], set_value[64];
int mod_settings_get(const char *dir, const char *mod, const char *key, char *out, size_t cap) {
    (void)mod;
    if (strcmp(dir, set_dir) || strcmp(key, set_key)) return 0;
    snprintf(out, cap, "%s", set_value);
    return 1;
}
int mod_settings_set(const char *dir, const char *mod, const char *key, const char *value) {
    (void)mod;
    snprintf(set_dir, sizeof set_dir, "%s", dir);
    snprintf(set_key, sizeof set_key, "%s", key);
    snprintf(set_value, sizeof set_value, "%s", value ? value : "");
    return 1;
}
uint32_t plugin_texture_create(int w, int h, const uint8_t *rgba, int row_bytes, int flags) {
    (void)rgba, (void)row_bytes, (void)flags;
    return (uint32_t)(w * 1000 + h);
}
int plugin_texture_update(uint32_t handle, const uint8_t *rgba, int row_bytes) { (void)handle, (void)rgba, (void)row_bytes; return 1; }
void plugin_texture_destroy(uint32_t handle) { (void)handle; }

// The start screen's mods: alpha (enabled, a.lib exports mkw_ui_init), beta (enabled, b.lib has no UI), gamma (not
// enabled until later; its file names the export), crash (its mkw_ui_init faults), liar (its file names the export without exporting it).
static int opened_a, opened_b, opened_g, opened_crash, opened_liar, inits_a, closes_a;
static const MkwUiApi *api_a;
static void a_closed(void *user) { (void)user; closes_a++; }
static int a_ui_init(const MkwUiApi *ui, uint32_t version, const char **message) {
    (void)message;
    if (locks || version != MKW_UI_VERSION || ui->size != sizeof *ui || ui->host != MKW_UI_HOST_LAUNCHER) return 9;
    api_a = ui;
    inits_a++;
    ui->on_close(ui->ctx, a_closed, NULL);
    MkwUiHomeItem h = {.size = sizeof h, .kind = MKW_UI_HOME_SIDEBAR, .id = "friends", .title = "Friends", .badge = 3};
    return ui->home_item(ui->ctx, &h) ? 0 : 8;
}
static int crash_ui_init(const MkwUiApi *ui, uint32_t version, const char **message) {
    (void)ui, (void)version, (void)message;
    *(volatile int *)(uintptr_t)8 = 1;
    return 0;
}
static int declining_ui_init(const MkwUiApi *ui, uint32_t version, const char **message) {
    (void)ui, (void)version;
    *message = "not this build";
    return 3;
}
static int has(const char *s, const char *part) { return strstr(s, part) != NULL; }
int plat_dir_exists(const char *path) { return has(path, "/mods/") && has(path, "/plugin"); }
int plat_file_list(const char *dir, const char *ext, int (*cb)(const char *name, void *ctx), void *ctx) {
    (void)ext;
    const char *name = has(dir, "/alpha/") ? "a.lib" : has(dir, "/beta/") ? "b.lib" : has(dir, "/gamma/") ? "g.lib"
                     : has(dir, "/crash/") ? "c.lib" : has(dir, "/liar/") ? "l.lib" : has(dir, "/no/") ? "n.lib" : NULL;
    return name ? cb(name, ctx), 1 : 0;
}
uint8_t *plat_file_read(const char *path, uint64_t *size) {
    static const char with[] = "MZ..\0other_export\0mkw_ui_init\0mkw_plugin_init", without[] = "MZ..\0mkw_ui_init_not\0xmkw_ui_ini";
    int yes = !has(path, "b.lib");
    uint8_t *b = malloc(sizeof with);
    memcpy(b, yes ? with : without, yes ? sizeof with : sizeof without);
    *size = yes ? sizeof with : sizeof without;
    return b;
}
void *plat_lib_open(const char *path) {
    opened_a += has(path, "a.lib"), opened_b += has(path, "b.lib"), opened_g += has(path, "g.lib");
    opened_crash += has(path, "c.lib"), opened_liar += has(path, "l.lib");
    return (void *)path;   // the "library" is its path
}
void *plat_lib_sym(void *lib, const char *name) {
    if (strcmp(name, "mkw_ui_init")) return NULL;
    const char *path = lib;
    return has(path, "a.lib") ? (void *)a_ui_init : has(path, "c.lib") ? (void *)crash_ui_init
         : has(path, "n.lib") ? (void *)declining_ui_init : NULL;
}

// ---- the registry alone
static void noop_build(const MkwUiBuilder *b, void *user) { (void)b, (void)user; }

static UiReg page_of(uint32_t owner, const char *id) {
    UiReg r = {.owner = owner, .kind = MKW_UI_PAGE, .variant = MKW_UI_LAYOUT_SIDEBAR_CONTENT};
    snprintf(r.id, sizeof r.id, "%s", id);
    return r;
}

static int test_registrations(void) {
    const char *why = NULL;
    UiReg out[UI_REGS], r, got;

    CHECK(ui_id_ok("a") && ui_id_ok("options/voice:1.x_-") && !ui_id_ok("") && !ui_id_ok(NULL) && !ui_id_ok("a b"));
    CHECK(!ui_id_ok("0123456789012345678901234567890123456789012345678901234567890123"));   // 64
    CHECK(ui_id_ok("012345678901234567890123456789012345678901234567890123456789012"));     // 63
    char cut[8];
    CHECK(ui_str_copy(cut, sizeof cut, "abcdef\xc3\xa9z") == 6 && !strcmp(cut, "abcdef"));   // no half character
    CHECK(ui_str_copy(cut, sizeof cut, "a\tb\x01\xff\xc3") == 6 && !strcmp(cut, "a b ??"));
    CHECK(ui_str_copy(cut, sizeof cut, NULL) == 0 && !cut[0]);

    // an owner must be open; the runtime's own (0) always is
    r = page_of(1, "options");
    CHECK(!ui_reg_set(&r, &why) && why && has(why, "closed"));
    CHECK(ui_reg_owner_open(1, "alpha") && ui_reg_owner_open(2, "beta") && !ui_reg_owner_open(0, "x") &&
          !ui_reg_owner_open(UI_OWNERS, "x"));
    uint32_t v0 = ui_reg_version();
    uint32_t s1 = ui_reg_set(&r, &why);
    CHECK(s1 && !why && ui_reg_version() != v0);

    // validation: each refused with a reason, nothing registered
    UiReg bad = r;
    bad.id[0] = 0;
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, strcpy(bad.id, "has space");
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, bad.kind = 99;
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, bad.owner = UI_OWNERS;
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, bad.variant = 7;
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, bad.variant = MKW_UI_LAYOUT_CONTENT, strcpy(bad.id, "nobuild");   // a content page without build
    CHECK(!ui_reg_set(&bad, &why) && why);
    bad = r, bad.flags = 0x80;
    CHECK(!ui_reg_set(&bad, &why) && why);
    UiReg nav = {.owner = 1, .kind = MKW_UI_NAV_ITEM, .build = noop_build};
    strcpy(nav.id, "voice"), strcpy(nav.parent, "missing"), strcpy(nav.title, "Voice");
    CHECK(!ui_reg_set(&nav, &why) && has(why, "page"));
    strcpy(nav.parent, "options");
    nav.build = NULL;
    CHECK(!ui_reg_set(&nav, &why) && why);
    nav.build = noop_build;
    UiReg tab = {.owner = 1, .kind = MKW_UI_TAB, .variant = MKW_UI_TAB_OVERLAY};
    strcpy(tab.id, "online"), strcpy(tab.title, "Online");
    CHECK(!ui_reg_set(&tab, &why) && why);   // neither a page nor build
    UiReg toast = {.owner = 1, .kind = MKW_UI_TOAST, .seconds = -1};
    strcpy(toast.id, "t"), strcpy(toast.title, "T");
    CHECK(!ui_reg_set(&toast, &why) && why);
    CHECK(ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, UI_REGS) == 1);

    // an update keeps the serial and counts; an unterminated title is cut, never read past
    r.variant = MKW_UI_LAYOUT_SIDEBAR_CONTENT;
    memset(r.title, 'x', sizeof r.title);
    CHECK(ui_reg_set(&r, &why) == s1 && ui_reg_get(s1, &got) && got.rev == 2 && strlen(got.title) == UI_TITLE_MAX - 1);

    // sidebar entries: by order, then age; the same id in another page is another entry
    for (int i = 0; i < 3; i++) {
        snprintf(nav.id, sizeof nav.id, "n%d", i);
        nav.order = i == 2 ? -5 : 10;
        CHECK(ui_reg_set(&nav, &why));
    }
    r = page_of(1, "other");
    CHECK(ui_reg_set(&r, &why));
    strcpy(nav.parent, "other"), strcpy(nav.id, "n0");
    CHECK(ui_reg_set(&nav, &why));
    CHECK(ui_reg_list(MKW_UI_NAV_ITEM, 1, "options", out, UI_REGS) == 3);
    CHECK(!strcmp(out[0].id, "n2") && !strcmp(out[1].id, "n0") && !strcmp(out[2].id, "n1"));
    CHECK(ui_reg_list(MKW_UI_NAV_ITEM, 1, NULL, out, UI_REGS) == 4 && ui_reg_list(MKW_UI_NAV_ITEM, 2, NULL, out, UI_REGS) == 0);
    CHECK(ui_reg_list(MKW_UI_NAV_ITEM, 1, NULL, out, 2) == 2);

    // dynamic: one entry by "page/entry", a page with its entries, an id of any kind
    CHECK(ui_reg_remove(1, MKW_UI_NAV_ITEM, "options/n1") == 1 && ui_reg_remove(1, MKW_UI_NAV_ITEM, "options/n1") == 0);
    CHECK(ui_reg_remove(2, MKW_UI_ANY, "options") == 0);   // another owner's
    CHECK(ui_reg_remove(1, MKW_UI_PAGE, "options") == 3 && !ui_reg_get(s1, &got));
    CHECK(ui_reg_list(MKW_UI_NAV_ITEM, 1, NULL, out, UI_REGS) == 1 && !strcmp(out[0].parent, "other"));
    CHECK(ui_reg_remove(1, MKW_UI_ANY, "other") == 2);

    // limits per owner: one plugin cannot take another's room
    for (int i = 0; i < UI_OWNER_PAGES + 1; i++) {
        char id[16];
        snprintf(id, sizeof id, "p%d", i);
        r = page_of(1, id);
        CHECK((ui_reg_set(&r, &why) != 0) == (i < UI_OWNER_PAGES));
    }
    CHECK(has(why, "too many"));
    r = page_of(2, "p0");
    CHECK(ui_reg_set(&r, &why));
    strcpy(nav.parent, "p0");
    for (int i = 0; i < UI_OWNER_NAVS + 1; i++) {
        snprintf(nav.id, sizeof nav.id, "n%d", i);
        CHECK((ui_reg_set(&nav, &why) != 0) == (i < UI_OWNER_NAVS));
    }
    // toasts: the newest replaces the oldest; the same id replaces in place
    toast.seconds = 4;
    uint32_t first = 0, last = 0;
    for (int i = 0; i < UI_OWNER_TOASTS + 2; i++) {
        snprintf(toast.id, sizeof toast.id, "toast:%d", i);
        last = ui_reg_set(&toast, &why);
        CHECK(last);
        if (!i) first = last;
    }
    CHECK(ui_reg_list(MKW_UI_TOAST, 1, NULL, out, UI_REGS) == UI_OWNER_TOASTS && !ui_reg_get(first, &got));
    CHECK(!strcmp(out[0].id, "toast:2") && out[UI_OWNER_TOASTS - 1].serial == last);
    strcpy(toast.title, "again");
    CHECK(ui_reg_set(&toast, &why) == last && ui_reg_get(last, &got) && !strcmp(got.title, "again"));
    CHECK(ui_reg_remove_serial(last) && !ui_reg_remove_serial(last));

    // an owner closed: everything of it goes, the other's stays; open again starts empty
    ui_reg_owner_close(1);
    CHECK(ui_reg_owner_state(1) == UI_OWNER_CLOSED);
    CHECK(ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, UI_REGS) == 1 && out[0].owner == 2);
    CHECK(ui_reg_list(MKW_UI_TOAST, UI_OWNER_ANY, NULL, out, UI_REGS) == 0);
    r = page_of(1, "late");
    CHECK(!ui_reg_set(&r, &why));
    ui_reg_owner_close(2);
    CHECK(ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, UI_REGS) == 0);

    // the runtime's own owner is not limited per kind; the table is what bounds it
    int n = 0;
    for (; n < UI_REGS + 5; n++) {
        char id[16];
        snprintf(id, sizeof id, "core%d", n);
        r = page_of(UI_OWNER_CORE, id);
        r.kind = MKW_UI_HOME_ITEM, r.variant = MKW_UI_HOME_CARD, strcpy(r.title, "t");
        if (!ui_reg_set(&r, &why)) break;
    }
    CHECK(n == UI_REGS && why);
    for (int i = 0; i < n; i++) {
        char id[16];
        snprintf(id, sizeof id, "core%d", i);
        CHECK(ui_reg_remove(UI_OWNER_CORE, MKW_UI_HOME_ITEM, id) == 1);
    }
    CHECK(!locks);
    return 0;
}

// ---- the build pass
static struct {
    int toggle, choice, pressed, action, item, activated, text_changed, range_changed, late;
    double range;
    char text[32];
    const MkwUiBuilder *b;
    int flood, big, open_list;
} B;

static void demo_build(const MkwUiBuilder *b, void *user) {
    static const char *const names[] = {"Low", "Medium", "High"};
    static const char *const acts[] = {"Join", "Remove"}, *const six[] = {"1", "2", "3", "4", "5", "6"};
    if (locks || user != &B) abort();
    B.b = b;
    b->section(b, "Voice");
    b->text(b, MKW_UI_TONE_WARN, "A paragraph\nof two lines");
    b->row_toggle(b, "voice", "Voice chat", "Talk to the room", &B.toggle);
    b->row_choice(b, "quality", "Quality", NULL, names, 3, &B.choice);
    B.range_changed = b->row_range(b, "volume", "Volume", NULL, 0, 100, 5, "%.0f %%", &B.range);
    B.text_changed = b->row_text(b, "name", "Name", "Your name", B.text, sizeof B.text, MKW_INPUT_DIGITS);
    b->disabled(b, 1);
    B.action = b->row_action(b, "signin", "Sign in", "Signed out", NULL);
    b->disabled(b, 0);
    B.pressed = b->button(b, "apply", "Apply", MKW_UI_BUTTON_PRIMARY);
    b->list_begin(b, "friends", "Nobody here");
    B.item = b->list_item(b, "f1", "Ana", "online", &(MkwUiIcon){MKW_UI_ICON_NAMED, 0, "person"}, 2, acts, 2);
    b->list_item(b, "f2", "Bo", NULL, NULL, 0, six, 6);   // more actions than an item takes: the first 4
    // left open on purpose: the pass closes it
    B.activated = b->was_activated(b, "apply");
    for (int i = 0; i < B.flood; i++) b->text(b, 0, "x");
    if (B.big) {
        static char big[4000];
        memset(big, 'y', sizeof big - 1);
        for (int i = 0; i < 100; i++) b->text(b, 0, big);
    }
}

static void bad_build(const MkwUiBuilder *b, void *user) {
    static const char *const many[UI_CHOICES + 1] = {"a"};
    int v = 0, on = 0;
    double d = 0;
    char buf[8] = "x";
    (void)user;
    b->row_toggle(b, "has space", "bad id", NULL, &on);
    b->row_toggle(b, NULL, "no id", NULL, &on);
    b->row_toggle(b, "nullvalue", "no value", NULL, NULL);
    b->row_choice(b, "c", "too many", NULL, many, UI_CHOICES + 1, &v);
    b->row_choice(b, "c0", "none", NULL, many, 0, &v);
    b->row_range(b, "r", "empty range", NULL, 5, 5, 1, NULL, &d);
    b->row_text(b, "t", "no room", NULL, buf, 1, 0);
    b->list_item(b, "li", "outside a list", NULL, NULL, 0, NULL, 0);
    b->canvas(b, "cv", 10, 10, NULL, NULL);
    b->list_end(b);   // without a begin
    // what is taken, with what was wrong put right
    b->row_range(b, "fmt", "a format that reads a string", NULL, 0, 1, 0, "%s", &d);
    b->spacer(b, -3);
}

static int test_build(void) {
    const char *why = NULL;
    int n = 0;
    UiReg r = {.owner = 3, .kind = MKW_UI_PAGE, .variant = MKW_UI_LAYOUT_CONTENT, .build = demo_build, .user = &B};
    strcpy(r.id, "demo");
    CHECK(ui_reg_owner_open(3, "builder"));
    uint32_t s = ui_reg_set(&r, &why);
    CHECK(s);
    UiPass *p = ui_pass_new();
    CHECK(p);
    UiBuildInfo info = {.host = MKW_UI_HOST_GAME, .scale = 1.5f, .opened = 1, .language = "pt-BR", .profile_name = "Ana"};
    B.choice = 1, B.range = 250, strcpy(B.text, "12");
    CHECK(ui_reg_build(p, s + 1000, &info) == UI_BUILD_GONE);
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK);
    CHECK(B.b->size == sizeof(MkwUiBuilder) && B.b->host == MKW_UI_HOST_GAME && B.b->opened == 1 &&
          !strcmp(B.b->language, "pt-BR") && !strcmp(B.b->profile_name, "Ana"));
    const UiItem *it = ui_pass_items(p, &n);
    CHECK(n == 12 && !ui_pass_dropped(p) && ui_pass_build_ns(p) > 0);
    CHECK(it[0].kind == UI_ITEM_SECTION && !strcmp(it[0].label, "Voice") && !it[0].id[0]);
    CHECK(it[1].kind == UI_ITEM_TEXT && it[1].style == MKW_UI_TONE_WARN && strchr(it[1].label, '\n'));
    CHECK(it[2].kind == UI_ITEM_TOGGLE && !strcmp(it[2].id, "voice") && it[2].ivalue == 0 && !strcmp(it[2].desc, "Talk to the room"));
    CHECK(it[3].kind == UI_ITEM_CHOICE && it[3].n_names == 3 && it[3].ivalue == 1 && !strcmp(it[3].names[2], "High") && !it[3].desc[0]);
    CHECK(it[4].kind == UI_ITEM_RANGE && it[4].num == 100 && it[4].lo == 0 && it[4].hi == 100 && it[4].step == 5 &&
          !strcmp(it[4].fmt, "%.0f %%"));   // 250 shown as the range's end
    CHECK(it[5].kind == UI_ITEM_TEXT_FIELD && !strcmp(it[5].value, "12") && it[5].ivalue == (int)sizeof B.text - 1 &&
          it[5].style == MKW_INPUT_DIGITS && !strcmp(it[5].desc, "Your name"));
    CHECK(it[6].kind == UI_ITEM_ACTION && (it[6].flags & UI_ITEMF_DISABLED) && !strcmp(it[6].value, "Signed out"));
    CHECK(it[7].kind == UI_ITEM_BUTTON && !(it[7].flags & UI_ITEMF_DISABLED) && it[7].style == MKW_UI_BUTTON_PRIMARY);
    CHECK(it[8].kind == UI_ITEM_LIST_BEGIN && it[8].ivalue == 2 && !strcmp(it[8].value, "Nobody here"));
    CHECK(it[9].kind == UI_ITEM_LIST_ITEM && (it[9].flags & UI_ITEMF_IN_LIST) && it[9].icon_kind == MKW_UI_ICON_NAMED &&
          !strcmp(it[9].icon, "person") && it[9].ivalue == 2 && it[9].n_names == 2 && !strcmp(it[9].names[1], "Remove"));
    CHECK(it[10].kind == UI_ITEM_LIST_ITEM && it[10].n_names == UI_ACTIONS);
    CHECK(it[11].kind == UI_ITEM_LIST_END);   // closed by the pass
    CHECK(!B.pressed && !B.action && !B.item && !B.activated && !B.text_changed && !B.range_changed);

    // what the player did comes back in the next build, once
    ui_reg_event(s, "voice", UI_EV_VALUE, 1, 0, NULL);
    ui_reg_event(s, "quality", UI_EV_VALUE, 2, 0, NULL);
    ui_reg_event(s, "volume", UI_EV_VALUE, 0, 35, NULL);
    ui_reg_event(s, "name", UI_EV_VALUE, 0, 0, "0123456789012345678901234567890123456789");   // longer than the plugin's buffer
    ui_reg_event(s, "apply", UI_EV_ACTIVATE, 0, 0, NULL);
    ui_reg_event(s, "f1", UI_EV_ACTIVATE, 2, 0, NULL);        // its second action
    ui_reg_event(s, "bad id", UI_EV_ACTIVATE, 0, 0, NULL);    // not an id: dropped
    ui_reg_event(s + 1000, "apply", UI_EV_ACTIVATE, 0, 0, NULL);   // no such content: dropped
    info.opened = 0;
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK);
    it = ui_pass_items(p, &n);
    CHECK(B.toggle == 1 && it[2].ivalue == 1 && B.choice == 2 && it[3].ivalue == 2);
    CHECK(B.range_changed && B.range == 35 && it[4].num == 35);
    CHECK(B.text_changed && strlen(B.text) == sizeof B.text - 1 && !strcmp(it[5].value, B.text));
    CHECK(B.pressed == 1 && B.activated == 1 && B.item == 3 && !B.action && B.b->opened == 0);
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK);
    CHECK(!B.pressed && !B.activated && !B.item && !B.text_changed && B.toggle == 1);
    // a value outside what the row takes is not applied
    ui_reg_event(s, "quality", UI_EV_VALUE, 7, 0, NULL);
    ui_reg_event(s, "volume", UI_EV_VALUE, 0, 1e9, NULL);
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK && B.choice == 2 && B.range == 35);
    // events of a content that left the screen are forgotten
    ui_reg_event(s, "apply", UI_EV_ACTIVATE, 0, 0, NULL);
    ui_reg_events_drop(s);
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK && !B.pressed);
    // more events than a pass takes, and than the registry keeps: the build still runs
    for (int i = 0; i < UI_EVENTS * 2; i++) ui_reg_event(s, "apply", UI_EV_ACTIVATE, 0, 0, NULL);
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK && B.pressed);

    // the builder outside its build does nothing
    B.b->text(B.b, 0, "late");
    CHECK(!B.b->button(B.b, "apply", "late", 0));
    it = ui_pass_items(p, &n);
    CHECK(n == 12);

    // limits: 512 descriptors, the list still closed; 64 KiB of text
    B.flood = 2 * UI_PASS_ITEMS;
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK);
    it = ui_pass_items(p, &n);
    CHECK(n == UI_PASS_ITEMS && it[n - 1].kind == UI_ITEM_LIST_END && ui_pass_dropped(p) == 2 * UI_PASS_ITEMS - (UI_PASS_ITEMS - 12));
    B.flood = 0, B.big = 1;
    CHECK(ui_reg_build(p, s, &info) == UI_BUILD_OK);
    it = ui_pass_items(p, &n);
    CHECK(n > 12 && n < 12 + 100 && ui_pass_dropped(p) == 12 + 100 - n && it[n - 1].kind == UI_ITEM_LIST_END);
    CHECK(strlen(it[11].label) == UI_STRING_MAX - 1);   // a paragraph is cut at 1023 bytes
    B.big = 0;

    // what a build may not pass is left out and counted
    UiReg bad = r;
    strcpy(bad.id, "bad"), bad.build = bad_build;
    uint32_t sb = ui_reg_set(&bad, &why);
    CHECK(sb && ui_reg_build(p, sb, &info) == UI_BUILD_OK);
    it = ui_pass_items(p, &n);
    CHECK(n == 2 && ui_pass_dropped(p) == 9);
    CHECK(it[0].kind == UI_ITEM_RANGE && !strcmp(it[0].fmt, "%g") && it[0].step > 0 && it[1].kind == UI_ITEM_SPACER && it[1].h == 0);

    // removed while shown: the next build says so and the pass is empty
    CHECK(ui_reg_remove(3, MKW_UI_PAGE, "demo") == 1 && ui_reg_build(p, s, &info) == UI_BUILD_GONE);
    ui_pass_items(p, &n);
    CHECK(n == 0 && !locks);
    ui_pass_free(p);
    ui_reg_owner_close(3);
    return 0;
}

// ---- a canvas
static void canvas_draw(const MkwUiCanvas *c, void *user) {
    static const MkwDrawVert v[4] = {{0, 0, 0, 0, ~0u}, {50, 0, 1, 0, ~0u}, {50, 50, 1, 1, ~0u}, {0, 50, 0, 1, ~0u}};
    static const uint16_t idx[9] = {0, 1, 2, 0, 2, 3, 0, 1, 9};
    static const MkwDrawCmd cmd[] = {
        {{-10, -10, 1000, 1000}, 7, 0, 0, 6},   // good; its clip is cut to the box
        {{0, 0, 10, 10}, 7, 0, 6, 3},           // an index outside the vertices
        {{0, 0, 10, 10}, 7, 0, 0, 4},           // not whole triangles
        {{0, 0, 10, 10}, 7, 0, 6, 9},           // past the indices
        {{0, 0, 10, 10}, 7, 4, 0, 3},           // no vertex at its offset
        {{20, 20, 10, 10}, 7, 0, 0, 3},         // an empty clip
        {{5, 5, 30, 30}, 8, 0, 3, 3},           // good
    };
    MkwDrawList l[2] = {{v, idx, cmd, 4, 9, 7}, {v, idx, cmd, 4, 9, 1}};
    if (locks || c->size != sizeof *c || c->width != 200 || c->height != 100) abort();
    *(int *)user += 1;
    c->triangles(c, l, 2);
    c->triangles(c, NULL, 1);
    MkwDrawList huge = {v, idx, cmd, UI_CANVAS_VTX, 9, 1};   // more than a canvas holds: left out, not read
    c->triangles(c, &huge, 1);
}

static void canvas_build(const MkwUiBuilder *b, void *user) {
    b->text(b, 0, "above");
    b->canvas(b, "cam", 0, 120, canvas_draw, user);
    for (int i = 0; i < UI_PASS_CANVASES + 2; i++) b->canvas(b, "more", 10, 10, canvas_draw, user);
}

static int test_canvas(void) {
    const char *why = NULL;
    int n = 0, draws = 0;
    UiReg r = {.owner = 4, .kind = MKW_UI_PAGE, .variant = MKW_UI_LAYOUT_CONTENT, .build = canvas_build, .user = &draws};
    strcpy(r.id, "cam");
    CHECK(ui_reg_owner_open(4, "canvas"));
    uint32_t s = ui_reg_set(&r, &why);
    UiPass *p = ui_pass_new();
    CHECK(s && p && ui_reg_build(p, s, NULL) == UI_BUILD_OK);
    const UiItem *it = ui_pass_items(p, &n);
    CHECK(n == 1 + UI_PASS_CANVASES && ui_pass_dropped(p) == 3 && it[1].kind == UI_ITEM_CANVAS && it[1].h == 120);
    UiCanvasDraw d;
    CHECK(ui_reg_canvas(p, 0, 200, 100, 1, 0.016f, &d) == 0);   // not a canvas
    CHECK(ui_reg_canvas(p, 1, 200, 100, 1, 0.016f, &d) == 1 && draws == 1);
    CHECK(d.n_vtx == 8 && d.n_idx == 18 && d.n_cmd == 3);
    CHECK(d.cmd[0].clip[0] == 0 && d.cmd[0].clip[1] == 0 && d.cmd[0].clip[2] == 200 && d.cmd[0].clip[3] == 100);
    CHECK(d.cmd[1].texture == 8 && d.cmd[1].idx_offset == 3 && d.cmd[1].clip[2] == 30);
    CHECK(d.cmd[2].vtx_offset == 4 && d.cmd[2].idx_offset == 9 && d.cmd[2].idx_count == 6);   // the second list, moved
    for (uint32_t c = 0; c < d.n_cmd; c++)
        for (uint32_t i = 0; i < d.cmd[c].idx_count; i++)
            CHECK(d.cmd[c].vtx_offset + d.idx[d.cmd[c].idx_offset + i] < d.n_vtx);
    CHECK(ui_reg_canvas(p, 1, 0, 100, 1, 0.016f, &d) == 0 && draws == 1);   // no box: not drawn
    ui_pass_free(p);
    ui_reg_owner_close(4);
    return 0;
}

// ---- faults (the platform's real guard)
#ifdef T_REAL_GUARD
static int crashes, told;
static void crash_report(const PlatCrash *c) {   // a fault outside a guard: the process's end, as main.c's handler
    printf("failed: unguarded %s at %s+%#llx\n", c->what, c->module ? c->module : "?", (unsigned long long)c->offset);
    fflush(stdout);
    crashes++;
    exit(3);
}
static void fault_told(void *user) { *(int *)user += 1; }
static void faulting_build(const MkwUiBuilder *b, void *user) {
    b->text(b, 0, "before the fault");
    b->list_begin(b, "l", NULL);
    *(volatile int *)user = 1;   // user is a bad address
    b->text(b, 0, "never");
}
static void zero_div_draw(const MkwUiCanvas *c, void *user) {
    volatile int seven = 7, zero = 0;   // both read at run time: 1 / x compiles to compares, without a division
    (void)c;
    *(int *)user = seven / zero;
}
static void canvas_fault_build(const MkwUiBuilder *b, void *user) { b->canvas(b, "c", 10, 10, zero_div_draw, user); }
static void faulting_activate(void *user) { ((void (*)(void))user)(); }   // a call to a wild address

static int test_faults(void) {
    const char *why = NULL;
    int n = 1, sink = 0;
    UiReg out[8];
    UiNotice note;
    UiPass *p = ui_pass_new();
    CHECK(p);
    while (ui_reg_notice_take(&note)) {}

    // a build: the owner's registrations go, the pass is empty, one notice, on_fault once, nothing registered after
    CHECK(ui_reg_owner_open(5, "faulty") && ui_reg_owner_open(6, "healthy"));
    ui_reg_owner_on_fault(5, fault_told, &told);
    UiReg r = {.owner = 5, .kind = MKW_UI_PAGE, .variant = MKW_UI_LAYOUT_CONTENT, .build = faulting_build, .user = (void *)16};
    strcpy(r.id, "boom");
    uint32_t s = ui_reg_set(&r, &why);
    UiReg tab = {.owner = 5, .kind = MKW_UI_TAB, .variant = MKW_UI_TAB_OVERLAY};
    strcpy(tab.id, "online"), strcpy(tab.title, "Online"), strcpy(tab.page, "boom");
    UiReg ok = {.owner = 6, .kind = MKW_UI_PAGE, .variant = MKW_UI_LAYOUT_CONTENT, .build = noop_build};
    strcpy(ok.id, "fine");
    uint32_t s_ok = ui_reg_set(&ok, &why);
    CHECK(s && s_ok && ui_reg_set(&tab, &why));
    ui_reg_event(s, "x", UI_EV_ACTIVATE, 0, 0, NULL);
    CHECK(ui_reg_build(p, s, NULL) == UI_BUILD_FAULT);
    ui_pass_items(p, &n);
    CHECK(n == 0 && !locks && told == 1);
    CHECK(ui_reg_owner_state(5) == UI_OWNER_FAULTED && ui_reg_owner_state(6) == UI_OWNER_OPEN);
    CHECK(ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, 8) == 1 && out[0].owner == 6);
    CHECK(ui_reg_list(MKW_UI_TAB, UI_OWNER_ANY, NULL, out, 8) == 0);
    CHECK(ui_reg_notice_take(&note) && note.owner == 5 && note.kind == UI_NOTICE_FAULT && !strcmp(note.mod, "faulty") &&
          has(note.detail, "build") && !ui_reg_notice_take(&note));
    CHECK(!ui_reg_set(&r, &why) && has(why, "closed") && !ui_reg_owner_open(5, "faulty"));
    CHECK(ui_reg_build(p, s, NULL) == UI_BUILD_GONE && ui_reg_build(p, s_ok, NULL) == UI_BUILD_OK);

    // a canvas's draw (a division by zero), then an activate (a wild call): the same end for their owner
    ok.build = canvas_fault_build, ok.user = &sink;
    CHECK(ui_reg_set(&ok, &why) == s_ok && ui_reg_build(p, s_ok, NULL) == UI_BUILD_OK);
    UiCanvasDraw d;
    CHECK(ui_reg_canvas(p, 0, 10, 10, 1, 0.016f, &d) == -1 && ui_reg_owner_state(6) == UI_OWNER_FAULTED && !d.n_cmd);
    CHECK(ui_reg_notice_take(&note) && has(note.detail, "canvas"));
    CHECK(ui_reg_owner_open(7, "wild"));
    UiReg home = {.owner = 7, .kind = MKW_UI_HOME_ITEM, .variant = MKW_UI_HOME_DOCK, .activate = faulting_activate,
                  .user = (void *)(uintptr_t)0x10};
    strcpy(home.id, "h"), strcpy(home.title, "H");
    uint32_t sh = ui_reg_set(&home, &why);
    CHECK(sh && ui_reg_activate(sh) == -1 && ui_reg_owner_state(7) == UI_OWNER_FAULTED && ui_reg_activate(sh) == 0);
    CHECK(ui_reg_notice_take(&note) && has(note.detail, "activate") && !crashes && !locks);
    // the guard is still good after three faults
    CHECK(ui_reg_owner_open(8, "again"));
    r.owner = 8;
    s = ui_reg_set(&r, &why);
    CHECK(s && ui_reg_build(p, s, NULL) == UI_BUILD_FAULT && ui_reg_owner_state(8) == UI_OWNER_FAULTED);
    CHECK(ui_reg_notice_take(&note) && note.owner == 8 && !ui_reg_notice_take(&note));
    ui_pass_free(p);
    return 0;
}
#endif

// ---- the extension, in the game
static void *old_table_called;
static const void *never_extension(const char *name, uint32_t version) {
    (void)version;
    old_table_called = (void *)name;
    return NULL;
}
static const void *game_extension(const char *name, uint32_t version) {
    return ui_ext_api("alpha", "game/mods/alpha", "a.lib", name, version);
}
static void closed_cb(void *user) { *(int *)user += 1; }

static int test_game(void) {
    UiReg out[8];
    // a table of a runtime before the extension: it ends where `extension` would be, and what follows is not read
    struct { MkwPluginApi api; } old = {0};
    old.api.size = offsetof(MkwPluginApi, extension);
    old.api.version = MKW_PLUGIN_API_VERSION;
    old.api.extension = never_extension;
    CHECK(!mkw_ui_get(&old.api) && !old_table_called && !mkw_ui_get(NULL));
    old.api.size = sizeof old.api, old.api.extension = NULL;   // a runtime that has the field and no extension
    CHECK(!mkw_ui_get(&old.api));

    MkwPluginApi api = {.size = sizeof api, .version = MKW_PLUGIN_API_VERSION, .extension = game_extension};
    CHECK(!mkw_ui_get(&api));   // before the game's plugins start: no host
    ui_ext_game_start("players/1");
    CHECK(!api.extension("net", 1) && !api.extension("ui", 0) && !api.extension("ui", MKW_UI_VERSION + 1) &&
          !api.extension(NULL, 1));
    const MkwUiApi *ui = mkw_ui_get(&api);
    CHECK(ui && ui == mkw_ui_get(&api) && ui->size == sizeof *ui && ui->version == MKW_UI_VERSION &&
          ui->host == MKW_UI_HOST_GAME && !strcmp(ui->mod_name, "alpha") && !strcmp(ui->language, "en") &&
          !strcmp(ui->profile_name, "Tester") && !strcmp(ui->port_version, "0.0.0-test"));
    CHECK(ui_ext_api("beta", "game/mods/beta", "b.lib", "ui", 1) != ui);   // one table per plugin

    // registrations through the table; a struct smaller than the call needs, a long id and a wrong ctx are refused
    MkwUiPage page = {.size = sizeof page, .layout = MKW_UI_LAYOUT_SIDEBAR_CONTENT, .id = "options", .title = "MKWMP"};
    CHECK(ui->page(ui->ctx, &page) == 1 && ui->page(NULL, &page) == 0 && ui->page((char *)ui->ctx + 1, &page) == 0);
    MkwUiPage shorter = page;
    shorter.size = 8, shorter.id = "short";
    int before = logged;
    CHECK(ui->page(ui->ctx, &shorter) == 0 && logged == before + 1 && ui->page(ui->ctx, NULL) == 0);
    char long_id[80];
    memset(long_id, 'a', sizeof long_id - 1), long_id[sizeof long_id - 1] = 0;
    page.id = long_id;
    CHECK(ui->page(ui->ctx, &page) == 0);
    MkwUiNavItem nav = {.size = sizeof nav, .page = "options", .id = "voice", .label = "Voice", .build = noop_build,
                        .icon = {MKW_UI_ICON_NAMED, 0, "mic"}, .badge = MKW_UI_BADGE_DOT};
    MkwUiTab tab = {.size = sizeof tab, .id = "online", .title = "Online", .page = "options"};
    MkwUiHomeItem home = {.size = sizeof home, .kind = MKW_UI_HOME_DOCK, .id = "friends", .title = "Friends", .badge = 2,
                          .icon = {MKW_UI_ICON_TEXTURE, 77, NULL}, .page = "options"};
    MkwUiToast toast = {.size = sizeof toast, .tone = MKW_UI_TONE_OK, .title = "Ana is online"};
    CHECK(ui->nav_item(ui->ctx, &nav) && ui->tab(ui->ctx, &tab) && ui->home_item(ui->ctx, &home));
    CHECK(ui->toast(ui->ctx, &toast) && ui->toast(ui->ctx, &toast));   // without an id: two toasts
    CHECK(ui_reg_list(MKW_UI_TOAST, UI_OWNER_ANY, NULL, out, 8) == 2 && strcmp(out[0].id, out[1].id));
    CHECK(ui_reg_list(MKW_UI_TAB, UI_OWNER_ANY, NULL, out, 8) == 1 && out[0].variant == MKW_UI_TAB_OVERLAY && !strcmp(out[0].page, "options"));
    CHECK(ui_reg_list(MKW_UI_NAV_ITEM, UI_OWNER_ANY, "options", out, 8) == 1 && !strcmp(out[0].icon, "mic") && out[0].badge == -1);
    CHECK(ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 1 && out[0].icon_texture == 77 && out[0].badge == 2);
    home.badge = 5;   // set again: updated in place
    CHECK(ui->home_item(ui->ctx, &home) && ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 1 && out[0].badge == 5 && out[0].rev == 2);
    home.kind = 9, home.id = "bad";
    CHECK(!ui->home_item(ui->ctx, &home));

    // the rest of the table
    uint32_t owner = 0;
    char id[UI_ID_MAX], v[16];
    CHECK(ui->open(ui->ctx, "options") && !ui->open(ui->ctx, "nopage") && ui->open(ui->ctx, NULL));
    CHECK(ui_reg_nav_take(&owner, id) && !strcmp(id, "options") && ui_reg_nav_take(&owner, id) && !id[0] && !ui_reg_nav_take(&owner, id));
    CHECK(ui->setting_set(ui->ctx, "server", "local") && !strcmp(set_dir, "players/1") &&
          ui->setting_get(ui->ctx, "server", v, sizeof v) && !strcmp(v, "local"));
    CHECK(ui->texture_create(ui->ctx, 2, 3, NULL, 8, 0) == 2003 && ui->i18n(ui->ctx, "back") == NULL);
    uint32_t ver = ui_reg_version();
    ui->invalidate(ui->ctx);
    CHECK(ui_reg_version() != ver);
    ui->log(ui->ctx, "hello %d", 7);
    CHECK(has(last_log, "alpha") && has(last_log, "hello 7"));
    CHECK(ui->remove(ui->ctx, MKW_UI_NAV_ITEM, "options/voice") == 1 && ui->remove(ui->ctx, MKW_UI_ANY, "online") == 1 &&
          ui->remove(ui->ctx, MKW_UI_ANY, NULL) == 0);

    // a plugin that declines after registering: everything goes and its table is dead
    const MkwUiApi *beta = ui_ext_api("beta", "game/mods/beta", "b.lib", "ui", 1);
    page.id = "options";
    CHECK(beta && beta->page(beta->ctx, &page) && ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, 8) == 2);
    ui_ext_drop("beta", "b.lib");
    CHECK(ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, 8) == 1 && !beta->page(beta->ctx, &page) &&
          !ui_ext_api("beta", "game/mods/beta", "b.lib", "ui", 1));
    // mkw_ui_init in the game: the export of a library that has one; a decline leaves the UI out
    ui_ext_game_init("game/mods/no/plugin/n.lib", "no", "game/mods/no", "n.lib");
    UiNotice note;
    CHECK(ui_reg_notice_take(&note) && note.kind == UI_NOTICE_DECLINED && has(note.detail, "not this build") && !strcmp(note.mod, "no"));
    ui_ext_game_init("game/mods/beta/plugin/b.lib", "beta", "game/mods/beta", "b.lib");   // no export: nothing happens
    CHECK(!ui_reg_notice_take(&note));

    // the game ends: on_close, then nothing is left and nothing more is taken
    int closed = 0;
    ui->on_close(ui->ctx, closed_cb, &closed);
    ui_ext_host_end();
    ui_ext_host_end();
    page.id = "late";
    CHECK(closed == 1 && ui_reg_list(MKW_UI_PAGE, UI_OWNER_ANY, NULL, out, 8) == 0 && !ui->page(ui->ctx, &page) && !mkw_ui_get(&api));
    CHECK(!locks);
    return 0;
}

// ---- the start screen's load point
static int test_launcher(void) {
    UiReg out[8];
    UiNotice note;
    mods_list = "alpha, beta ,liar,../evil";
    ui_ext_launcher_start("profile");
    CHECK(opened_a == 1 && inits_a == 1 && opened_liar == 1);   // loaded: their files name the export
    CHECK(opened_b == 0 && opened_g == 0);                      // not loaded: no UI in the file; not enabled
    CHECK(ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 1 && !strcmp(out[0].id, "friends") && out[0].badge == 3);
    CHECK(api_a && !strcmp(api_a->mod_dir, "game/mods/alpha") && !strcmp(api_a->profile_name, "Tester"));
    char v[8];
    CHECK(api_a->setting_set(api_a->ctx, "k", "v") && !strcmp(set_dir, "profile/players/2") &&   // the next start's player
          api_a->setting_get(api_a->ctx, "k", v, sizeof v));
    CHECK(api_a->texture_create(api_a->ctx, 2, 2, NULL, 8, 0) == 0);   // no texture service set by the host yet
    CHECK(ui_ext_api("alpha", "game/mods/alpha", "a.lib", "ui", 1) == NULL);   // the game's entry, not this process's

    ui_ext_launcher_sync();   // nothing changed: nothing loads or starts twice
    CHECK(opened_a == 1 && inits_a == 1 && opened_liar == 1 && opened_b == 0);

    mods_list = "beta";       // the player turns alpha off on the Mods page
    ui_ext_launcher_sync();
    MkwUiHomeItem h = {.size = sizeof h, .kind = MKW_UI_HOME_CARD, .id = "late", .title = "Late"};
    CHECK(closes_a == 1 && ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 0 && !api_a->home_item(api_a->ctx, &h));
    mods_list = "beta,alpha,gamma";   // and on again, with gamma: started again, the library not loaded twice
    ui_ext_launcher_sync();
    CHECK(inits_a == 2 && opened_a == 1 && opened_g == 1 && ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 1);

    mods_list = "beta,alpha,no";      // an init that declines: said once, not asked again
    ui_ext_launcher_sync();
    CHECK(ui_reg_notice_take(&note) && note.kind == UI_NOTICE_DECLINED && !ui_reg_notice_take(&note));
    ui_ext_launcher_sync();
    CHECK(!ui_reg_notice_take(&note));
#ifdef T_REAL_GUARD
    mods_list = "beta,alpha,crash";   // an init that faults: this process goes on, alpha's item stays
    ui_ext_launcher_sync();
    CHECK(opened_crash == 1 && ui_reg_notice_take(&note) && note.kind == UI_NOTICE_DECLINED && has(note.detail, "mkw_ui_init") &&
          !strcmp(note.mod, "crash"));
    ui_ext_launcher_sync();
    CHECK(opened_crash == 1 && !ui_reg_notice_take(&note));
    CHECK(ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 1);
#endif
    ui_ext_host_end();   // Play or Quit
    CHECK(closes_a == 2 && ui_reg_list(MKW_UI_HOME_ITEM, UI_OWNER_ANY, NULL, out, 8) == 0 && !api_a->home_item(api_a->ctx, &h));
    ui_ext_launcher_sync();
    CHECK(inits_a == 2 && !locks);
    return 0;
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
#ifdef T_REAL_GUARD
    // As the start screen's process: the crash handler installed (main.c run_launcher), mem_init never called.
    plat_crash_hook(crash_report);
#endif
    if (test_registrations() || test_build() || test_canvas()) return 1;
#ifdef T_REAL_GUARD
    if (test_faults()) return 1;
#endif
    if (!strcmp(argv[1], "game") ? test_game() : !strcmp(argv[1], "launcher") ? test_launcher() : 2) return 1;
    puts("ok");
    return 0;
}
