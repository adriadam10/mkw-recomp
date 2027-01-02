# runtime/ui/pages/home

The home: Play, the panels beside it, the small buttons, the top bar and the hint bar.

| File | What it is |
|---|---|
| `home.cpp` | `pages::home` (declared in the shell's `shell_view.h`): the player's chip, the update on offer and the mods' cards and side entries as chips at the top, Play's panel over the left half (the resolution and the frame rate the player set under it, their own picture behind it when they chose one) with the chequered flag at its edge, the panels beside it (Mods with how many are on, Get Mods, Settings, Game files with their state), the state line (the game files, the GPU, the last run's end), the small buttons (the mods' icons, What's new, Tools, Fullscreen, Quit), and the mods' shortcuts in the hint bar (a mod's `Y` entry with its count: the button, a click or a tap opens its page, as a drawer when the page is one; the home has no use of its own for Y and X). The mods' items come from the UI registry (`mkw_ui.h` home items); nothing about any mod is written in it. Test: `tests/runtime/ui/shell` |
