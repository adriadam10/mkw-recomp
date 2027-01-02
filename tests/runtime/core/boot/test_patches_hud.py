"""The HUD and the menus' chrome at the screen edges (patches.c, MKW_HUD_POSITION=edges): layout signatures, anchors
scoped by layout, offsets and gating, without a game. The real host_pane_matrix of patches.c is compiled against
authored pane trees (1.8.0's layout and pane names, parents and positions only). Also each player's race HUD at the
sides of their view in a split screen (MKW_HUD_SPLIT_EDGES)."""

import re
import subprocess
import sys

import buildcache
import pytest

from test_patches_aspect import LIBM, ROOT

sys.path.insert(0, str(ROOT / "recomp"))
import hud_layouts  # noqa: E402

HARNESS = r"""
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include "cpu/cpu.h"
static float aspect_scale;
static unsigned char panes[12][0x100], context[16], view[0x60];
static const char *then_rect;   // the view of the last builds (env THEN_RECT)
static int ui_viewport_rect(uint64_t info, float rect[4]) {
    (void)info; rect[0] = rect[1] = 0; rect[2] = 1280; rect[3] = 720;
    const char *r = then_rect ? then_rect : getenv("VIEW_RECT");
    return r && sscanf(r, "%f,%f,%f,%f", rect, rect + 1, rect + 2, rect + 3) == 4;
}
static float *track_uv;   // the corners of a picture of TRACK
static int pane_readable(uint64_t p, uint64_t n) {
    if (track_uv && p == (uint64_t)(uintptr_t)track_uv) return n <= 32;
    unsigned char *bases[] = {(unsigned char *)panes, context, view};
    size_t sizes[] = {sizeof panes, sizeof context, sizeof view};
    for (int i = 0; i < 3; i++) {
        uint64_t base = (uint64_t)(uintptr_t)bases[i];
        if (p >= base && p - base <= sizes[i] && n <= sizes[i] - (p - base)) return 1;
    }
    return 0;
}
static volatile uint64_t split_at;
static int plat_xchg32(volatile int32_t *p, int v) { int was = *p; *p = v; return was; }
static int in_race = 1;
static int race_scene_on(void) { return in_race && !(getenv("HUD_NOT_IN_RACE") && *getenv("HUD_NOT_IN_RACE")); }
static int race_scene_course(void) { return race_scene_on(); }
static uint64_t rt_main_addr(uint64_t offset) { return 0x7000000000ull + offset; }
static void rt_log(const char *fmt, ...) { if (getenv("HUD_LOG")) { va_list ap; va_start(ap, fmt); vfprintf(stderr, fmt, ap); va_end(ap); fputc(10, stderr); } }
static const char *cfg_get(const char *key) { (void)key; return getenv("HUD_LOG") ? "4" : NULL; }
static const char *cfg_value(const char *key) { (void)key; return getenv("HUD_POSITION") ? getenv("HUD_POSITION") : "edges"; }
static int cfg_bool(const char *key) { return !strcmp(key, "MKW_HUD_SPLIT_EDGES") && getenv("HUD_SPLIT") != NULL; }
static struct { uint64_t pane_matrix_fn; } version = {0x17f89f0};
#define rt_version() (&version)
static uint64_t frame_step_ticks(void) { return 100; }
enum { HUD_CLASS_HUD, HUD_CLASS_HUD_AUTO, HUD_CLASS_MENU, HUD_CLASS_PART, HUD_CLASS_WORLD, HUD_CLASS_CONTENT,
       HUD_CLASS_FULLSCREEN, HUD_CLASS_SPLIT };
static const char *const hud_class_names[] = {"hud", "hud-auto", "menu", "part", "world", "content", "fullscreen",
                                              "split"};
typedef struct { uint64_t sig; const char *name; int cls; } HudLayout;
static HudLayout hud_layouts[2];   // the fixture's layout (from argv) and one that never matches
// The guest builder: global = parent's global composed with the pane's translation and x/y scale (no rotation), as
// main+0x17f89f0 does for these panes.
static uint64_t rt_call(Cpu *c, uint64_t fn, int n, ...) {
    va_list ap; va_start(ap, n); uint64_t pane = va_arg(ap, uint64_t); va_end(ap);
    if (fn != rt_main_addr(0x17f89f0)) exit(9);
    float *g = (float *)(uintptr_t)(pane + 0x70), *t = (float *)(uintptr_t)(pane + 0x30);
    uint64_t parent = *(uint64_t *)(uintptr_t)(pane + 0x18);
    float pg[12] = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0};
    if (parent) memcpy(pg, (const void *)(uintptr_t)(parent + 0x70), sizeof pg);
    memset(g, 0, 48); g[10] = 1;
    g[0] = pg[0] * t[6]; g[1] = pg[1] * t[7]; g[4] = pg[4] * t[6]; g[5] = pg[5] * t[7];
    g[3] = pg[3] + pg[0] * t[0] + pg[1] * t[1]; g[7] = pg[7] + pg[4] * t[0] + pg[5] * t[1];
    c->x[0] = 0; return 0;
}
// Panes with nn::ui2d's links: parent at +0x18, child list head at +0x20 (first, last), own node at +0x08
static uint64_t P(int i) { return (uint64_t)(uintptr_t)panes[i]; }
static void make(int i, const char *name, int parent, float tx, float ty, float w, float h) {
    memset(panes[i], 0, sizeof panes[i]);
    snprintf((char *)panes[i] + 0xb0, 24, "%s", name);
    panes[i][0x58] = 1;                                 // visible
    uint64_t *self = (uint64_t *)panes[i];
    self[1] = self[2] = P(i) + 8;                       // own node, unlinked
    self[4] = self[5] = P(i) + 0x20;                    // empty child list
    if (parent >= 0) {
        uint64_t *par = (uint64_t *)panes[parent], node = P(i) + 8, head = P(parent) + 0x20;
        self[3] = P(parent);
        uint64_t last = par[5];                         // append: last->next = node, node->next = head
        *(uint64_t *)(uintptr_t)last = node;
        self[1] = head, self[2] = last, par[5] = node;
    }
    float *t = (float *)(panes[i] + 0x30); t[0] = tx; t[1] = ty; t[6] = t[7] = 1;
    float *s = (float *)(panes[i] + 0x50); s[0] = w; s[1] = h;
}
"""


