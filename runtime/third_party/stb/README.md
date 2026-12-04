# runtime/third_party/stb

`stb_image.h` v2.30 from [nothings/stb](https://github.com/nothings/stb) @ 048d2aa5 (MIT or public domain, chosen by
the user: both texts at the end of the file), unchanged. `ui/launcher/mods_browse.cpp` includes it with
`STB_IMAGE_IMPLEMENTATION` and only its JPEG and PNG decoders, for the GameBanana preview pictures.

`stb_vorbis.h` is `stb_vorbis.c` v1.25 from the same repository @ 033efa1b (same licenses, at the end of the file),
unchanged but named `.h`: the build compiles every `.c` under `runtime/`, and this one is meant to be included once.
`ui/pages/get_mods/get_mods_audio.cpp` includes it (no stdio, no push-data API) to decode the Ogg Vorbis previews of
GameBanana's sounds.

| File | What it is |
|---|---|
| `stb_image.h` | The single-header image decoder |
| `stb_vorbis.h` | The single-file Ogg Vorbis decoder (`stb_vorbis.c`, renamed) |
