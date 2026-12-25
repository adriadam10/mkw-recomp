# Stereoscopic 3D

Optional, off by default. Settings in `mkw.ini` (section `[display]`), in the launcher's settings and in the F1 menu, at
the end of the Screen tab. All of them change live, but for `leiasr` on Windows, which has to be the setting when the game
starts: the menu says so when it is chosen later.

| Setting | Values | What it does |
|---|---|---|
| `stereo` | `off`, `sbs`, `sbs-full`, `ou`, `ou-full`, `leiasr` | How the two pictures reach the display. `sbs` and `ou` put them side by side or one over the other, each squeezed to half the screen, as 3D TVs and glasses take them; `-full` keeps each picture's own shape, for a window twice as wide or high. `leiasr`: glasses-free displays with eye tracking (below) |
| `stereo_strength` | `0`..`300` | How strong all of it is, in front of the screen and behind: scales the parallax (how far apart a thing is in the two pictures) of every distance alike. 50 by default |
| `stereo_depth` | `0`..`300` | How much depth the course has beside the kart (below). 100 by default; 50 has the kart at the screen's plane, 0 is a flat picture a little behind the screen |
| `stereo_auto` | `1`, `0` | Automatic convergence (below). On by default |
| `stereo_convergence` | `25`..`400` | In percent: which distance lies at the screen's plane. With automatic convergence it scales what that finds, else it scales a fixed 8 units |
| `stereo_swap` | `0`, `1` | Swaps the eyes |
| `stereo_act` | `auto`, `off`, `static`, `dynamic` | LeiaSR: the runtime's anti-crosstalk. `auto` leaves it as the display's own software has it |
| `stereo_contrast` | `50`..`100` | LeiaSR: less contrast leaves the anti-crosstalk room to work in very bright and very dark places |

## How a frame is drawn

The game knows nothing of it: it records one frame from one camera, and the renderer replays the part that depends on
the camera a second time (`runtime/gfx/vk/exec/vk_stereo.c`), first the whole left eye, then the whole right one.

