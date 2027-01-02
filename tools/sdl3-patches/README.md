# SDL3 HD Rumble patches

[RenHDrum](https://github.com/trzz1214/RenHDrum)'s patches for SDL's HIDAPI driver of the Switch controllers.
`tools/build/windeps.py` applies them, in this order, to the SDL 3.4.18 sources of the Windows build's `SDL3.dll`. It checks
their sha256 first, and the finished DLL's three exports last.

| File | What it does |
|---|---|
| `0001-hdrumble.patch` | `SDL_SendJoystickEffect`: a raw rumble packet that vibrates is repeated like SDL's own rumble, a stop or a click packet is not |
| `0002-hdrumble-idle-write.patch` | Two modes a program turns on per controller. No-queue (USB or Bluetooth): a packet is written only while SDL's rumble thread is idle, and what arrives meanwhile is merged by its peaks. Bluetooth after input: the same, written right after an input report. Exports `SDL_HDRumbleSetNoQueue`, `SDL_HDRumbleSetNoQueueBluetooth` and `SDL_HDRumbleSetBluetoothAfterInput` |
| `LICENSE` | SDL's zlib licence, which the patches are under too |

Without one of these modes on, a long vibration is repeated every 50 ms, as in stock SDL. The modes repeat it every 150 ms
over Bluetooth.

## Where they come from

RenHDrum v0.8.1, `integrations/sdl3/sdl3-patches/`, the last release with them for SDL 3.4.8 to 3.4.20. One change here:
RenHDrum's `0001` used the 150 ms for every Switch controller over Bluetooth; now only the two modes of `0002` do.
They are a port of the SDL2 patch of Ryuhdr (`native/sdl2/sdl2-hdrumble.patch`), by the same author as RenHDrum and under
SDL's zlib licence as well.