@pytest.fixture(scope="module")
def hud(tmp_path_factory):
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    section = source[source.index("#define UI_LEFT_REST") : source.index("static void host_ui_proj(Cpu *c)")]
    code = HARNESS + section
    code += r"""
static void build(int i) { Cpu c = {0}; c.x[0] = P(i); if (then_rect || getenv("VIEW_RECT")) c.x[1] = (uint64_t)(uintptr_t)context; host_pane_matrix(&c); }
static float *G(int i) { return (float *)(panes[i] + 0x70); }
int main(int argc, char **argv) {
    if (!strcmp(argv[1], "take")) {
        ui_movie_drawn = 1;
        int first = ui_movie_take();
        printf("%d %d\n", first, ui_movie_take()); return 0;
    }
    if (!strcmp(argv[1], "sig")) {   // sig: the fixture "root > a > b > c" and "root > a > d" (twice)
        make(0, "RootPane", -1, 0, 0, 1920, 1080); make(1, "N_All_00", 0, 0, 0, 30, 40);
        make(2, "L_Part_00", 1, 0, 0, 30, 40); make(3, "N_PartTop_00", 2, 0, 0, 30, 40);
        make(4, "P_Deep_00", 3, 0, 0, 30, 40); make(5, "P_Pic_00", 1, 0, 0, 30, 40);
        make(6, "P_Pic_00", 1, 0, 0, 30, 40);   // a clone the game adds at run time: counted once
        printf("%016llx\n", (unsigned long long)hud_layout_sig(P(0))); return 0;
    }
    // LAYOUT CLASS SIG SCALE SPLIT then a tree spec: pane parent-index tx ty w h ...
    hud_layouts[0].name = argv[1]; hud_layouts[0].cls = atoi(argv[2]); hud_layouts[0].sig = strtoull(argv[3], 0, 16);
    hud_layouts[1].name = "Other"; hud_layouts[1].cls = HUD_CLASS_HUD; hud_layouts[1].sig = 1;
    *(uint64_t *)(context + 8) = (uint64_t)(uintptr_t)(view + 0x50);
    aspect_scale = strtof(argv[4], 0);
    if (atoi(argv[5])) split_at = 95;
    if (getenv("MOVIE_AT")) movie_drawn_at = strtoull(getenv("MOVIE_AT"), 0, 10);
    int n = 0;
    // env REUSED=first|last: the panes' memory held another menu before, or holds another one after: the same tree
    // with one more pane, so of another signature
    const char *reused = getenv("REUSED");
    for (int menu = reused ? 0 : 1; menu < 2; menu++) {
        n = 0;
        for (int a = 6; a + 5 < argc; a += 6, n++)
            make(n, argv[a], atoi(argv[a + 1]), strtof(argv[a + 2], 0), strtof(argv[a + 3], 0), strtof(argv[a + 4], 0),
                 strtof(argv[a + 5], 0));
        if (reused && menu == !strcmp(reused, "last")) make(n, "N_Another_00", 0, 0, 0, 30, 40);
        for (int k = 0; k < 2; k++) for (int i = 0; i < n; i++) build(i);   // twice: no double move
    }
    // env ROOT_FLAGS=0,1..: the first layout's root made hidden or visible, and the second layout's panes built again,
    // once for each
    for (const char *f = getenv("ROOT_FLAGS"); f && *f; f += f[1] ? 2 : 1) {
        panes[0][0x58] = *f == '1';
        for (int i = 3; i < n; i++) build(i);
    }
    if (getenv("THEN_RECT")) {   // the same panes built again for another view; then whether each is drawn wide
        then_rect = getenv("THEN_RECT");
        for (int i = 0; i < n; i++) build(i);
        for (int i = 0; i < n; i++) printf("%d %.3f %.4f\n", ui_mask_mark(P(i), 0), G(i)[3], G(i)[0]);
        return 0;
    }
    if (getenv("TRACK")) {   // the last pane with its picture's corners: at SCALE, built again, then at the scales of TRACK
        static float uv[8]; static const float right[8] = {0, 0, 1, 0, 0, 1, 1, 1}, left[8] = {1, 0, 0, 0, 1, 1, 0, 1};
        memcpy(uv, getenv("MIRRORED") ? left : right, sizeof uv);
        int corner; float value;   // one corner's number as no layout has it
        if (getenv("CORNER") && sscanf(getenv("CORNER"), "%d,%f", &corner, &value) == 2) uv[corner] = value;
        int pair; if (getenv("PAIR") && sscanf(getenv("PAIR"), "%d,%f", &pair, &value) == 2) uv[pair] = uv[pair + 4] = value;
        *(uint16_t *)(panes[n - 1] + 0xf0) = getenv("NO_CORNERS") ? 0 : 0x0101;
        *(uint64_t *)(panes[n - 1] + 0xf8) = (uint64_t)(uintptr_t)uv;
        track_uv = uv;
        for (const char *t = getenv("TRACK"); t; t = strchr(t, ',') ? strchr(t, ',') + 1 : NULL) {
            aspect_scale = strtof(t, 0);
            for (int i = 0; i < n; i++) build(i);
            printf("%.4f %.4f %.4f %.4f %.4f %.4f\n", G(n - 1)[3], G(n - 1)[0], uv[0], uv[2], uv[4], uv[6]);
        }
        return 0;
    }
    if (getenv("ROW_QUERY")) {   // which pane is the rally select's row
        int row = -1;
        for (int i = 0; i < n; i++) if (P(i) == ui_rally_row) row = i;
        printf("%d\n", row); return 0;
    }
    if (getenv("MOVIE_QUERY")) {   // the last pane; "reused": its layout was another one's when the root was first seen
        Cpu c = {0}; c.x[23] = P(n - 1) + 0x70; c.x[22] = P(n - 1) + 0x50;
        int depth, before = ui_movie_pane(&c);
        if (!strcmp(getenv("MOVIE_QUERY"), "reused")) {
            hud_layout_of(P(n - 1), &depth);
            make(n, "N_New_00", 0, 0, 0, 30, 40);   // one pane more: another signature, the same root and names
        }
        printf("%d %d\n", before, ui_movie_pane(&c)); return 0;
    }
    if (getenv("MAP_QUERY")) {
        Cpu c = {0}; c.x[23] = P(n - 2) + 0x70; c.x[22] = P(n - 2) + 0x50;
        if (getenv("BAD_PANE")) c.x[22]++;
        printf("%d\n", ui_map_content(&c)); return 0;
    }
    for (int i = 0; i < n; i++) printf("%.3f %.3f %.4f\n", G(i)[3], G(i)[7], G(i)[getenv("DOWN") ? 5 : 0]);
}
"""
    out = tmp_path_factory.mktemp("hud")
    (out / "t.c").write_text(code)
    buildcache.build(["clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-Wno-unused-function", "-I" + str(ROOT / "runtime"),
         "-D_CRT_SECURE_NO_WARNINGS", "-I" + str(ROOT / "runtime/cpu"), str(out / "t.c"), *LIBM], out / "t.exe")  # fmt: skip
    return out / "t.exe"


CLASS = {c: i for i, c in enumerate(hud_layouts.CLASS_SET)}


def tree_sig(tree):
    """The signature recomp/hud_layouts.py gives a tree spec [(name, parent index, tx, ty, w, h), ...] (root first)."""
    text = "== L %dx%d\n" % (int(tree[0][4]), int(tree[0][5]))
    depth = {0: 0}
    for i, (name, parent, *_rest) in enumerate(tree):
        if i and parent < 0:
            break  # a second root (another layout, as the map icons' own)
        if i:
            depth[i] = depth[parent] + 1
        text += "  " * depth[i] + f"pan {name} <x>\n"
    return f"{hud_layouts.signature(hud_layouts.parse_tree(text), 'L'):016x}"


def run(hud, layout, tree, scale, cls="hud", split=0, register=True):
    sig = tree_sig(tree) if register else "2"
    args = [str(hud), layout, str(CLASS[cls]), sig, str(scale), str(split)]
    for name, parent, tx, ty, w, h in tree:
        args += [name, str(parent), str(tx), str(ty), str(w), str(h)]
    out = subprocess.check_output(args, text=True)
    return [tuple(map(float, line.split())) for line in out.splitlines()]


def anchor_depths():
    source = (ROOT / "runtime/core/boot/patches.c").read_text()
    block = source[
        source.index("static const HudAnchor hud_anchors[] = {") : source.index("// The canvas offset of an anchor")
    ]
    return {(m[0], m[1], m[2]): int(m[3]) for m in re.findall(r'\{"(\w+)", "(\w+)", "(\w+)", (\d+),', block)}


DEPTHS = anchor_depths()


def simple(pane, parent, tx, ty, w=100, h=100, layout=None, depth=None):
    """root > (fillers) > parent > pane (tx, ty) > T_Num_00 at (10, 5): the digits of a frame. The pane is at its
    anchor's depth in the layout (2 when it has none), so the 3rd and 4th rows are always the pane and its child."""
    depth = depth or DEPTHS.get((layout, pane, parent), 2)
    tree = [("RootPane", -1, 0, 0, 1920, 1080)]
    for k in range(depth - 2):
        tree.append((f"N_Fill_{k:02}", len(tree) - 1, 0, 0, 30, 40))
    tree.append((parent, len(tree) - 1, 0, 0, 30, 40))
    tree += [(pane, len(tree) - 1, tx, ty, w, h), ("T_Num_00", len(tree), 10, 5, 10, 10)]
    return tree


TALL = (2448 / 1848) / (16 / 9)
DY = 540 * (1 / TALL - 1)  # 184.7 at the Fold's shape
W21 = (2560 / 1080) / (16 / 9)
W32 = (5120 / 1440) / (16 / 9)


def test_runtime_signature_matches_the_generator(hud):
    got = subprocess.check_output([str(hud), "sig"], text=True).strip()
    text = (
        "== L 1920x1080\npan RootPane <->\n  pan N_All_00 <RootPane>\n    pan L_Part_00 <N_All_00>\n"
        "      pan N_PartTop_00 <L_Part_00>\n        pan P_Deep_00 <N_PartTop_00>\n    pan P_Pic_00 <N_All_00>\n"
    )
    want = hud_layouts.signature(hud_layouts.parse_tree(text), "L")
    assert int(got, 16) == want
    deep = (
        "== L 1920x1080\npan RootPane <->\n  pan N_All_00 <RootPane>\n    pan L_Part_00 <N_All_00>\n"
        "      pan N_PartTop_00 <L_Part_00>\n    pan P_Pic_00 <N_All_00>\n"
    )
    assert want == hud_layouts.signature(hud_layouts.parse_tree(deep), "L")  # depth 4 is not part of it


def test_generator_expands_part_panes_into_their_part_layouts_top_panes():
    text = (
        "== Host 1920x1080\npan RootPane <->\n  pan N_All_00 <RootPane>\n    prt L_X_00 <N_All_00> part=Part\n"
        "== Part 1920x1080\npan RootPane <->\n  pan N_PartTop_00 <RootPane>\n"
    )
    flat = (
        "== L 1920x1080\npan RootPane <->\n  pan N_All_00 <RootPane>\n    pan L_X_00 <N_All_00>\n"
        "      pan N_PartTop_00 <L_X_00>\n"
    )
    t = hud_layouts.parse_tree(text)
    assert hud_layouts.signature(t, "Host") == hud_layouts.signature(hud_layouts.parse_tree(flat), "L")


