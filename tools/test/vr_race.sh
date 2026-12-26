#!/usr/bin/env bash
# A race seen through a VR headset nobody wears: Monado's simulated one, whose head sways, on an X server nobody sees. For what a
# replay does not run (the head turns the game's camera), with pictures of both eyes and of the game's window every few seconds.
# Usage: tools/test/vr_race.sh NAME [MKW_X=Y...]   (a time trial on the spot, or RACE_GP=1: a Grand
# Prix that drives itself; MKW_VR=immersive unless given)
# MONADO: its prefix, as in vr_monado.sh. RACE_SECS (40): the run's length from the course's load on; SHOT_AFTER (10): seconds from
# there to the first picture, past the game's own camera round the start; SHOTS (7).
# Leaves scratchpad/NAME/head<n>.png and win<n>.png, and what tools/run/race.sh leaves (build/run/NAME.log, .json).
set -euo pipefail
cd "$(dirname "$0")/../.."
name=${1:?usage: vr_race.sh NAME [MKW_X=Y...]}
shift
monado=$(realpath "${MONADO:-scratchpad/monado}")
json=$monado/share/openxr/1/openxr_monado.json
[ -f "$json" ] || { echo "vr_race.sh: no Monado in $monado (set MONADO)" >&2; exit 2; }
for t in Xvfb xdotool import; do command -v "$t" >/dev/null || { echo "vr_race.sh: $t is not installed" >&2; exit 2; }; done
out=scratchpad/$name
mkdir -p "$out"
d=:${DISPLAY_NO:-79}
Xvfb "$d" -screen 0 2560x1440x24 -nolisten tcp >"$out/xvfb.log" 2>&1 &
x=$!
shots=
trap 'kill $x $shots 2>/dev/null || true' EXIT
sleep 1
export DISPLAY=$d SDL_VIDEODRIVER=x11 MESA_VK_WSI_DEBUG=sw XR_RUNTIME_JSON=$json SIMULATED_ENABLE=1 XRT_COMPOSITOR_FORCE_XCB=1
export MKW_VR=${MKW_VR:-immersive}
export MKW_RUN_NEED=${MKW_RUN_NEED:-"screen: the headset turns the game's camera, which a replay does not run"}
export MKW_RUN_WHY=${MKW_RUN_WHY:-"The race around the player in both eyes, near things further apart than far ones, nothing missing at the sides, the HUD on its panel; the same picture twice or the flat screen means the head or the eyes do not reach the frame"}
unset WAYLAND_DISPLAY
shot() { # FILE PATTERN
  local id
  id=$(xdotool search --name "$2" 2>/dev/null | tail -1 || true)
  if [ -n "$id" ]; then xdotool windowraise "$id" && sleep 0.3 && import -window "$id" "$1" || true; fi
}
(
  for _ in $(seq 240); do
    grep -q "race: in a race" "build/run/$name.log" 2>/dev/null && break
    sleep 1
  done
  sleep "${SHOT_AFTER:-10}"
  for i in $(seq "${SHOTS:-7}"); do
    shot "$out/head$i.png" Monado
    shot "$out/win$i.png" 'MKW Recomp'
    sleep 1.5
  done
) &
shots=$!
status=0
[ -n "${RACE_GP:-}" ] || export RACE_TT=1
env "$@" RACE_SECS="${RACE_SECS:-40}" tools/run/race.sh "$name" || status=$?
grep -E "\bvr:|fpcam: the headset|vk_stereo: (a scene|the HUD|the picture)|FATAL" "build/run/$name.log" | cut -c1-220 || true
exit $status
