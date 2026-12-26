// What a DualSense's force triggers do in a race (MKW_TRIGGER_FORCE): the accelerator's resistance, the brake's, and a
// drift's shaking, from the game's buttons and the kart's state (kart_feel.c). Pure, no window system: input.c
// drive_triggers feeds it and hands the bytes to SDL. The rules are mkw-recomp-3d's 9776f778 (victoria4dx, MIT), which
// plays them through RenHDrum on Windows; the bytes are the ones SDL's own testcontroller.c sends (zlib), on any system.
//
// The game accelerates with A and brakes with B, which no trigger presses unless the player binds one. So each action is
// felt on the triggers bound to it, and one bound to none on a racing game's usual side: the brake left, the accelerator
// and the drift right. Where actions share a trigger the drift goes first, then the brake, then the accelerator.
#pragma once
#include <math.h>
#include <string.h>

enum { DRIVE_NONE, DRIVE_THROTTLE, DRIVE_BRAKE, DRIVE_DRIFT };   // what a trigger plays
enum { DRIVE_LEFT = 1, DRIVE_RIGHT = 2 };                        // bits of the *_on masks

typedef struct {
    int driving;                          // in a race, not paused, no menu over it
    int accel, brake, drift;              // the game's buttons, after the bindings
    int accel_on, brake_on, drift_on;     // the triggers bound to each (DRIVE_LEFT | DRIVE_RIGHT), 0: none
    float speed, steer;                   // 0..1 of the top speed; the left stick's x, -1..1
    int air;                              // falling or gliding: the wheels touch nothing
} DriveIn;
typedef struct { int what; float level; } DriveTrigger;   // DRIVE_*, 0..1
typedef struct { int drifting; DriveTrigger side[2]; } DriveState;   // zeroed at start; side 0 left, 1 right

static inline void drive_triggers_step(DriveState *s, const DriveIn *in) {
    if (!in->driving) {
        memset(s, 0, sizeof *s);
        return;
    }
    float speed = in->speed > 0 ? in->speed < 1 ? in->speed : 1 : 0;   // a NaN counts as 0
    // The drift button held straight charges a jump, and at a standstill does nothing: a drift starts with the stick
    // turned, and lasts, counter-steered too, until the button is let go or the kart nearly stops
    if (!in->drift || speed < 0.2f) s->drifting = 0;
    else if (speed > 0.35f && fabsf(in->steer) > 0.3f) s->drifting = 1;
    DriveTrigger want[2] = {{DRIVE_NONE, 0}, {DRIVE_NONE, 0}};
    const struct { int on, sides, what; float level; } act[] = {   // the later ones win a shared trigger
        {in->accel, in->accel_on ? in->accel_on : DRIVE_RIGHT, DRIVE_THROTTLE, 0.4f + 0.6f * speed},
        {in->brake, in->brake_on ? in->brake_on : DRIVE_LEFT, DRIVE_BRAKE, 0.5f + 0.5f * speed},
        {s->drifting && !in->air, in->drift_on ? in->drift_on : DRIVE_RIGHT, DRIVE_DRIFT, 0.5f + 0.5f * speed},
    };
    for (int a = 0; a < 3; a++)
        for (int k = 0; k < 2; k++)
            if (act[a].on && act[a].sides >> k & 1) want[k].what = act[a].what, want[k].level = act[a].level;
    // The level moves in steps: the speed's jitter would rewrite the trigger's effect again and again
    for (int k = 0; k < 2; k++)
        if (want[k].what != s->side[k].what || fabsf(want[k].level - s->side[k].level) > 0.1f) s->side[k] = want[k];
}

// A DualSense trigger's 11 bytes (testcontroller.c CyclePS5TriggerEffect): 0x05 lets go; 0x01, from where in the pull and
// how hard it resists; 0x06, how fast it shakes in Hz, how hard, and from where. force: 0..1, the player's setting.
static inline void drive_trigger_ds5(const DriveTrigger *t, float force, unsigned char out[11]) {
    memset(out, 0, 11);
    float level = t->level * force;
    out[0] = 0x05;
    if (level <= 0) return;
    if (t->what == DRIVE_THROTTLE) out[0] = 0x01, out[2] = (unsigned char)(90 * level);
    if (t->what == DRIVE_BRAKE) out[0] = 0x01, out[2] = (unsigned char)(200 * level);
    if (t->what == DRIVE_DRIFT) out[0] = 0x06, out[1] = (unsigned char)(15 + 20 * t->level), out[2] = (unsigned char)(63 * level), out[3] = 40;
}

enum { DS5_EFFECTS = 47, DS5_TRIGGER_RIGHT = 10, DS5_TRIGGER_LEFT = 21 };   // DS5EffectsState_t: its size, each trigger's bytes

// The whole report SDL_SendGamepadEffect takes: only the two triggers are enabled in it, so the lights and the rumble SDL
// drives stay as they are.
static inline void drive_triggers_ds5(const DriveState *s, float force, unsigned char out[DS5_EFFECTS]) {
    memset(out, 0, DS5_EFFECTS);
    out[0] = 0x04 | 0x08;
    drive_trigger_ds5(&s->side[1], force, out + DS5_TRIGGER_RIGHT);
    drive_trigger_ds5(&s->side[0], force, out + DS5_TRIGGER_LEFT);
}