@pytest.mark.parametrize(
    "layout,pane,parent,tx,ty,ex,ey",
    [
        ("RaceInfo_1", "L_ItemSlot_00", "N_Root", -753, 400, 0, DY),
        ("RaceInfo_1", "N_Pers_00", "N_Root", -880, -489, 0, -DY),
        ("RaceInfo_1", "L_Rank_00", "N_Root", 778, -425, 0, -DY),
        ("RaceInfo_1", "L_Rank_00", "N_Root", 778, -358, 0, -DY),  # the other end of RaceInfo_1_Mode's animation
        ("RaceInfo_1", "L_Timer_00", "N_TimeAttack_00", 880, 460, 0, DY),
        ("RaceInfo_1", "L_ItemWarning_00", "N_Root", 0, -500, 0, -DY),
        ("RaceInfo_1", "L_Hit_00", "N_Root", -780, 160, 0, 0),
        ("NowLoading_04", "P_Header_00", "N_Frame_00", 0, 490, 0, DY),
        ("NowLoading_04", "P_Footer_00", "N_Frame_00", 0, -490, 0, -DY),
        ("CharacterSelectBG_00", "P_Base_00", "N_Screen_00", 0, -472, 0, -DY),
        ("CharaSelect_00", "A_alignment_00", "N_Ready_01", 905, -512, 0, -DY),
        ("CharaSelect_00", "A_alignment_00", "N_Ready_01", 438, -254, 0, 0),  # its other state, in the middle
        ("Mission_00", "L_Timer_00", "N_All_00", 731, 436.1, 0, DY),
        ("PassedNum_00", "N_InOut_00", "N_Pos_00", 950, 452, 0, DY),
        ("TimerBattleMode_00", "N_Pos_00", "N_All_00", 805, 460, 0, DY),
        ("PauseMenu_00", "L_SongForward_00", "N_All_00", 636, 476, 0, DY),
        ("MenuSurvivalSelect_00", "N_Title_00", "N_All_00", -960, 475, 0, DY),
        ("TelopFooter_01", "P_Base_00", "N_State_00", 0, -490, 0, -DY),
        ("TelopFooter_01", "P_Base_00", "N_State_00", 0, 10, 0, 0),  # its State animation's other end: the centre
    ],
)
def test_tall_moves_anchored_panes_to_their_edge_and_children_follow(hud, layout, pane, parent, tx, ty, ex, ey):
    (gx, gy, sx), (cx, cy, _) = run(hud, layout, simple(pane, parent, tx, ty, layout=layout), TALL)[-2:]
    assert (gx, gy) == pytest.approx((tx + ex, ty + ey), abs=0.01)
    assert (cx, cy) == pytest.approx((gx + 10, gy + 5), abs=0.01)  # the digits stay with their frame
    assert sx == 1  # nothing widened on a taller output


@pytest.mark.parametrize("scale", [W21, W32])
@pytest.mark.parametrize(
    "layout,pane,parent,tx,ty,ax",
    [("RaceInfo_1", "L_ItemSlot_00", "N_Root", -753, 400, -1), ("RaceInfo_1", "L_Rank_00", "N_Root", 778, -425, 1),
     ("RaceInfo_1", "L_ItemWarning_00", "N_Root", 0, -500, 0),
     ("CharaSelect_00", "A_alignment_00", "N_Ready_00", 200, -512, 0),  # in the middle third: not pushed sideways
     ("Watching_00", "N_Live_00", "N_InOut_00", -891, 452, -1), ("TitleLauncher_00", "N_Load_00", "N_All_00", 880, -468, 1)],
)  # fmt: skip
def test_wide_moves_x_only(hud, scale, layout, pane, parent, tx, ty, ax):
    gx, gy, sx = run(hud, layout, simple(pane, parent, tx, ty, layout=layout), scale)[-2]
    assert (gx, gy) == pytest.approx((tx + ax * 960 * (scale - 1), ty), abs=0.05)
    assert sx == 1


@pytest.mark.parametrize("scale", [W21, W32])
def test_wide_bands_span_the_picture_and_stay_on_their_row(hud, scale):
    tree = simple("P_Footer_00", "N_Frame_00", 0, -490, 1920, 100, layout="NowLoading_04")
    gx, gy, sx = run(hud, "NowLoading_04", tree, scale)[-2]
    assert (gx, gy, sx) == pytest.approx((0, -490, scale), abs=1e-3)


@pytest.mark.parametrize("scale", [W21, W32, TALL])
def test_a_widened_headers_title_keeps_its_width_and_place(hud, scale):
    tree = [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), ("P_Header_00", 1, 0, 445, 1920, 192),
            ("T_Text_00", 2, 30, 23, 1100, 80)]  # fmt: skip
    (_, _, _), (_, _, _), (hx, hy, hs), (tx, ty, ts) = run(hud, "FaceSelect_00", tree, scale)
    dy = DY if scale < 1 else 0
    assert (hx, hy, hs) == pytest.approx((0, 445 + dy, max(scale, 1)), abs=1e-3)
    assert (tx, ty, ts) == pytest.approx((30, 468 + dy, 1), abs=1e-3)  # on the band, not stretched


@pytest.mark.parametrize(
    "layout,pane,parent,y",
    [
        ("CharacterSelectBG_00", "P_Base_00", "N_Screen_00", -472),
        ("CharaSelect_00", "P_Base_02", "N_Base_00", -490),
        ("MachineSelect_00", "P_Base_02", "N_Base_00", -490),
        ("NowLoading_04", "P_Header_00", "N_Frame_00", 490),
        ("TelopFooter_01", "P_Base_02", "N_State_01", -500),
    ],
)
def test_the_menus_bands_span_a_wide_picture_with_the_hud_in_the_middle_too(hud, monkeypatch, layout, pane, parent, y):
    monkeypatch.setenv("HUD_POSITION", "16:9")
    tree = simple(pane, parent, 0, y, 1920, 100, layout=layout)
    band, text = run(hud, layout, tree, W21, "menu")[-2:]
    assert band == pytest.approx((0, y, W21), abs=1e-3) and text == pytest.approx((10, y + 5, 1), abs=1e-3)
    band, text = run(hud, layout, tree, TALL, "menu")[-2:]  # taller: they keep their place, in the middle 16:9
    assert band == pytest.approx((0, y, 1), abs=1e-3) and text == pytest.approx((10, y + 5, 1), abs=1e-3)
    assert run(hud, "Dialog_00", tree, W21, "menu")[-2] == pytest.approx((0, y, 1), abs=1e-3)  # another layout's
    monkeypatch.setenv("VIEW_RECT", "0,0,640,720")  # a player's half
    assert run(hud, layout, tree, W21, "menu")[-2] == pytest.approx((0, y, 1), abs=1e-3)


def cup_tree():
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_CameraArea_00", 0, 500, 119, 650, 650),
            ("N_All_00", 0, 0, 0, 30, 40), ("L_Ticket_00", 2, -427, 75, 1549, 1087.2),
            ("N_Btn_00", 2, 0, 0, 30, 40), ("P_Base_00", 4, 0, -455, 1920, 201), ("N_Cup_00", 4, 0, -390, 30, 40),
            ("L_Cup_00", 6, -742, -5, 413.4, 415.4)]  # fmt: skip


@pytest.mark.parametrize("scale", [TALL, W21, W32])
def test_cup_select_band_docks_to_the_bottom_as_one_group_and_its_base_spans(hud, scale):
    camera, _, ticket, btn, base, cup_row, cup = run(hud, "MenuCupSelect_00", cup_tree(), scale, "menu")[1:]
    dy = -DY if scale < 1 else 0
    assert btn[:2] == pytest.approx((0, dy), abs=1e-3)
    assert base == pytest.approx((0, -455 + dy, max(scale, 1)), abs=1e-3)  # the band, as wide as the picture
    assert cup_row[:2] == pytest.approx((0, -390 + dy), abs=1e-3) and cup == pytest.approx(
        (-742, -395 + dy, 1), abs=1e-3
    )
    assert camera[:2] == pytest.approx((500, 119)) and ticket[:2] == pytest.approx((-427, 75))  # these stay
    if scale < 1:
        assert -455 + dy - 201 / 2 <= -540 / TALL  # nothing of the backdrop shows below the band


def backdrop_tree(name="P_BG_00", shade_parent=1):
    """The cup select's backdrops: its left shade (row 2), the course box in the ticket (6) and the cups' band (8)."""
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40),
            (name, shade_parent, -422, 0, 1080, 1080), ("L_Ticket_00", 1, -427, 75, 1549, 1087.2),
            ("N_All_00", 3, 0, 0, 30, 40), ("N_Open_01", 4, 0, 23, 30, 40), ("P_Base_00", 5, 43, 18, 1230, 841),
            ("N_Btn_00", 1, 0, 0, 30, 40), ("P_Base_00", 7, 0, -455, 1920, 201)]  # fmt: skip


SHADE, BOX, BAND = 2, 6, 8


# #718: on a wider picture each of them ended at the 16:9 picture's edge, in a hard line down the screen
@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32, 3])
def test_cup_select_backdrops_reach_the_screen_edges(hud, monkeypatch, scale, position):
    monkeypatch.setenv("HUD_POSITION", position)
    rows = run(hud, "MenuCupSelect_00", backdrop_tree(), scale, "menu")
    for row, width, inner in ((SHADE, 1080, -422 + 540), (BOX, 1230, -384 + 615)):
        x, _, gx = rows[row]
        # drawn with the widened projection (ui_mask_mark): a canvas unit shows as scale units of the fitted canvas
        left, right = ((x + side * gx * width / 2) * scale for side in (-1, 1))
        assert left == pytest.approx(-960 * scale, abs=0.3) and right == pytest.approx(inner, abs=0.3)
        assert gx * width < 1920 * 0.98  # not a pane over the whole canvas (ui_full_screen), widened again
    assert rows[BAND] == pytest.approx((0, -455, scale), abs=1e-3)  # the fitted projection: its ends at +-960 scale


