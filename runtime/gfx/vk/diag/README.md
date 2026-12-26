# runtime/gfx/vk/diag

Back end diagnostics and measurements: frame dump, GPU time per pass and the submit timeline.

At shutdown the completion callbacks drain first, the rtstats workers finish their queued scans and join, and the
shared readback allocator is destroyed before the Vulkan device. Diagnostic buffers never outlive their allocator.

| File | What it is |
|---|---|
| `vk_timeline.c` | `MKW_TRACE_TL=1` (measurement): each frame's submits on a single clock (game, replay, calibrated GPU, fence, waits), one line every 600 frames, and the last frame's big submission part by part (each part's `vkQueueSubmit` and its GPU begin and end) |
| `vk_memreport.c` | `MKW_MEM_REPORT=1` (diagnosis): `VK_EXT_device_memory_report`, the driver's own memory live by object type and heap, a `mem: driver report` line per heap next to `mem: vram os` |
| `vk_dump.c`, `vk_dump_internal.h` | `MKW_DUMP=<frame>`: dumps a frame to PNG (RenderDoc does not capture this back end): passes, draws and dispatches; the header is what the parts share |
| `vk_dump_img.c` | Part of the dump: formats, copy of each image to a buffer and its PNGs |
| `vk_dump_buf.c` | Part of the dump: `MKW_DUMP_BUF`, a buffer range after each pass |
| `vk_dump_draws.c` | Part of the dump: `MKW_DUMP_DRAWS=<from>-<to>` (or an fs hash) copies the first colour target after every draw of passes in the range, splitting and resuming rendering for valid snapshots; `MKW_DUMP_DRAWS_RECT=x,y,w,h` only a rectangle of it; `MKW_DUMP_DRAWS_SKIP=N` leaves the first N draws out (a pass of more than 256 draws in parts); each snapshot line names its vs and fs |
| `vk_rtstats.c` | `MKW_RTSTATS=<N>` (diagnosis): one frame in N (default 60), each pass's targets and each dispatch's storage images are copied out and read on threads of their own; a NaN, an infinity or a constant target is logged once per target and program (`rtstats:` lines), so bugs that render without any error reach the log. Decodes with `vk_dump_img.c`'s formats |
| `vk_addr_report.c` | `MKW_ADDR_REPORT=1` (off by default): the driver's binds and unbinds of GPU addresses (`VK_EXT_device_address_binding_report`) in a ring, so a device fault's address names the buffer, image or memory there, or says it was given back before the fault |
| `vk_crumbs.c` | GPU breadcrumbs, on by default where `VK_AMD_buffer_marker` exists (AMD and current NVIDIA drivers; else `VK_NV_device_diagnostic_checkpoints`) (`MKW_GPU_CRUMBS=0` off, `ab` for its A/B): a start and an end mark around each upload batch, render pass and dispatch; at a device loss, or when the timeline has not moved for 5 s, two fifths of amdgpu's explicit `lockup_timeout` (2 s on the Steam Deck), or 1 s when its timeout is unset or unavailable (`MKW_GPU_HANG_MS`), and the driver reports no loss (`vk_sync.c`; marker words only, NVIDIA checkpoints are readable only after a loss), the log names the last started and finished of each (size, formats, frame, a dispatch's compute program) and every mark between them, up to 200; with `MKW_GPU_CRUMBS_DRAW=1` draws too, with their vertex count or indirect argument addresses; `=list` also logs every mark as it is recorded, so a replay without a hang (`MODES=serial tools/test/replay.sh`) gives the order of the work and its programs |
| `vk_kart_shadow.c` | On by default: the soft-shadow picture under the player's kart (layer 0 of a 128x128x64 R8 array, drawn once a session): what its draw left, what a race load finds there, and its image made or destroyed, as `kart shadow:` lines (#1165) |
| `vk_present_tex.c` | `MKW_TRACE=present`: which of the game's display textures each present shows, how many passes, draws and skipped draws went into it since it was last shown, and `OLD PICTURE` when none did (#1165) |
| `vk_passtime.c` | MKW's own: `MKW_PASS_TIMING`, GPU time by pass size (`=draw`: per program pair); measurement only |
| `vk_cs_hash.c` | `MKW_CS_HASH=<caller>`: hash of each input (storage, indirect arguments, uniforms) of the dispatches from that point of the game, before and after running; cactus flicker diagnostic |
| `vk_ubo_watch.c` | `MKW_UBO_WATCH=<address>`: the uniform block at that address as the replay binds it (the submit's copy) and whether game memory already held something else, once per frame; cactus flicker diagnostic |
