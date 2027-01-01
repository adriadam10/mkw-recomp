# runtime/core/presence

Discord Rich Presence: while the game runs, the player's Discord profile shows it, the time played and what the player
is doing, in English ("Playing Mario Kart World", "Time Trial", "Moo Moo Meadows"). Off by default (the player's Discord friends see it), `MKW_DISCORD` (Settings > General) turns it on live; `MKW_DISCORD_APP` names another Discord
application. It talks only to the Discord desktop client on the same machine, through its local pipe, with frames
written here from Discord's own description of the protocol: no SDK, no library, nothing over the network. Without
Discord it retries every 15 s and never makes the game wait. `--probe-discord` checks it without the game.

A plugin that shows a Discord status of its own (an online mod's, richer than this one) holds this one off through the
`presence` extension (`runtime/plugin/mkw_presence.h`, `step_aside`): while any plugin holds it, the thread acts as if
`MKW_DISCORD` were off (it clears the activity, closes the pipe and does not connect again) and Settings > General greys
the row out with a note; once every plugin let go it follows `MKW_DISCORD` again. The player's setting is never
written. The log says each change once (`discord: a plugin (<mod>) shows its own Discord status; the runtime's steps
aside`, `... the runtime's is back`).

| File | What it is |
|---|---|
| `presence.c`, `presence.h` | The presence thread (connection, handshake, `SET_ACTIVITY`), the game's phase from the files it opens (`fs_host.c`), and the plugins' holds (`presence_step_aside`, `presence_held`: a bit per plugin slot) |
| `course_names.c`, `course_names.h` | The game's own English course names, read once from the player's texts (`Mals/USen/MsgMain.msarc`) |