@pytest.mark.parametrize(
    "scale,layout,env",
    [
        (1, "MenuCupSelect_00", {}),  # 16:9
        (TALL, "MenuCupSelect_00", {}),  # taller: ui_tall_backdrop's case
        (W32, "Dialog_00", {}),  # another layout with the same names
        (W32, "MenuCupSelect_00", {"VIEW_RECT": "0,0,640,720"}),  # a player's half
    ],
)
def test_other_layouts_and_views_keep_their_backdrops(hud, monkeypatch, scale, layout, env):
    for key, value in {"HUD_POSITION": "16:9", **env}.items():
        monkeypatch.setenv(key, value)
    rows = run(hud, layout, backdrop_tree(), scale, "menu")
    assert rows[SHADE] == pytest.approx((-422, 0, 1)) and rows[BOX] == pytest.approx((-384, 116, 1))
    assert rows[BAND] == pytest.approx((0, -455, 1))


# The game frees a menu's panes and builds the next menu's at the same addresses: what was known of the first (its
# layout by its root, the panes drawn wide) must not be taken for the second
@pytest.mark.parametrize("position", ["16:9", "edges"])
def test_the_cup_select_at_another_menus_addresses_gets_its_backdrops(hud, monkeypatch, position):
    monkeypatch.setenv("HUD_POSITION", position)
    want = run(hud, "MenuCupSelect_00", backdrop_tree(), W32, "menu")
    monkeypatch.setenv("REUSED", "first")
    assert run(hud, "MenuCupSelect_00", backdrop_tree(), W32, "menu") == want and want[BAND][2] == W32


@pytest.mark.parametrize("position", ["16:9", "edges"])
def test_another_menu_at_the_cup_selects_addresses_keeps_its_panes(hud, monkeypatch, position):
    monkeypatch.setenv("HUD_POSITION", position)
    monkeypatch.setenv("REUSED", "last")
    rows = run(hud, "MenuCupSelect_00", backdrop_tree(), W32, "menu")
    assert rows[SHADE] == pytest.approx((-422, 0, 1)) and rows[BOX] == pytest.approx((-384, 116, 1))
    assert rows[BAND] == pytest.approx((0, -455, 1))


@pytest.mark.parametrize("rect,wide", [("0,0,1280,720", 1), ("0,0,640,720", 0)])
def test_a_backdrop_built_again_for_a_players_half_is_no_longer_drawn_wide(hud, monkeypatch, rect, wide):
    monkeypatch.setenv("HUD_POSITION", "16:9")
    monkeypatch.setenv("THEN_RECT", rect)
    rows = run(hud, "MenuCupSelect_00", backdrop_tree(), W32, "menu")
    assert [rows[i][0] for i in (SHADE, BOX, BAND)] == [wide, wide, 0]
    assert (rows[SHADE][1:] == pytest.approx((-422, 1))) == (not wide)


@pytest.mark.parametrize("tree", [backdrop_tree(shade_parent=0), backdrop_tree(name="P_BG_01")])  # depth, name
def test_other_panes_of_the_cup_select_are_not_taken_for_its_shade(hud, monkeypatch, tree):
    monkeypatch.setenv("HUD_POSITION", "16:9")
    assert run(hud, "MenuCupSelect_00", tree, W32, "menu")[SHADE] == pytest.approx((-422, 0, 1))


def rally_tree(back="P_CmnBG_00", row_parent="N_Cup_00"):
    """The Knockout Tour's rally select: the shaded copy behind it (row 2) and its row of rallies' scissor (5)."""
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), (back, 1, 0, 45, 1920, 990),
            ("N_Btn_00", 1, 0, 0, 30, 40), (row_parent, 3, 0, -420, 30, 40), ("S_scissor_00", 4, 0, 3, 1920, 600),
            ("N_Page_00", 5, 0, 0, 30, 40)]  # fmt: skip


# #1093: the copy ended in a hard line at both sides of the 16:9 picture, and a rally showed past the row's end masks
@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("reused", [None, "first"])  # "first": built at another menu's addresses
@pytest.mark.parametrize("scale", [W21, W32])
def test_the_rally_selects_backdrop_spans_the_picture_and_its_row_is_known(hud, monkeypatch, scale, reused, position):
    monkeypatch.setenv("HUD_POSITION", position)
    if reused:
        monkeypatch.setenv("REUSED", reused)
    rows = run(hud, "MenuSurvivalSelect_00", rally_tree(), scale, "menu")
    assert rows[2] == pytest.approx((0, 45, scale), abs=1e-3)
    assert rows[5] == pytest.approx((0, -417, 1)) and rows[6] == pytest.approx((0, -417, 1))  # the rallies stay
    monkeypatch.setenv("ROW_QUERY", "1")
    assert run(hud, "MenuSurvivalSelect_00", rally_tree(), scale, "menu") == [(5,)]


def names_tree(places, root="N_Root", size=(1920, 1080), name="L_Name_00"):
    """The race HUD's names over karts: a part for each racer shown (rows 2, 4..), clones of one pane, its own below."""
    tree = [("RootPane", -1, 0, 0, *size), (root, 0, 0, 0, 30, 40)]
    for x, y in places:
        tree += [(name, 1, x, y, 1920, 1080), ("N_All_00", len(tree), 0, 60, 30, 40)]
    return tree


KARTS = [(-600, 100), (30, 220), (700, -40)]


# #1093: a name stood nearer the middle of the picture than its kart, which the wide camera puts further out
@pytest.mark.parametrize("split,layout,root,size", [(0, "RaceInfo_1", "N_Root", (1920, 1080)),
                                                    (1, "RaceInfo_2", "N_Root_00", (960, 1080)),
                                                    (1, "RaceInfo_4", "N_Root_00", (960, 540))])  # fmt: skip
@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32, TALL])
def test_the_names_over_karts_go_with_their_karts(hud, monkeypatch, scale, position, split, layout, root, size):
    monkeypatch.setenv("HUD_POSITION", position)
    rows = run(hud, layout, names_tree(KARTS, root, size), scale, "hud" if not split else "split", split=split)
    for i, (x, y) in enumerate(KARTS):
        want = (x * scale, y) if scale > 1 else (x, y / scale)
        assert rows[2 + 2 * i] == pytest.approx((*want, 1), abs=0.01)
        assert rows[3 + 2 * i] == pytest.approx((want[0], want[1] + 60, 1), abs=0.01)  # its own panes, moved once


@pytest.mark.parametrize("scale,layout,tree", [(1, "RaceInfo_1", names_tree(KARTS)),  # 16:9
                                               (W32, "DriverList_00", names_tree(KARTS)),  # a list's names
                                               (W32, "RaceInfo_1", names_tree(KARTS, name="L_Hit_01")),
                                               (W32, "RaceInfo_1", names_tree(KARTS, root="N_Other"))])  # fmt: skip
def test_other_names_stay(hud, monkeypatch, scale, layout, tree):
    monkeypatch.setenv("HUD_POSITION", "16:9")
    rows = run(hud, layout, tree, scale, "hud")
    assert rows[2::2] == [pytest.approx((x, y, 1)) for _, _, x, y, _, _ in tree[2::2]]


def view_text_tree(places, parent="N_All_00"):
    """The countdown's, FINISH's and the race texts' layout: a pane for each player (rows 2, 4..) with its part's below."""
    tree = [("RootPane", -1, 0, 0, 1920, 1080), (parent, 0, 0, 0, 30, 40)]
    for i, (x, y) in enumerate(places):
        tree += [(f"N_Count_{i:02}", 1, x, y, 30, 40), (f"L_Count_{i:02}", len(tree), 0, 60, 1937, 732)]
    return tree


HALVES, QUARTERS = [(-480, 0), (480, 0)], [(-480, 240), (480, 240), (-480, -300), (480, -300)]


# #1093: one layout over the whole picture, with each player's number on the middle of their view at 16:9 only
@pytest.mark.parametrize("layout", ["rc_View_00", "RaceFinish_00", "RaceText_00"])
@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("places", [HALVES, QUARTERS])
@pytest.mark.parametrize("scale", [W21, W32, TALL])
def test_each_players_countdown_is_in_the_middle_of_their_view(hud, monkeypatch, scale, places, position, layout):
    monkeypatch.setenv("HUD_POSITION", position)
    rows = run(hud, layout, view_text_tree(places), scale, "content", split=1)
    dx, dy = (480 * (scale - 1), 0) if scale > 1 else (0, 270 * (1 / scale - 1))
    for i, (x, y) in enumerate(places):
        want = (x + (dx if x > 0 else -dx), y + (0 if y == 0 else dy if y > 0 else -dy))
        assert rows[2 + 2 * i] == pytest.approx((*want, 1), abs=0.01)
        assert rows[3 + 2 * i] == pytest.approx((want[0], want[1] + 60, 1), abs=0.01)  # the number goes with it


