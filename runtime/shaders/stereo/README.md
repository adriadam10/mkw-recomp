# runtime/shaders/stereo

Stereoscopic 3D (`gfx/vk/exec/vk_stereo.c`).

| File | What it does |
|---|---|
| `st_depth.comp` | Counts the left eye's depth buffer by distance, for the automatic convergence (`vk_stereo_depth.c`) |
