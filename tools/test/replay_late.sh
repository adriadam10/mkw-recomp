#!/usr/bin/env bash
# The picture with the game a frame ahead of the GPU (MKW_FENCE_LATE), judged without the game: late replays of a capture
# (MKW_CAP_LATE, runtime/gfx/vk/diag/vk_hold.c) each compared with a synchronised one. Why several: what depends on the
# order the GPU's atomics took shows in some only (bushes in 3 of 6, 02/01/2027). The synchronised replay also notes which
# words the CPU wrote (MKW_CAP_WORDS, runtime/gfx/cap/cap_words.c), and the late ones restore those alone: without it they
# are drawn with results the GPU had still to compute. It is made again when it is older than the binary.
# Usage: tools/test/replay_late.sh CAPTURE_DIR NAME [N=3] [VAR=V...]   (pictures in CAPTURE_DIR/NAME-1..N; VAR for the late ones)
set -euo pipefail
cd "$(dirname "$0")/../.."
cap=${1:?usage: replay_late.sh CAPTURE_DIR NAME [N] [VAR=V...]} name=${2:?a name for the late replays} n=${3:-3}
shift $(($# < 3 ? $# : 3))
words=$cap/cpu.words sync=$cap/late-sync bin=${REPLAY_BIN:-build/mkw}
export MKW_MEMORY=${MKW_MEMORY:-mirror} MKW_SHADOW=0 MKW_UDMABUF=1 MODES=par COMPARE=0
if [ ! -s "$words" ] || [ "$bin" -nt "$words" ]; then
  MKW_CAP_SYNC=1 MKW_CAP_WORDS=$words tools/test/replay.sh "$cap" "${sync##*/}" >&2
fi
for i in $(seq 1 "$n"); do
  out=$cap/$name-$i
  env MKW_CAP_LATE=1 MKW_CAP_WORDS="$words" "$@" tools/test/replay.sh "$cap" "$name-$i" >&2
  echo "$name-$i: $(uv run tools/imagen/dircmp.py "$sync/par" "$out/par" --worst 2 --out "$out/cmp" | grep -E 'median|worst by' | paste -sd' ')"
done
grep -hE 'MKW_CAP_WORDS|sent early by|left to the GPU, ' "$cap/$name-1/par.log" | cut -c1-400 || true