@pytest.mark.parametrize(
    "scale,layout,tree,env",
    [
        (1, "MenuSurvivalSelect_00", rally_tree(), {}),  # 16:9
        (TALL, "MenuSurvivalSelect_00", rally_tree(), {}),
        (W32, "Dialog_00", rally_tree(), {}),  # another layout with the same names
        (W32, "MenuSurvivalSelect_00", rally_tree("P_CmnBG_01", "N_Cup_01"), {}),  # other panes of the layout
        (W32, "MenuSurvivalSelect_00", rally_tree(), {"VIEW_RECT": "0,0,640,720"}),  # a player's half
        (W32, "MenuSurvivalSelect_00", rally_tree(), {"REUSED": "last"}),  # another menu built at its addresses
    ],
)
def test_other_menus_and_views_have_no_rally_backdrop_or_row(hud, monkeypatch, scale, layout, tree, env):
    for key, value in {"HUD_POSITION": "16:9", **env}.items():
        monkeypatch.setenv(key, value)
    assert run(hud, layout, tree, scale, "menu")[2] == pytest.approx((0, 45, 1))
    monkeypatch.setenv("ROW_QUERY", "1")
    assert run(hud, layout, tree, scale, "menu") == [(-1,)]


@pytest.mark.parametrize(
    "scale,layout,tree,env",
    [
        (1, "rc_View_00", view_text_tree(HALVES), {}),  # 16:9
        (W32, "rc_View_00", view_text_tree([(0, 0)]), {}),  # one player's, in the middle
        (W32, "RaceFinish_00", view_text_tree([(-30, 0)]), {}),  # or a little off it
        (TALL, "RaceFinish_00", view_text_tree([(0, -30)]), {}),
        (W32, "Dialog_00", view_text_tree(HALVES), {}),  # another layout with the same names
        (W32, "rc_View_00", view_text_tree(HALVES, "N_Other_00"), {}),
        (W32, "rc_View_00", view_text_tree(HALVES), {"VIEW_RECT": "0,0,640,720"}),  # already in a player's view
    ],
)
def test_other_countdowns_stay(hud, monkeypatch, scale, layout, tree, env):
    for key, value in {"HUD_POSITION": "16:9", **env}.items():
        monkeypatch.setenv(key, value)
    rows = run(hud, layout, tree, scale, "content", split=1)
    assert rows[2::2] == [pytest.approx((x, y, 1)) for _, _, x, y, _, _ in tree[2::2]]


@pytest.mark.parametrize("scale", [W21, W32])
def test_a_widened_container_of_bands_stretches_its_bands_too(hud, scale):
    tree = [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), ("N_Btn_00", 1, 0, 0, 30, 40),
            ("N_Base_01", 2, 0, -455, 1920, 201), ("P_Band_00", 3, 0, 0, 1920, 201)]  # fmt: skip
    base, band = run(hud, "MenuSurvivalSelect_00", tree, scale, "menu")[3:]
    assert base == pytest.approx((0, -455, scale), abs=1e-3) and band == pytest.approx((0, -455, scale), abs=1e-3)


@pytest.mark.parametrize("cls", ["content", "part", "world", "split", "fullscreen"])
def test_an_anchor_moves_nothing_in_a_layout_of_another_class(hud, cls):
    for scale in (TALL, W21, W32):
        assert run(hud, "RaceInfo_1", simple("L_ItemSlot_00", "N_Root", -753, 400), scale, cls)[2][:2] == pytest.approx(
            (-753, 400)
        )


@pytest.mark.parametrize(
    "layout,pane,parent",
    [
        ("RaceInfo_1", "L_ItemSlot_00", "N_ChangeLayout_00"),
        ("RaceInfo_1", "L_Rewind_00", "N_Root"),
        ("MenuSurvivalSelect_00", "P_Cap_00", "N_Btn_00"),
        ("MenuCupSelect_00", "N_CameraArea_00", "RootPane"),
        ("Vote_00", "N_OverlapAre_01", "RootPane"),
        ("RaceInfo_2", "L_ItemSlot_00", "N_ChangeLayout_00"),
        ("MenuCourseSelect_00", "N_Cap_01", "N_CourseSelect_00"),
    ],  # fmt: skip
)
def test_split_screen_other_panes_masks_and_code_read_panes_stay(hud, layout, pane, parent):
    for scale in (TALL, W21, W32):
        assert run(hud, layout, simple(pane, parent, -753, 400), scale, "menu")[-2][:2] == pytest.approx([-753, 400])


def mask_tree(pane, tx, w=100, h=1080):
    """CharaSelect_00's capture masks: RootPane > N_Root_02 > P_Cap_0x (depth 2)."""
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_Root_02", 0, 0, 0, 30, 40), (pane, 1, tx, 0, w, h)]


@pytest.mark.parametrize("split,tx,w", [(0, -858.6, 100), (0, 29, 100), (1, -400, 80), (1, 400, 80)])
@pytest.mark.parametrize("scale", [W21, W32])
def test_masks_keep_the_games_matrix_on_a_wider_output(hud, scale, split, tx, w):
    # host_ui_proj alone places them, over the copy the game cut by this matrix (#561)
    tree = mask_tree("P_Cap_00" if tx < 0 else "P_Cap_01", tx, w, 710)
    assert run(hud, "CharaSelect_00", tree, scale, "menu", split=split)[2] == pytest.approx((tx, 0, 1))


@pytest.mark.parametrize("scale", [TALL, 1.0])
def test_masks_keep_their_matrix_on_a_taller_or_16x9_output(hud, scale):
    assert run(hud, "CharaSelect_00", mask_tree("P_Cap_00", -858.6), scale, "menu")[2] == pytest.approx((-858.6, 0, 1))


@pytest.mark.parametrize("scale", [W21, W32, TALL])
@pytest.mark.parametrize(
    "pane,parent,tx,ax", [("L_Key_02", "N_LeftKey_00", -902.7, -1), ("A_Align_00", "N_Key_00", 909.5, 1)]
)
def test_race_and_pause_prompts_keep_their_shape_in_their_corner(hud, scale, pane, parent, tx, ax):
    # KeyAssign_00 gets the fitted projection, which shows canvas x at x / (960 s) of the half width: moved to its side
    # it is in its corner, in its own shape (HUD_EDGE)
    (gx, gy, gs), (cx, cy, _) = run(hud, "KeyAssign_00", simple(pane, parent, tx, -500, layout="KeyAssign_00"), scale,
                                    "menu")[-2:]  # fmt: skip
    assert gs == 1 and (cx - gx, cy - gy) == pytest.approx((10, 5), abs=1e-3)  # its children move with it
    if scale > 1:
        assert (gx, gy) == pytest.approx((tx + ax * 960 * (scale - 1), -500), abs=1e-2)
        assert abs(gx) < 960 * scale  # on screen, in its corner
    else:
        assert (gx, gy) == pytest.approx((tx, -500 - 540 * (1 / scale - 1)), abs=1e-2)
        assert abs(gy) < 540 / scale


def test_an_unknown_layout_moves_nothing(hud):
    for scale in (TALL, W21):
        out = run(hud, "RaceInfo_1", simple("L_ItemSlot_00", "N_Root", -753, 400), scale, register=False)
        assert out[2][:2] == pytest.approx((-753, 400))


def test_the_same_names_in_another_layout_do_not_move(hud):
    # The 3a key-guide anchor (A_alignment_00 under N_Alll_00) belongs to Skip, not to a layout that happens to share it
    for scale in (TALL, W21):
        assert run(hud, "Other", simple("A_alignment_00", "N_Alll_00", 910, -500, depth=3), scale)[-2][
            :2
        ] == pytest.approx((910, -500))


@pytest.mark.parametrize("depth", [3, 7, 8])
def test_a_part_pane_with_an_anchors_names_at_another_depth_stays(hud, depth):
    # CupBtn_00 (the cup buttons inside MenuCupSelect_00) has its own N_Btn_00 under N_All_00, at depths 7 and 8
    for scale in (TALL, W21):
        tree = simple("N_Btn_00", "N_All_00", 0, -73, layout="MenuCupSelect_00", depth=depth)
        assert run(hud, "MenuCupSelect_00", tree, scale, "menu")[-2][:2] == pytest.approx((0, -73))


def test_a_split_screen_moves_nothing(hud):
    for scale in (TALL, W21):
        assert run(hud, "RaceInfo_1", simple("L_ItemSlot_00", "N_Root", -753, 400), scale, split=1)[2][
            :2
        ] == pytest.approx((-753, 400))


def test_16x9_offsets_nothing(hud):
    for layout, pane, parent in (
        ("RaceInfo_1", "L_ItemSlot_00", "N_Root"),
        ("NowLoading_04", "P_Footer_00", "N_Frame_00"),
    ):
        out = run(hud, layout, simple(pane, parent, -753, 400, layout=layout), 1.0)
        assert out[-2] == pytest.approx((-753, 400, 1)) and out[-1][:2] == pytest.approx((-743, 405))


def minimap_tree(map_x, map_y, icon_x, icon_y):
    # the map, then a racer's icon: a MapIcon_00 layout attached under a pane of another layout (its root has a parent)
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_InOut_00", 0, 0, 0, 30, 40), ("N_Mode_00", 1, 0, 0, 30, 40),
            ("N_SunLight_00", 2, 0, 0, 30, 40), ("P_Map_00", 3, map_x, map_y, 391.5, 316.7),
            ("L_Icon_00", -1, 0, 0, 30, 40), ("RootPane", 5, 0, 0, 1920, 1080), ("N_All_00", 6, icon_x, icon_y, 30, 40),
            ("N_All_01", 7, 0, 0, 30, 40)]  # fmt: skip


