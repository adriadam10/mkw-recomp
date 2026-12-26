# runtime/vr

The game in a VR headset, through OpenXR. In testing: the menu's VR page (F1 and the start screen) is in builds of `main`, and in a
release only while `MKW_VR` is on (`vr_page_shown`), until a player with a headset has confirmed the mode. Off (the default),
nothing here runs beyond reading the setting:

- `MKW_VR=theater` shows what the window shows, menu included, on a big screen in front of the player (`MKW_VR_SCREEN`: its
  width in percent). With stereoscopic 3D on (`MKW_STEREO`) each eye gets its own picture.
- `MKW_VR=immersive` puts the player inside the race: the head turns the race camera (`core/boot/fpcam.c`), whose angle covers
  both eyes' (`core/boot/patches.c` `host_camera_fov`), and stereoscopic 3D draws the two eyes as far apart as the player's
  (`VK_ST_VR`). The headset gets each picture with the head it was drawn for, known by the scene's camera (`vr_view_drawn`: the
  game simulates a frame before it presents the last one, so frame numbers do not say), and makes up for the turn since. The race's HUD, at
  the edges of a picture wider than an eye sees, is drawn apart and stands on a panel ahead (`gfx/vk/exec/vk_stereo_hud.c`;
  `MKW_STEREO_HUD=1` with `MKW_STEREO` draws it apart without a headset, for replays). Menus, movies,
  split screen and the F1 menu stay on the screen. `MKW_VR_RESOLUTION=headset` draws them at the lines the headset asks for each
  eye, the nearest of the Resolution setting's below (`vr_view_lines`); by default they have that setting's.

| File | What it is |
|---|---|
| `vr.h` | What the rest of the runtime calls: the steps while Vulkan starts (`gfx/vk/device/vk_device.c`) and a frame of the game (`gfx/nvn/host/gfx_present.c`) |
| `vr_loader.c`, `vr_loader.h` | Finds the system's OpenXR runtime (SteamVR, Meta, Monado...) and opens it without Khronos' loader library |
| `vr_view.c`, `vr_view.h` | The immersive view's arithmetic: the head's place in the game's world, the angle that covers both eyes |
| `vr_session.c` | The headset's session, the thread that keeps its rhythm, and the screen's images |

Vulkan stays the game's own: `XR_KHR_vulkan_enable` names the extensions and the GPU, and `pick_device` takes the headset's
GPU before any other. HDR output and frame generation are off while a headset is on. When anything fails, the game goes on in
its window, and the `vr:` lines of the log say why. A minimized window presents nothing, so the headset keeps the last picture.

Try it without a headset: `tools/test/vr_monado.sh OUT_DIR` (Monado's simulated one).
