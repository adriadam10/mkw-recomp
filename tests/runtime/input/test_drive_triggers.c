// drive_triggers.h, as test_drive_triggers.py runs it.
#undef NDEBUG
#include <assert.h>
#include <stdio.h>

#include "drive_triggers.h"

static DriveState s;
static DriveIn in;

static void start(void) {
    memset(&s, 0, sizeof s), memset(&in, 0, sizeof in);
    in.driving = 1, in.speed = 1;
}

static int plays(int left, int right) {
    drive_triggers_step(&s, &in);
    return s.side[0].what == left && s.side[1].what == right;
}

// SDL's DualSense report: only the triggers enabled in it, the right one's bytes before the left one's
static void report(void) {
    unsigned char fx[DS5_EFFECTS];
    start();
    drive_triggers_step(&s, &in);
    drive_triggers_ds5(&s, 1, fx);
    assert(sizeof fx == 47 && fx[0] == 0x0c && fx[10] == 0x05 && fx[21] == 0x05);   // nothing pressed: both let go
    in.accel = in.brake = 1;
    drive_triggers_step(&s, &in);
    drive_triggers_ds5(&s, 1, fx);
    assert(fx[10] == 0x01 && fx[12] == 90 && fx[21] == 0x01 && fx[23] == 200);   // the brake is the heavier
    drive_triggers_ds5(&s, 0.5f, fx);
    assert(fx[12] == 45 && fx[23] == 100);
    in.drift = 1, in.steer = 1;
    drive_triggers_step(&s, &in);
    drive_triggers_ds5(&s, 1, fx);
    assert(fx[10] == 0x06 && fx[11] == 35 && fx[12] == 63);
    drive_triggers_ds5(&s, 0, fx);
    assert(fx[10] == 0x05 && fx[21] == 0x05);
    for (int i = 1; i < DS5_EFFECTS; i++) assert((i >= 10 && i < 32) || !fx[i]);
}

int main(void) {
    report();
    // bound to no trigger: the usual sides, and nothing pressed plays nothing
    start();
    assert(plays(DRIVE_NONE, DRIVE_NONE));
    in.accel = 1;
    assert(plays(DRIVE_NONE, DRIVE_THROTTLE) && s.side[1].level == 1);
    in.brake = 1;
    assert(plays(DRIVE_BRAKE, DRIVE_THROTTLE));
    in.accel = in.brake = 0;
    assert(plays(DRIVE_NONE, DRIVE_NONE));

    // heavier with speed; jitter does not move the level
    start();
    in.accel = in.brake = 1, in.speed = 0;
    drive_triggers_step(&s, &in);
    float slow = s.side[0].level;
    in.speed = 0.05f;
    drive_triggers_step(&s, &in);
    assert(s.side[0].level == slow);
    in.speed = 1;
    drive_triggers_step(&s, &in);
    assert(s.side[0].level > slow && s.side[0].level == 1);
    in.speed = NAN;
    drive_triggers_step(&s, &in);
    assert(s.side[0].level == slow);

    // a drift: turned and fast, over the accelerator; straight (a charged jump) or standing it is none
    start();
    in.accel = in.drift = 1;
    assert(plays(DRIVE_NONE, DRIVE_THROTTLE));
    in.steer = -0.8f, in.speed = 0.1f;
    assert(plays(DRIVE_NONE, DRIVE_THROTTLE));
    in.speed = 0.9f;
    assert(plays(DRIVE_NONE, DRIVE_DRIFT));
    in.steer = 0;   // straightened out, still drifting
    assert(plays(DRIVE_NONE, DRIVE_DRIFT));
    in.air = 1;
    assert(plays(DRIVE_NONE, DRIVE_THROTTLE));
    in.air = 0;
    assert(plays(DRIVE_NONE, DRIVE_DRIFT));
    in.drift = 0;
    assert(plays(DRIVE_NONE, DRIVE_THROTTLE));

    // bound triggers: the action is felt where the player presses it
    start();
    in.accel = in.brake = 1, in.accel_on = DRIVE_LEFT, in.brake_on = DRIVE_RIGHT;
    assert(plays(DRIVE_THROTTLE, DRIVE_BRAKE));
    in.drift = 1, in.steer = 1, in.drift_on = DRIVE_LEFT | DRIVE_RIGHT;
    assert(plays(DRIVE_DRIFT, DRIVE_DRIFT));

    // a menu, a pause, the finish: off at once, and no drift left over
    in.driving = 0;
    assert(plays(DRIVE_NONE, DRIVE_NONE) && !s.drifting);
    puts("ok");
    return 0;
}
