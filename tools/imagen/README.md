# tools/imagen

Reading the flight recorder thumbnails (`MKW_FLIGHT`) and frame dumps, and comparing against the reference.

| Script | What it does | Usage |
|---|---|---|
| `sheet.py` | Several pictures on one sheet, each with its name: flight thumbnails every N frames, or any files, cut and scaled | `uv run tools/imagen/sheet.py OUT.png N DIR...`, or `OUT.png --files A.png B.png [--crop WxH+X+Y] [--width W] [--cols N]` |
| `pops.py` | Isolated one-frame jumps (something that appears or goes missing for a single frame: the tree flicker), in 10x10 blocks; not all are bugs (an animated sign jumps too): they are reviewed on a sheet | `uv run tools/imagen/pops.py DIR... [--min N] [--sheet OUT.png] [--ab build/run/NAME.frames.tsv]` (`--ab`: jumps per `MKW_AB` block; every frame keeps its thumbnail only in a run started with `MKW_FLIGHT_THUMBS=1`) |
| `thumbcut.py` | Frames where the thumbnail goes from black to having an image or back | `uv run tools/imagen/thumbcut.py DIR` |
| `maxlum.py` | Brightest pixel (0-255) of one image: `watch.sh` calls 10 or less black | `uv run tools/imagen/maxlum.py PNG` |
| `thumbstat.py` | Maximum and mean luminance of the last thumbnail of each dump | `uv run tools/imagen/thumbstat.py DIR` |
| `vsref.py` | A capture against its reference (a romfs video through ffmpeg or a console image): the most similar frame, mean error, the worst piece and where it is, the error if sRGB were applied twice, and the two stacked | `uv run tools/imagen/vsref.py CAPTURE REF [--out X.png]` |
| `pieces.py` | The worst square of a picture against another's, for `vsref.py` and `dircmp.py`: a small fault does not move a frame's mean | a module |
| `clip_pops.py` | The same in a player's clip, with the camera moving and for each view of a split screen: the frames with the most cells that nothing around them looks like in the frame before nor in the one after (#1535: every tree of one view gone for one frame); coins and explosions come up too, the sheet tells them apart | `uv run tools/imagen/clip_pops.py CLIP [--views 1\|2\|4] [--top N] [--sheet OUT.jpg]` |
| `fg_check.py` | Frame generation without the game: the frame `mkw --probe-framegen` makes between A and C against the real B (three consecutive frames from `MKW_SHOTS`), or a picture moved by a known shift under a still box; PSNR of the made frame, the plain blend and A held, over the whole frame and where it moves, and a sheet | `uv run tools/imagen/fg_check.py A.png B.png C.png` or `--synthetic IMG [--shift 24,6]` |
| `dircmp.py` | Two folders of captures of the same frames (two runs, a switch on and off): mean error of each frame and of its worst piece, median, the worst by that piece and their pairs stacked with the difference; also our frames against the console's or an emulator's, under the same names | `uv run tools/imagen/dircmp.py A B [--worst N] [--out DIR]` |