@pytest.mark.parametrize("scale", [TALL, W21, W32])
def test_minimap_goes_to_the_right_edge_at_its_share_of_the_height(hud, scale):
    out = run(hud, "MiniMap_01", minimap_tree(744.2, -63.7, 866.7, -38.1), scale)
    (mx, my, _), (ix, iy, _) = out[4], out[8]
    if scale < 1:
        assert (mx, my) == pytest.approx((744.2, -63.7 / TALL), abs=0.05)
    else:
        assert (mx, my) == pytest.approx((744.2 + 960 * (scale - 1), -63.7), abs=0.05)
    assert (ix - mx, iy - my) == pytest.approx((866.7 - 744.2, -38.1 + 63.7), abs=0.05)  # registered on the map


@pytest.mark.parametrize("in_race,icon_x,icon_y", [(0, 866.7, -38.1), (1, -500, 200)])
def test_map_icons_outside_a_race_or_the_minimap_stay(hud, monkeypatch, in_race, icon_x, icon_y):
    monkeypatch.setenv("HUD_NOT_IN_RACE", "1" if not in_race else "")
    out = run(hud, "MiniMap_01", minimap_tree(744.2, -63.7, icon_x, icon_y), W21)
    assert out[8][:2] == pytest.approx((icon_x, icon_y), abs=0.01)


def submonitor_tree(map_x, map_y, icon_x, icon_y):
    # free roam's round map (SubMonitor), then the player's icon from another layout, as in minimap_tree
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_InOut_00", 0, 0, 0, 30, 40),
            ("P_SubMonitor_00", 1, map_x, map_y, 300, 300),
            ("L_Icon_00", -1, 0, 0, 30, 40), ("RootPane", 3, 0, 0, 1920, 1080), ("N_All_00", 4, icon_x, icon_y, 30, 40),
            ("N_All_01", 5, 0, 0, 30, 40)]  # fmt: skip


@pytest.mark.parametrize("scale", [TALL, W21, W32])
def test_free_roam_round_map_goes_to_its_corner_with_its_icon_outside_a_race(hud, monkeypatch, scale):
    monkeypatch.setenv("HUD_NOT_IN_RACE", "1")
    out = run(hud, "SubMonitor", submonitor_tree(760, -390, 770, -380), scale)
    (mx, my, _), (ix, iy, _) = out[2], out[5]
    if scale < 1:
        assert (mx, my) == pytest.approx((760, -390 - 540 * (1 / scale - 1)), abs=0.05)
    else:
        assert (mx, my) == pytest.approx((760 + 960 * (scale - 1), -390), abs=0.05)
    assert (ix - mx, iy - my) == pytest.approx((10, 10), abs=0.05)  # the icon stays on the map


@pytest.mark.parametrize("scale", [TALL, W21, W32])
def test_free_roam_player_icon_placed_through_its_n_all_01_follows_the_round_map(hud, monkeypatch, scale):
    # free roam's player icon: N_All_00 at its layout's origin, N_All_01 at the map (v180p3c-probe1-w32-free)
    monkeypatch.setenv("HUD_NOT_IN_RACE", "1")
    tree = submonitor_tree(760, -390, 0, 0)
    tree[-1] = ("N_All_01", 5, 770, -380, 30, 40)
    out = run(hud, "SubMonitor", tree, scale)
    (mx, my, _), (ox, oy, _), (ix, iy, _) = out[2], out[5], out[6]
    assert (ox, oy) == pytest.approx((0, 0), abs=0.05)  # the icon layout's root stays
    assert (ix - mx, iy - my) == pytest.approx((10, 10), abs=0.05)  # moved once, with the map


@pytest.mark.parametrize("scale", [TALL, W21, W32])
@pytest.mark.parametrize("child", [0, 1])  # placed through N_All_00 (the world map's icons) or N_All_01 (the player's)
@pytest.mark.parametrize("flags,moved", [("0", False), ("0,1", True)])
def test_world_map_icons_stay_where_the_hidden_round_map_was(hud, monkeypatch, scale, child, flags, moved):
    # the world map hides the round map's root and builds none of its panes again; closed, the icon follows it again
    monkeypatch.setenv("HUD_NOT_IN_RACE", "1")
    monkeypatch.setenv("ROOT_FLAGS", flags)
    tree = submonitor_tree(760, -390, 0, 0)
    name, parent, _, _, w, h = tree[5 + child]
    tree[5 + child] = (name, parent, 770, -380, w, h)
    out = run(hud, "SubMonitor", tree, scale)
    (mx, my, _), icon = out[2], out[6][:2]
    assert (mx, my) != (760, -390)
    assert icon == pytest.approx((mx + 10, my + 10) if moved else (770, -380), abs=0.05)


@pytest.mark.parametrize("position", ["16:9", "other"])
def test_the_default_position_moves_nothing(hud, monkeypatch, position):
    monkeypatch.setenv("HUD_POSITION", position)
    tree = simple("L_ItemSlot_00", "N_Root", -753, 400, layout="RaceInfo_1")
    assert run(hud, "RaceInfo_1", tree, W21, "hud")[-2][:2] == pytest.approx((-753, 400))


FOOTERS = [("P_Base_2P1_00", -480, -537), ("P_Base_2P2_00", 480, -537),
           ("P_Base_4P1_00", -480, 0), ("P_Base_4P2_00", 480, 0),
           ("P_Base_4P3_00", -480, -540), ("P_Base_4P4_00", 480, -540)]  # fmt: skip


@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, 2, TALL])
@pytest.mark.parametrize("pane,x,y", FOOTERS)
def test_split_character_footer_spans_its_players_view(hud, monkeypatch, position, scale, pane, x, y):
    monkeypatch.setenv("HUD_POSITION", position)
    tree = simple(pane, "N_Screen_00", x, y, 960, 120 if "2P" in pane else 50)
    rows = run(hud, "CharacterSelectBG_00", tree, scale, cls="menu", split=1)
    wide = max(scale, 1)  # a taller output shows the 16:9 width whole
    assert rows[-2] == pytest.approx((x * wide, y, wide), abs=0.05)


# The line across is 1920 long and the one down 1080: a wider output adds to the width alone, a taller one to the height
@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32, TALL])
@pytest.mark.parametrize("line,down", [("P_Line_00", True), ("P_Line_01", False)])
def test_the_lines_between_the_views_reach_the_pictures_sides(hud, monkeypatch, position, scale, line, down):
    monkeypatch.setenv("HUD_POSITION", position)
    rows = {}
    for axis in ("across", "down"):
        if axis == "down":
            monkeypatch.setenv("DOWN", "1")
        rows[axis] = run(hud, "SplitLine_00", simple(line, "N_All_00", 0, 0, 1920, 3), scale, cls="split", split=1)[-2]
    assert rows["across"] == pytest.approx((0, 0, 1 if down else max(scale, 1)), abs=0.001)
    assert rows["down"] == pytest.approx((0, 0, max(1 / scale, 1) if down else 1), abs=0.001)


# Each player's canvas is their view's share of the 1920x1080 one: to a side of its middle 480 at 16:9 and 630 at 21:9,
# for a half and for a quarter (1.8.0's projections at 21:9: 1303.68 / 2.06933 and 651.838 / 1.03466; the prompt's rest
# places are 1.8.0's too). It keeps its 16:9 distance to its corner; in a half at 21:9 it was sent to 918, -802 (#561).
# On a taller output the game's canvas for a player stays as at 16:9 (1303.68 / 2.71599 at 4:3).
@pytest.mark.parametrize("scale", [21 / 9 / (16 / 9), 2, TALL])
@pytest.mark.parametrize("layout,parent", [("CharaSelect_00", "N_Ready_01"), ("MachineSelect_00", "N_Ready_00")])
@pytest.mark.parametrize("rect,y", [("0,0,640,720", -519), ("640,0,1280,720", -519), ("640,360,1280,720", -254)])
def test_split_sort_prompt_keeps_its_distance_to_the_players_corner(hud, monkeypatch, scale, layout, parent, rect, y):
    monkeypatch.setenv("VIEW_RECT", rect)
    rows = run(hud, layout, simple("A_alignment_00", parent, 438, y, layout=layout), scale, cls="menu", split=1)
    assert rows[-2] == pytest.approx((480 * max(scale, 1) - 42, y, 1), abs=0.001)


@pytest.mark.parametrize(
    "layout,registered,bad,expected",
    [
        ("Map_00", True, False, 1),
        ("MapStageIllust_00", True, False, 0),
        ("Map_00", False, False, 0),
        ("Map_00", True, True, 0),
    ],
)
def test_map_backdrop_exception_is_scoped_to_the_verified_layout(hud, monkeypatch, layout, registered, bad, expected):
    monkeypatch.setenv("MAP_QUERY", "1")
    if bad:
        monkeypatch.setenv("BAD_PANE", "1")
    tree = simple("P_Ground_00", "N_All_00", 350, 520, 1470, 1318)
    rows = run(hud, layout, tree, 2, cls="content", register=registered)
    assert rows == [(expected,)]


