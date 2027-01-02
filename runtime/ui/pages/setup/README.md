# runtime/ui/pages/setup

The game files' setup page.

| File | What it is |
|---|---|
| `setup_view.h`, `setup_view.cpp`, `setup.cpp` | `pages::setup`: first run and "set up again": the copy (folder, .nup, .nx picked in the file explorer, the copies found), how the RomFS is kept, the setup's steps with progress, its failure and end; why no GPU here can run the game (`ui/launcher/launcher_gpu.h`); Choose game folder, in the same explorer, which starts the start screen again with it |
