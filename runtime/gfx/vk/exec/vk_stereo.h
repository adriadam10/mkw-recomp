// Stereoscopic 3D (vk_stereo.c, vk_stereo_pic.c, vk_stereo_cam.c): each game frame drawn from two cameras.
// MKW_STEREO=off|sbs|sbs-full|ou|ou-full says how the two pictures reach the display.
#pragma once
#include <stdint.h>

#include "vk.h"
#include "vk_exec.h"
#include "vk_stereo_auto.h"
#include "vk_stereo_cam.h"

enum { VK_ST_OFF, VK_ST_SBS, VK_ST_SBS_FULL, VK_ST_OU, VK_ST_OU_FULL,
       VK_ST_VR };   // a VR headset's own eyes (vr/vr.h, vr_head_drawn); the window shows the left one's picture
int vk_st_mode(void);   // the setting now (VK_ST_*)

// ---- the replay (vk_exec.c, vk_exec_par.c). VkExec.eye: 0 the game's camera, 1 the left eye, 2 the right one.
#define VK_ST_QUEUE UINT64_MAX   // the OP_QUEUE id that goes back to where the frame's camera stretch began, for the right eye
extern _Thread_local int vk_st_eye;   // the eye whose uniform blocks this thread binds (vk_usnap.c)
// The submission's handles to replay: the game's own, or those with the camera stretch once more for the right eye
// (*n changed), when the submission draws a 3D scene. Before the uniform snapshot is made.
const uint64_t *vk_st_plan(const VkExec *ex, const uint64_t *handles, int *n);
int vk_st_planned(void);   // this submission draws two eyes
// OP_SET_RT with payload a: 1 when the camera stretch begins there, and w is the left eye's from then on. t: the walk's
// queue states, whose state here is kept with w's for the right eye; NULL for a chunk's thread, which keeps nothing.
int vk_st_begins(VkExec *w, const VkExecQueues *t, const void *a);
void vk_st_right_eye(VkExec *w, VkExecQueues *t);   // OP_QUEUE VK_ST_QUEUE: w becomes the kept state, the right eye's
void vk_st_left_done(VkExec *ex);                   // OP_STEREO: the left eye's picture is complete
int vk_st_skips(const VkExec *ex, uint32_t op);     // the right eye leaves the op out
void vk_st_end(VkExec *ex);                         // the submission is recorded: the right eye's picture
// Every walk's ops of a planned submission, before they take effect (vk_stereo_dep.c): numbers its passes, dispatches and
// copies, and notes what the left eye's read and write.
void vk_st_note(VkExec *ex, uint32_t op, const void *payload);
int vk_st_keeps_near(const VkPipeState *s);   // an eye's draw: solid, so what is nearer than the camera's near distance stays
int vk_st_repeats(const VkExec *ex);   // the right eye does the pass, dispatch or copy that ex is at once more

enum { VK_ST_CAM_SLOT = 1 };   // the uniform slot (c4) of the draws' camera block

// ---- the uniform snapshot (vk_usnap.c): finds the camera's numbers in the submission's uniform ranges and writes each
// eye's copy. at: the host copy of a range, NULL when the snapshot lacks it.
void vk_st_scan_begin(const uint8_t *(*at)(uint64_t addr, uint64_t n));
void vk_st_scan(int slice, const uint8_t *host, uint64_t addr, uint64_t n, uint8_t *left, uint8_t *right);   // any thread
void vk_st_scan_end(int slices);
// The storage buffers with the camera in them that belong into the snapshot too. i counts from 0; 0: no more
int vk_st_buffer(int i, uint64_t *addr, uint64_t *size);
int vk_st_holds(uint64_t addr, uint64_t size);   // [addr, addr+size) is one of them
// n bytes at host (16-byte rows, a uniform range as the game wrote it) as the eye this thread draws reads them
void vk_st_rows(const uint8_t *host, uint64_t n, uint8_t *out);
enum { VK_ST_SLICES = 16 };
// Water mirrors its surroundings to each eye from the eye's own place, and its waves turn a small way between the eyes into
// another part of the sky: with the eyes far apart near water shows each something else, which cannot be joined. The programs
// that draw it read the camera's block from a copy with the eyes less far apart (st_mirror_eye).
int vk_st_mirrors(const prog_t *p);   // p's fragment program is one of them; any thread
int vk_st_mirror_block(int i, uint64_t *addr, float left[ST_CAM_BYTES / 4], float right[ST_CAM_BYTES / 4]);   // i from 0; 0: no more
enum { VK_ST_MIRRORS = 8 };           // blocks at most