@pytest.mark.parametrize(
    "pane,parent,w,h,expected",
    [
        ("P_Sea_00", "N_Map_01", 10000, 10000, 1),
        ("P_Map_00", "N_CaptureSize_00", 1920, 1080, 0),
    ],
)
def test_loading_screens_picture_of_the_map_is_drawn_wide(hud, monkeypatch, pane, parent, w, h, expected):
    """#561: the loading screen's background is a 1920x1080 capture of the map, taken through the fitted projection. As
    map content it stayed 16:9, squeezed between bars, and the course icons were off their places."""
    monkeypatch.setenv("MAP_QUERY", "1")
    rows = run(hud, "Map_00", simple(pane, parent, 0, 0, w, h), 2, cls="content")
    assert rows == [(expected,)]


def track_tree(name, parent="N_Tire_00"):
    """A tyre track behind DialogOk_00's button: at rest under N_Tire_00, once pressed under N_RDecide_00 or 01."""
    tree = [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), ("N_Loop_00", 1, 0, 0, 30, 40),
            ("N_Tire_00", 2, 0, -50, 30, 40)]  # fmt: skip
    if parent != "N_Tire_00":
        tree.append((parent, 3, 0, 0, 30, 40))
    return [*tree, (name, len(tree) - 1, 610 if name[6] == "R" else -610, 0, 850, 270)]


def track(hud, monkeypatch, tree, scales, layout="DialogOk_00", mirrored=False, same=True):
    """[(x, width, u of the left side, u of the right side)] for each scale in turn, the same pane all along."""
    monkeypatch.setenv("TRACK", ",".join(map(str, scales)))
    if mirrored:
        monkeypatch.setenv("MIRRORED", "1")
    args = [str(hud), layout, str(CLASS["content"]), tree_sig(tree), str(scales[0]), "0"]
    for name, parent, tx, ty, w, h in tree:
        args += [name, str(parent), str(tx), str(ty), str(w), str(h)]
    got = []
    for line in subprocess.check_output(args, text=True).splitlines():
        x, sx, lt, rt, lb, rb = map(float, line.split())
        assert not same or (lt, rt) == (lb, rb)
        got.append((x, sx * 850, lt, rt) if same else (x, sx * 850, lt, rt, lb, rb))
    return got


@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32])
@pytest.mark.parametrize(
    "name,parent,mirrored",
    [
        ("P_TireR_00", "N_Tire_00", False),
        ("P_TireRHoro_01", "N_Tire_00", False),
        ("P_TireL_00", "N_Tire_00", False),
        ("P_TireLHoro_00", "N_Tire_00", False),
        ("P_TireR_02", "N_RDecide_00", True),
        ("P_TireL_03", "N_RDecide_01", True),
    ],
)
def test_the_tracks_behind_ok_reach_the_side_and_repeat(hud, monkeypatch, position, scale, name, parent, mirrored):
    monkeypatch.setenv("HUD_POSITION", position)
    (x, w, left, right), again = track(hud, monkeypatch, track_tree(name, parent), [scale, scale], mirrored=mirrored)
    assert again == (x, w, left, right)  # built every frame: the texture is not lengthened twice
    side = 1 if name[6] == "R" else -1
    assert side * x - w / 2 == pytest.approx(185, abs=0.1)  # the button's side stays
    assert side * x + w / 2 == pytest.approx(1035 + 960 * (scale - 1), abs=0.1)  # as far past the picture as at 16:9
    assert abs(right - left) / w == pytest.approx(1 / 850, abs=1e-6)  # the words keep their width
    inner = left if side > 0 else right
    assert inner == (1 if mirrored == (side > 0) else 0) and (right > left) != mirrored


def test_the_tracks_behind_ok_come_back_at_16x9(hud, monkeypatch):
    tree = track_tree("P_TireR_00")
    assert track(hud, monkeypatch, tree, [1, W21, 1, W32, TALL])[::2] == [(610, 850, 0, 1)] * 3


@pytest.mark.parametrize("corner,value", [(0, 1), (2, 0.5), (6, 0.5), (6, 1.5), (4, 0.25), (1, 0.5), (3, 1), (5, 0), (7, 0.5)])
def test_a_track_whose_corners_are_not_the_whole_texture_is_left_alone(hud, monkeypatch, corner, value):
    monkeypatch.setenv("CORNER", f"{corner},{value}")
    got = track(hud, monkeypatch, track_tree("P_TireR_00"), [W21, W32, 1], same=False)
    want = [0, 1, 0, 1]
    if corner % 2 == 0:
        want[corner // 2] = value
    assert got == [(610, 850, *want)] * 3


@pytest.mark.parametrize("value", [0.5, 1.5, -1])
def test_a_part_of_the_texture_is_not_made_the_whole_of_it(hud, monkeypatch, value):
    monkeypatch.setenv("PAIR", f"2,{value}")  # the two outer corners
    got = track(hud, monkeypatch, track_tree("P_TireR_00"), [W21, 1, W32])
    assert got == [(610, 850, 0, value)] * 3


def test_only_the_tracks_behind_ok_are_made_longer(hud, monkeypatch):
    still = [(610, 850, 0, 1)]
    assert track(hud, monkeypatch, track_tree("P_TireR_00"), [W21], layout="Other_00") == still
    assert track(hud, monkeypatch, track_tree("P_TireR_00", "N_Other_00"), [W21]) == still
    monkeypatch.setenv("NO_CORNERS", "1")  # a picture that is not laid out as known is left as it is
    assert track(hud, monkeypatch, track_tree("P_TireR_00"), [W21]) == still


def race_info(pane, x, y, parent="N_ChangeLayout_00"):
    """A piece of a player's race HUD in a split screen, with its digits."""
    return [("RootPane", -1, 0, 0, 960, 1080), ("N_Root_00", 0, 0, 0, 30, 40), (parent, 1, 0, 0, 30, 40),
            (pane, 2, x, y, 100, 100), ("T_Num_00", 3, 10, 5, 10, 10)]  # fmt: skip


# The places of 1.8.0's layouts; player 2's item is at the other side (two players, 21:9).
SPLIT_HUD = [
    ("RaceInfo_2", "0,0,640,720", "L_ItemSlot_00", -302, 420),
    ("RaceInfo_2", "640,0,1280,720", "L_ItemSlot_00", 302, 420),
    ("RaceInfo_2", "0,0,640,720", "L_Rank_00", 328, -435),
    ("RaceInfo_2", "640,0,1280,720", "L_PassingRange_00", 306, -486),
    ("RaceInfo_2", "0,0,640,720", "N_Pers_00", -420, -490),
    ("RaceInfo_2", "0,0,640,720", "L_Hit_00", -330, 215),
    ("RaceInfo_4", "0,360,640,720", "L_Rank_00", -339, -148),
    ("RaceInfo_4", "640,0,1280,360", "L_Rank_00", 339, -148),
    ("RaceInfo_4", "640,0,1280,360", "N_Pers_00", -460, -240),
]


@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32])
@pytest.mark.parametrize("layout,rect,pane,x,y", SPLIT_HUD)
def test_a_players_hud_goes_to_the_sides_of_their_view(hud, monkeypatch, position, scale, layout, rect, pane, x, y):
    monkeypatch.setenv("HUD_POSITION", position)
    monkeypatch.setenv("VIEW_RECT", rect)
    tree = race_info(pane, x, y)
    assert run(hud, layout, tree, scale, cls="split", split=1)[3] == (x, y, 1)  # off: as the console
    monkeypatch.setenv("HUD_SPLIT", "1")
    at, digits = run(hud, layout, tree, scale, cls="split", split=1)[3:]
    side = 480 * (1 if x > 0 else -1)
    assert side * scale - at[0] == pytest.approx(side - x, abs=0.01)  # as far from the view's side as at 16:9
    assert at[1:] == (y, 1)
    assert digits == pytest.approx((at[0] + 10, y + 5, 1), abs=0.01)


@pytest.mark.parametrize(
    "scale,layout,tree,split",
    [
        (TALL, "RaceInfo_2", race_info("L_Rank_00", 328, -435), 1),
        (1.0, "RaceInfo_2", race_info("L_Rank_00", 328, -435), 1),
        (W21, "RaceInfo_2", race_info("L_Damage_00", 0, 0), 1),
        (W21, "RaceInfo_2", race_info("L_Rank_00", 40, -435), 1),  # carried to the middle
        (W21, "RaceInfo_2", race_info("L_Rank_00", 328, -435, "N_Other_00"), 1),
        (W21, "Watching_00", race_info("L_Rank_00", 328, -435), 1),
        (W21, "RaceInfo_2", race_info("L_Rank_00", 328, -435), 0),
    ],
)
def test_the_split_hud_setting_moves_nothing_else(hud, monkeypatch, scale, layout, tree, split):
    monkeypatch.setenv("HUD_SPLIT", "1")
    monkeypatch.setenv("HUD_POSITION", "16:9")
    monkeypatch.setenv("VIEW_RECT", "0,0,640,720")
    assert run(hud, layout, tree, scale, cls="split", split=split)[3] == (tree[3][2], tree[3][3], 1)


def parade_tree(band="N_band_00", bar="P_Graphic_00", belt="P_Belt_01", side=-1):
    """ParadeTelop_00's top band (the bottom one: the other names, y -500 and the end piece at the right)."""
    y = -500 * side
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), (band, 1, 0, 0, 30, 40),
            (bar, 2, 0, y, 1920, 100), (belt, 2, 960 * side, y, 300, 100), ("L_ParadeWord_00", 1, 0, 4, 2598.9, 1289.2)]  # fmt: skip


