# runtime/gfx/cap

Frame capture and its replay without the game: what the Vulkan back end receives over a few frames (game memory,
pools, mappings, registered textures and samplers, submits and presents) goes to a file, and `build/mkw --replay DIR`
hands it to the back end again in seconds. One run can take several (`ctl capture DIR` again), each whole.

| File | What it is |
|---|---|
| `cap.h` | Record format and the functions of the three parts |
| `cap_io.c` | The zstd-compressed stream (multithreaded write, record-by-record read) |
| `cap_mem.c` | Game memory: snapshot of the populated pages and, before each record, the ones that changed (hash per page on several threads) |
| `cap_words.c` | `MKW_CAP_WORDS=FILE`: a synchronised replay (`MKW_CAP_SYNC=1`) notes which words of each restored page the CPU wrote, and a late one (`MKW_CAP_LATE=1`) restores those alone: the rest are results its GPU has still to compute. Without it a late replay's picture is not the game's |
| `cap_record.c` | `MKW_CAPTURE=1`: wraps the back end from boot; the capture starts at `MKW_CAPTURE_AT` or with `ctl capture DIR [N]` |
| `cap_replay.c` | `--replay DIR [--out DIR] [--tag NAME]`: serial replay or with `MKW_REPLAY_PAR`, a PNG of each present; with `MKW_TRACE=perf`, the GPU busy time of each frame; `MKW_CAP_SYNC=1` waits for the GPU before the game's memory changes, `MKW_CAP_LATE=1` runs each frame's GPU work once the next one is recorded (`../vk/diag/vk_hold.c`) |

Variables: `MKW_CAPTURE=1` (wrap; without it nothing changes), `MKW_CAPTURE_AT=<present>`, `MKW_CAPTURE_DIR`
(`build/cap/capture`), `MKW_CAPTURE_FRAMES` (2), `MKW_CAPTURE_EXIT=0` (keep playing after capturing).
The populated pages come from `PAGEMAP_SCAN` on Linux and the committed runs (`VirtualQuery`) on Windows, where guest
memory is committed when first touched (`plat_mem_populated`). What only the GPU holds goes
too: texture images written by the GPU (`vk_texture_gpu_content`) and chunks of physical pools (`vk/vk_mem_cap.c`).
An ASTC texture whose image holds decoded texels (RGBA8, BC7 or BC1) goes as that image's own bytes
(`vk_texture_decoded`), since no ASTC blocks can be read back from it; a replay whose image has another format (another
`MKW_ASTC_*` setting or GPU) leaves it out and says so.
`--replay` applies the game's depth mode and shows no window. Frame diagnostics count the replay's own presents:
`MKW_DUMP=3` is a 3-frame capture's last frame, whatever present number its PNG carries.