- Shadow maps, simulations, probes and everything else without the camera are drawn once and shared.
  `vk_stereo_dep.c` follows which pass reads what and has the right eye repeat only what differs, and what a second view
  in the same memory has written over (split screen; Free Roam's map: the list of the trees to draw).
- Each eye reads its own copy of the shaders' constants, with the camera's numbers changed wherever they occur
  (`vk_stereo_cam.c`): the screen-space shadows, light clusters, fog, reflections and ambient occlusion rebuild positions
  from the depth buffer, and with one camera for both eyes they would be in the wrong place in each. The soft shadows
  under karts and items are boxes drawn onto the scene's depth, with the camera multiplied into each box's own matrix and
  its inverse in a storage buffer: `st_boxes` finds and changes those (40 of them in a race with 24 karts).
- The HUD and the menus have no camera, so they lie at the screen's plane.
- Each eye has the resolution of the 2D picture. DLSS and FSR keep a history for each eye.
- The game leaves out what is beyond the sides of its own camera's view, and each eye sees further to one side: up to
  15 % of the picture's width would lack things there. `runtime/core/boot/stereo_cull.c` moves the sides out to
  where either eye sees before the game tests its objects (1.9.0 only; the log says so on another version), from the
  first picture in 3D on: without 3D the game's own function stays. No cost
  measured (23/12/2026: 5.7 ms of GPU time with it and without, at 100 and at 300).
- What is nearer than the camera's near distance is cut away. The camera keeps far enough from walls for that not to show,
  an eye beside it does not: solid things are not cut in 3D (`vk_st_keeps_near`), but for those with a depth offset (a
  road's painted lines), which would lie over the kart. An eye may still end up inside a wall at
  a high depth without automatic convergence; it then sees the wall's inside.
- Water mirrors its surroundings from a cube map, by the direction from the eye, and a wave turns that direction by twice its
  own slope: with the eyes as far apart as a high strength puts them, water near the kart showed each eye another part of
  the sky, which cannot be joined (Free Roam in the lake of Faraway Oasis at a strength of 100, 23/12/2026: a third of its
  48-pixel patches were alike in both eyes, against all of the scenery). So the water's fragment programs, twelve told by
  their keys on 1.9.0, read the camera's position from a copy in which the eyes are no further apart than a far parallax of
  0.8 % allows (`st_mirror_eye`; `MKW_STEREO_MIRROR=0`: the eyes' own places). Up to a strength of 20 nothing changes.
- In a mirrored race the game draws the course as it is and turns the finished picture round, under the HUD. The eyes change
  places then (`turns_round`), else all depth would be inside out: the horizon in front, the kart behind.

**Strength and depth** (`st_rig` in `vk_stereo_auto.c`). What is `d` away has the parallax `far * (1 - screen / d)`, `screen`
being the distance at the screen's plane. Parallel cameras give most of that to what is near: with the kart (4.5 units away)
at the screen, the first 10 units of a race's view take 70 % of the parallax between the road's near edge and the horizon and
all that is beyond 20 units takes 15 %, though half of the picture is further than 11 units and a quarter further than 45
(23/12/2026). No setting can change those shares, only what they are shares of, and at what distance it is centred:

- `stereo_strength` changes `far` alone, so everything grows, in front and behind.
- `stereo_depth` moves the eyes apart and the screen's plane back: at 100 there is twice the parallax between any two
  distances that 50 has, at 200 four times. Three quarters of what it adds goes into the screen, a quarter comes out: the
  far distance goes from 1 to 1.75 times the strength's parallax, the kart comes out by a quarter of it.

| | far, strength 50 | far, strength 100 | kart, strength 100 |
|---|---|---|---|
| depth 50 | 2 % of the width | 4 % | 0 |
| depth 100 | 3.5 % | 7 % | 1 % out |
| depth 200 | 6.5 % | 13 % | 3 % out |

On a LeiaSR display it is 60 % of that. The far distance stops at 15 % (9 %). On a big screen the eyes cannot meet once the
parallax is wider than they are apart (about 6.5 cm): distant things are then seen double, and the strength has to go down.

**Automatic convergence.** A compute shader counts the left eye's depth buffer by distance, and `vk_stereo_auto.c` puts the
near part of the picture (the kart in a race, the driver in a close-up) at the plane `stereo_depth` starts from. Where
nothing is far away (a tunnel, a room) the far distance's parallax would go unused, and the picture is shown up to twice as
deep. It follows a moving view slowly. A camera cut is told from the camera itself: the depth is taken back until the new view has been measured, a
frame or two later, then the convergence jumps to its place. In split screen every player's view has its own.

**What it costs.** Uncapped at 3840x2160 per eye on an RTX 5090 (24 karts, 21/12/2026): 5.7 ms of GPU time a frame
against 3.6 ms in 2D (1.6 times), 78 fps against 98. Less than double, because shadow maps and simulations are shared.

**Turned off.** The eyes' pictures and what the upscalers kept for the right eye are freed once the GPU is done with them.

**With other settings.** Frame generation is off in 3D. HDR works with every output but `leiasr`, whose runtime takes 8-bit
pictures. Screenshots of a `leiasr` picture show the left eye.

## Glasses-free displays (LeiaSR)

Acer SpatialLabs and Samsung Odyssey 3D displays follow the viewer's eyes and need the two pictures woven into the pattern
under their lens. The display's own software does that; it is not part of this game and is loaded only with
`stereo = leiasr`. The game shows the 2D picture until it is ready, when it is missing, and when the window is on another
display; the menu says which.

- The weaver draws with Direct3D on Windows. Vulkan's extensions for sharing images with it are asked for only when the
  game starts with `leiasr`. The two APIs wait for each other through one fence, and only for what the other has accepted:
  when a submission fails on either side, the picture is flat and the weaver is made anew, three times at most.
- **Windows**: found in `Program Files` under `LeiaSR`, `Acer\SpatialLabs`, `Samsung\Odyssey3D` or `Simulated Reality`,
  else on `PATH` (`runtime/gfx/nvn/host/leia_win.c`). Tested with 1.34.10.
- **Linux**: `libLeiaSR_runtime.so` from [LeiaInc/LeiaSR-Runtime](https://github.com/LeiaInc/LeiaSR-Runtime)
  (`leia_linux.c`). **Not run on a display yet.** On Wayland only in full screen, as a window does not know its place there.

**Crosstalk** (one eye seeing a little of the other's picture):

- The pictures are woven in linear light, as light mixes on the panel. Of the measures here this one matters most.
- The eyes' position is read as late as the runtime allows (late latching; the log says whether it is on).
- The depth is 60 % of the other outputs' at the same setting, as a ghost's distance grows with it.
- `stereo_act` and `stereo_contrast` give the player the runtime's own controls.

## Checks

- `MKW_STEREO_STRENGTH=0` draws two equal eyes: with `MKW_STEREO=sbs-full` a replayed capture (`mkw --replay`) must give
  the 2D picture in both, and any difference is a pass that the right eye should have repeated. `MKW_CAP_SYNC=1` makes replays repeatable.
  (Split screen, 21/12/2026: a few hundred pixels of a player's view are 1 or 2 of 255 levels off.)
- `MKW_STEREO_LOG=1` logs the convergence of each view, its far parallax and what the right eye repeats.
- `MKW_STEREO_CULL=0` leaves the game's view volume, `MKW_STEREO_NEAR=0` the cut at the near distance. Standing still in Free
  Roam at 300, a bush at the outer edge of one eye's picture comes and goes with the first.
- `tests/runtime/core/boot/test_stereo_cull.py` (what either eye sees is inside the volume),
  `tests/runtime/gfx/vk/exec/test_vk_stereo.py` (camera arithmetic, automatic convergence), `test_vk_stereo_dep.py` beside it
  (what the right eye repeats),
  `tests/runtime/gfx/nvn/host/test_gfx_eyes.py` (layouts), `test_gfx_leia.py` beside it (the order between Vulkan and
  Direct3D).