BANDS = [("N_band_00", "P_pict_00", "P_Belt_01", -1), ("N_band_00", "P_Graphic_00", "P_Belt_01", -1),
         ("N_band_01", "P_pict_05", "P_Belt_03", 1), ("N_band_01", "P_Graphic_01", "P_Belt_03", 1)]  # fmt: skip


@pytest.mark.parametrize("position", ["16:9", "edges"])
@pytest.mark.parametrize("scale", [W21, W32])
@pytest.mark.parametrize("band,bar,belt,side", BANDS)
def test_the_parades_bands_reach_both_sides_and_their_end_piece_its_own(
    hud, monkeypatch, position, scale, band, bar, belt, side
):
    monkeypatch.setenv("HUD_POSITION", position)
    rows = run(hud, "ParadeTelop_00", parade_tree(band, bar, belt, side), scale, cls="content")
    assert rows[3] == pytest.approx((0, -500 * side, scale), abs=0.01)
    assert rows[4] == pytest.approx((960 * side * scale, -500 * side, 1), abs=0.01)  # its shape kept
    assert rows[5] == pytest.approx((0, 4, 1), abs=0.01)  # the racers' names stay


def trophy_tree(null="N_null_01", pane="P_Band_01"):
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), ("N_BandGP_00", 1, 0, 0, 30, 40),
            (null, 2, 0, 0, 30, 40), (pane, 3, -10, -455, 2001.75, 245)]  # fmt: skip


@pytest.mark.parametrize("scale", [W21, W32])
@pytest.mark.parametrize("pane", ["P_BandSdw_01", "P_Band_01", "P_Band_03"])
def test_the_final_standings_bottom_stroke_reaches_both_sides(hud, scale, pane):
    x, y, sx = run(hud, "TrophyGetBg_00", trophy_tree(pane=pane), scale, cls="content")[-1]
    assert y == pytest.approx(-455) and x - sx * 2001.75 / 2 < -960 * scale and x + sx * 2001.75 / 2 > 960 * scale


# The layout's own places and sizes (1.8.0), with the bottom one's scale of 0.85 in its width.
@pytest.mark.parametrize("scale", [1.0, W21, W32])
@pytest.mark.parametrize(
    "null,panes,x,y,w",
    [
        ("N_null_02", ("P_BandSdw_02", "P_Band_04", "P_Band_05"), -154.628, 452, 2355),
        ("N_null_03", ("P_BandSdw_04", "P_Band_08", "P_Band_09"), -11, -464, 2001.75),
    ],
)
def test_the_flames_after_a_knockout_tour_reach_both_sides(hud, scale, null, panes, x, y, w):
    for pane in panes:
        tree = [*trophy_tree(null)[:2], ("N_BandSV_00", 1, 0, 0, 30, 40), (null, 2, 0, 0, 30, 40), (pane, 3, x, y, w, 245)]
        at, up, sx = run(hud, "TrophyGetBg_00", tree, scale, cls="content")[-1]
        assert (at, up, sx) == pytest.approx((x * scale, y, scale), abs=0.01)  # the three layers together
        assert at - sx * w / 2 < -960 * scale and at + sx * w / 2 > 960 * scale


def team_result_tree():
    """TeamResultText_00's title band: what is as wide as the canvas, its two end pieces and the title on it."""
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), ("N_Base_00", 1, 0, 0, 30, 40),
            ("N_Winner_03", 2, 0, 470, 30, 40), ("N_Winner_00", 3, 0, 0, 30, 40), ("P_Sdw_00", 4, 0, -76, 1920, 12),
            ("P_Base_01", 4, 0, 0, 1920, 140), ("P_Belt_00", 4, 960, 0, 300, 140), ("P_Belt_01", 4, -960, 0, 300, 140),
            ("P_pict_01", 4, 0, -60, 1920, 20), ("N_Winner_01", 3, 0, -4, 50, 50),
            ("P_text_00", 10, 0, 0, 1600, 216)]  # fmt: skip


@pytest.mark.parametrize("scale", [W21, W32])
def test_a_team_races_title_band_reaches_both_sides(hud, scale):
    rows = run(hud, "TeamResultText_00", team_result_tree(), scale, cls="content")
    assert [r[2] for r in rows[5:10]] == pytest.approx([scale, scale, 1, 1, scale], abs=0.001)
    assert [r[0] for r in rows[5:10]] == pytest.approx([0, 0, 960 * scale, -960 * scale, 0], abs=0.01)
    assert {round(r[1]) for r in rows[6:9]} == {470}
    assert rows[11] == pytest.approx((0, 466, 1), abs=0.01)  # the title keeps its shape and place
    assert [r[2] for r in run(hud, "TeamResultText_00", team_result_tree(), TALL, cls="content")[5:10]] == [1] * 5


def replay_tree(pane="P_Cap_00", x=-930):
    return [("RootPane", -1, 0, 0, 1920, 1080), ("N_All_00", 0, 0, 0, 30, 40), (pane, 1, x, 0, 60, 1080)]


@pytest.mark.parametrize("scale", [W21, W32])
def test_the_replay_lists_covers_of_the_canvas_sides_are_not_drawn_on_a_wider_output(hud, scale):
    for pane, x in (("P_Cap_00", -930), ("P_Cap_01", 930)):
        assert run(hud, "ReplayList_00", replay_tree(pane, x), scale, cls="content")[-1][2] == 0
        assert run(hud, "ReplayList_00", replay_tree(pane, x), TALL, cls="content")[-1][2] == 1
        assert run(hud, "ReplayList_00", replay_tree(pane, x), 1.0, cls="content")[-1][2] == 1
        assert run(hud, "Other_00", replay_tree(pane, x), scale, cls="content")[-1][2] == 1
    assert run(hud, "ReplayList_00", replay_tree("N_Cap_00"), scale, cls="content")[-1][2] == 1


@pytest.mark.parametrize("scale", [TALL, 1.0])
def test_the_ceremonys_bands_stay_as_they_are_on_a_taller_or_16x9_output(hud, scale):
    assert run(hud, "ParadeTelop_00", parade_tree(), scale, cls="content")[3:5] == [(0, 500, 1), (-960, 500, 1)]


def test_the_ceremonys_names_in_other_layouts_and_its_top_stroke_stay(hud):
    assert run(hud, "Other_00", parade_tree(), W32, cls="content")[3:5] == [(0, 500, 1), (-960, 500, 1)]
    assert run(hud, "TrophyGetBg_00", trophy_tree("N_null_00", "P_Band_00"), W32, cls="content")[-1][2] == 1
    assert run(hud, "ParadeTelop_00", parade_tree(), W32, cls="content", split=1)[3:5] == [(0, 500, 1), (-960, 500, 1)]


def movie_query(hud, monkeypatch, layout, tree, how="1"):
    monkeypatch.setenv("MOVIE_QUERY", how)
    args = [str(hud), layout, str(CLASS["fullscreen"]), tree_sig(tree), str(W21), "0"]
    for row in tree:
        args += [str(x) for x in row]
    return subprocess.check_output(args, text=True).split()


MOVIE = [("RootPane", -1, 0, 0, 1920, 1080), ("P_pict_00", 0, 0, 0, 1920, 1080)]


def test_only_the_movie_layouts_pane_is_the_movie(hud, monkeypatch):
    assert movie_query(hud, monkeypatch, "Movie_00", MOVIE)[0] == "1"
    assert movie_query(hud, monkeypatch, "PhotoFade_00", MOVIE)[0] == "0"
    other = [MOVIE[0], ("P_Capture_00", 0, 0, 0, 1920, 1080)]
    assert movie_query(hud, monkeypatch, "Movie_00", other)[0] == "0"
    deep = [MOVIE[0], ("N_All_00", 0, 0, 0, 30, 40), ("P_pict_00", 1, 0, 0, 1920, 1080)]
    assert movie_query(hud, monkeypatch, "Movie_00", deep)[0] == "0"


def test_a_layout_made_at_the_movies_address_is_not_the_movie(hud, monkeypatch):
    assert movie_query(hud, monkeypatch, "Movie_00", MOVIE, "reused") == ["1", "0"]


@pytest.mark.parametrize(
    ("layout", "scale", "drawn_at", "moved"),
    [
        ("Skip", W21, "101", False),  # the movie in this frame (tick 100): on the picture, not under its black bar
        ("Skip", W32, "95", False),
        ("Skip", W21, "0", True),  # no movie yet, or one long over: the corner of a scene that fills the output
        ("Skip", W21, "40", True),
        ("CharaSelect_00", W21, "101", True),  # another layout's prompt
    ],
)
def test_a_movies_skip_prompt_stays_on_the_movie(hud, monkeypatch, layout, scale, drawn_at, moved):
    monkeypatch.setenv("MOVIE_AT", drawn_at)
    parent = "N_Alll_00" if layout == "Skip" else "N_Ready_01"
    tree = simple("A_alignment_00", parent, 900, -490, layout=layout)
    pane = run(hud, layout, tree, scale, cls="menu")[-2]
    assert pane[0] == pytest.approx(900 + (960 * (scale - 1) if moved else 0), abs=0.1)
    assert pane[1] == -490


def test_the_movie_flag_is_taken_once(hud):
    assert subprocess.check_output([str(hud), "take"], text=True).split() == ["1", "0"]
