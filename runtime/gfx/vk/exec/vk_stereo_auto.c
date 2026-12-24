// Stereoscopic 3D: how the eyes stand (st_rig) and its automatic convergence, which distance is shown at the screen's plane:
// with a fixed one a close-up in a cutscene stands so far out that the eyes cannot join it, and a wide view has no depth.
// It follows the near part of what is seen: the kart in a race, the driver in a close-up.
// - Two cameras give most of the depth to what is near. Of the parallax between the road's near edge, 3 units away, and
//   the horizon, the first 10 units take 70 % and all that is beyond 20 units 15 %, while half of the picture is further
//   than 11 units and a quarter further than 45 (the kart is 4.5 away; a race and Free Roam, 1.9.0, 23/12/2026). Only eyes
//   further apart give the course more. The depth does that, and moves the screen's plane so that most of what it adds
//   lies behind the screen; the strength scales the parallax as it is.
// - The counts (st_depth.comp) come back from the GPU a frame or two late. In a moving view that does not show, for the
//   convergence moves slowly anyway. At a cut it would: until the new view's own counts are here most of the depth is
//   taken away, then the convergence jumps to its place and the depth comes back within a quarter of a second.
// - What passes close by for a moment (shards of an item box, a kart that overtakes, grass) must not pull the picture
//   about, nor flatten the course behind it: the goal is a share of the picture, and small moves of it are left out.
#include "vk_stereo_auto.h"

#include <math.h>
#include <string.h>

enum { MIN_LOG = -1, MAX_LOG = 5 };   // 0.5 to 32 world units: beyond, the eyes would be metres apart and the world a model

static float bin_distance(float i) { return exp2f(i / 8 - 2); }

// The distance that `share` of the picture is nearer than.
static float nearer(const uint32_t bin[ST_BINS], double total, double share) {
    double want = total * share, sum = 0;
    for (int i = 0; i < ST_BINS - 1; i++) {
        if (sum + bin[i] >= want && bin[i]) return bin_distance((float)i + (float)((want - sum) / bin[i]));
        sum += bin[i];
    }
    return 0;
}

float st_auto_distance(const uint32_t bin[ST_BINS]) {
    double total = 0;
    for (int i = 0; i < ST_BINS; i++) total += bin[i];
    if (total <= 0) return 0;
    float body = nearer(bin, total, 0.12), edge = nearer(bin, total, 0.03);
    if (body == 0 && edge == 0) return 0;   // all sky
    // The near body of the picture a little out of the screen, and all but its nearest hundredths less far out than the
    // far distance is in: convergence / distance - 1 is the parallax in shares of the far one's.
    float a = body * 1.15f, b = edge * 1.5f;
    return body == 0 || b < a ? b : a;
}

// In a tunnel or a room the furthest thing has only a part of the parallax the horizon would have: the picture is drawn
// that much deeper, up to twice. The furthest tenth is left out; a picture with that much sky is an open one.
float st_auto_fill(const uint32_t bin[ST_BINS], float plane) {
    double total = 0;
    for (int i = 0; i < ST_BINS; i++) total += bin[i];
    float back = total > 0 ? nearer(bin, total, 0.9) : 0;
    if (!(back > 0)) return 1;
    return back > 2 * plane ? 1 / (1 - plane / back) : 2;
}

StRig st_rig(float strength, float depth, float plane, float fill, float most) {
    float in = 0.25f + 0.75f * depth, far_ = strength * in * fill;
    return (StRig){far_ < most ? far_ : most, plane * depth / in};
}

static int is_cut(const StAuto *a, const StCam *c) {
    const float (*v)[4] = c->m[0].v, (*o)[4] = a->v;
    float turn = v[2][0] * o[2][0] + v[2][1] * o[2][1] + v[2][2] * o[2][2];
    float zoom = c->m[0].p[0][0] / a->p00;
    float move = 0;   // of the camera, as this frame's view sees the last one's place
    for (int i = 0; i < 3; i++) {
        float at = 0, was = 0;
        for (int k = 0; k < 3; k++) at -= v[k][i] * v[k][3], was -= o[k][i] * o[k][3];
        move += (at - was) * (at - was);
    }
    float far_ = 3 + exp2f(a->conv);   // a kart at full speed covers about one unit a frame
    return turn < 0.94f || zoom > 1.25f || zoom < 0.8f || move > far_ * far_;
}

float st_auto_step(StAuto *a, const StCam *c, uint64_t frame, float dt, const uint32_t *bin, uint64_t bin_frame, float wide) {
    if (!a->seen) memset(a, 0, sizeof *a), a->conv = a->goal = log2f(wide), a->fill = a->fill_goal = 1;
    if (!a->seen || is_cut(a, c)) a->cut = frame, a->waiting = 1, a->ease = 0.25f;
    a->seen = 1;
    memcpy(a->v, c->m[0].v, sizeof a->v), a->p00 = c->m[0].p[0][0];
    float d = bin && bin_frame >= a->cut ? st_auto_distance(bin) : 0;
    if (d > 0) {
        float g = log2f(d);
        g = g < MIN_LOG ? MIN_LOG : g > MAX_LOG ? MAX_LOG : g;
        a->fill_goal = st_auto_fill(bin, exp2f(g));
        if (a->waiting) a->conv = a->goal = g, a->fill = a->fill_goal, a->waiting = 0;
        else if (fabsf(g - a->goal) > 0.12f) a->goal = g;
    }
    // nearer within a third of a second, for what stands too far out is uncomfortable; further away slower
    float tau = a->goal < a->conv ? 0.3f : 0.9f;
    a->conv += (a->goal - a->conv) * (1 - expf(-dt / tau));
    a->fill += (a->fill_goal - a->fill) * (1 - expf(-dt / 0.9f));
    if (!a->waiting || frame - a->cut > 30) a->ease = fminf(1, a->ease + dt * 3);   // (a view that is all sky)
    return exp2f(a->conv);
}