// ---- the pictures (vk_stereo_pic.c)
typedef struct { VkImage image; VkFormat format; uint32_t w, h; } VkStPicture;   // GENERAL; layer 0 the left eye, 1 the right
void vk_st_crop(const int crop[4], uint32_t w, uint32_t h);   // the part of the game's picture that presents show
int vk_st_picture(VkImage canvas, VkStPicture *out);          // the eyes' pictures drawn into canvas; 0: it has one picture
int vk_st_save_png(const tex_t *canvas, const char *path);    // both, for tests; 0: one picture, or not 8-bit RGBA
void vk_st_shutdown(void);

// ---- a race's HUD apart from its scene, for a VR headset's panel (vk_stereo_hud.c)
void vk_st_hud_plan_begin(void);
void vk_st_hud_plan_rt(const p_set_rt *r);          // each single colour target of the submission, in order
void vk_st_hud_plan_end(const tex_t *canvas);       // canvas: the texture presented
void vk_st_hud_walk(VkExec *w, const void *a);      // the walk that plans the chunks, at an OP_SET_RT
int vk_st_hud_begins(VkExec *ex, const p_set_rt *r);   // the replay there. 1: the HUD begins, and r is set
int vk_st_hud_apart(const VkExec *ex);              // ex's draws are the right eye's HUD: into the image of its own
void vk_st_hud_target(const VkExec *ex, VkExecTarget *t);
void vk_st_hud_blend(blend_st *b);
// Of the frame drawn into canvas: the scene without the HUD, a layer for each eye, and the HUD, its colours multiplied by its
// alpha. Both in linear light and GENERAL. 0: the frame has no HUD apart
int vk_st_hud_pictures(VkImage canvas, VkStPicture *scene, VkStPicture *hud);
void vk_st_hud_drop(void);       // as vk_st_pics_drop
void vk_st_hud_shutdown(void);

// ---- between vk_stereo.c and vk_stereo_dep.c
void vk_st_note_begin(VkExec *ex, int noting);   // at the submission's first render target; noting: ex's walk may note
void vk_st_note_start(const VkExec *ex);         // the cameras' passes begin
void vk_st_decide(const VkExec *ex);             // the left eye's walk is complete: what the right eye repeats
void vk_st_say(void);
int vk_st_hit(uint64_t addr, uint64_t n);        // a row of the uniform range differs between the eyes

// ---- between vk_stereo.c and vk_stereo_pic.c
void vk_st_pic_copy(VkExec *ex, const tex_t *canvas, int right);   // the canvas now into that eye's half
void vk_st_pic_gone(const tex_t *canvas);                          // drawn into without a second eye: one picture again
void vk_st_pics_drop(void);   // 3D was turned off: the images go when the GPU is done with the submission being recorded

// ---- between vk_stereo.c and vk_stereo_depth.c
enum { VK_ST_VIEWS = 4 };   // a player's part of the screen each
typedef struct {
    const tex_t *depth;   // what its scene is drawn with
    float rect[4];        // the part of it: x, y, w, h
    float proj[2];        // ndc z = proj[1] / distance - proj[0]; 0 0: no camera
} VkStView;
void vk_st_measure(VkExec *ex, const VkStView *view, int n, uint64_t frame);   // how far away what the views show is
void vk_st_measure_shutdown(void);
const uint32_t *vk_st_measured(int view, uint64_t *frame);   // the newest counts back from the GPU (ST_BINS); NULL: none
