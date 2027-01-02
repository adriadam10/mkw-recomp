// RenHDrum (github.com/trzz1214/RenHDrum, MIT or Apache-2.0): the DualSense's haptics and triggers, and HD Rumble on a Pro
// Controller, an Xbox pad, a Flydigi Apex 5 (with its force triggers) and others, from the game's own vibration values
// (amplitude and frequency of two bands per side), not the two motor strengths SDL_RumbleGamepad takes. Off by default
// (MKW_RENHDRUM=1, mkw.ini [input]); Windows only, and only when renhdrum.dll (a release asset of RenHDrum, 0.9.2 or a
// later 0.x) is beside the exe: without it, or with an older one, every call here does nothing and the gamepad rumbles as
// before.
// Only player 1's gamepad: the bridge sends every value to every gamepad it holds, and each player has a vibration of
// their own. Called from input.c (start, gamepad opened and closed) and sdk/ov/ov_input.c (the game's values).
#pragma once

#ifdef _WIN32
void renhdrum_sdl_hints(void);                 // input_gamepads_init, before SDL looks for gamepads: nothing unless MKW_RENHDRUM=1
void renhdrum_start(void);                     // input.c's start: loads renhdrum.dll when MKW_RENHDRUM=1; logs what it found
void renhdrum_attach(void *gamepad);           // player 1's SDL_Gamepad was opened
void renhdrum_detach(void *gamepad);           // ... and is about to be closed
void renhdrum_vibration(int side, const float v[4]);   // side 0 left 1 right; v = amplitude low, Hz low, amplitude high, Hz high
int renhdrum_claims(void);                     // 1 while RenHDrum plays player 1's gamepad: the SDL motors stay silent
void renhdrum_permit(int on);                  // PermitVibration: off silences it at once
void renhdrum_shutdown(void);                  // before the process ends (plat_exit): stops the worker and the haptics streams
int renhdrum_loaded(void);                     // 1 when renhdrum.dll was loaded in this run
int renhdrum_present(void);                    // 1 when renhdrum.dll is beside the exe
void renhdrum_set_enabled(int on);             // MKW_RENHDRUM turned on or off while it is loaded: applies at once
void renhdrum_test_rumble(void);               // a short pulse, for the HDrumble page
// The DLL's own options (renhdrum.h RenHdcOption; renhdrum.ini beside the exe keeps them): none while it is not loaded
struct RenHdcOption;
int renhdrum_option_count(void);
const struct RenHdcOption *renhdrum_option_at(int i);
int renhdrum_option_get(const char *key, int *out);   // 0 when read, else *out stays
int renhdrum_option_set(const char *key, int value);
void renhdrum_option_reset(void);
#else
static inline void renhdrum_sdl_hints(void) {}
static inline void renhdrum_start(void) {}
static inline void renhdrum_attach(void *gamepad) { (void)gamepad; }
static inline void renhdrum_detach(void *gamepad) { (void)gamepad; }
static inline void renhdrum_vibration(int side, const float v[4]) { (void)side; (void)v; }
static inline int renhdrum_claims(void) { return 0; }
static inline void renhdrum_permit(int on) { (void)on; }
static inline void renhdrum_shutdown(void) {}
static inline int renhdrum_loaded(void) { return 0; }
static inline int renhdrum_present(void) { return 0; }
static inline void renhdrum_set_enabled(int on) { (void)on; }
static inline void renhdrum_test_rumble(void) {}
#endif
