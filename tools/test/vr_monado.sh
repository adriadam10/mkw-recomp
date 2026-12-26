#!/usr/bin/env bash
# The VR theatre (runtime/vr) without a headset: Monado's simulated one, on an X server nobody sees, and a picture of what
# the headset shows. For a change in runtime/vr or in the present, before a player with a headset tries it.
# Usage: tools/test/vr_monado.sh OUT_DIR [mkw's arguments; default --probe-window]
# MONADO: its prefix (built with -DXRT_FEATURE_SERVICE=OFF -DXRT_FEATURE_WINDOW_PEEK=OFF, default scratchpad/monado). SHOT_AT: seconds to the picture (4).
# DISPLAY_NO (77), MKW_STEREO and any other MKW_* pass through.
# Leaves OUT_DIR/log, headset.png (both eyes, as Monado's window shows them) and window.png (the game's).
set -euo pipefail
cd "$(dirname "$0")/../.."
out=${1:?usage: vr_monado.sh OUT_DIR [mkw arguments]}
shift
[ $# -gt 0 ] || set -- --probe-window
monado=$(realpath "${MONADO:-scratchpad/monado}")
json=$monado/share/openxr/1/openxr_monado.json
[ -f "$json" ] || { echo "vr_monado.sh: no Monado in $monado (set MONADO)" >&2; exit 2; }
for t in Xvfb xdotool import; do command -v "$t" >/dev/null || { echo "vr_monado.sh: $t is not installed" >&2; exit 2; }; done
d=:${DISPLAY_NO:-77}
mkdir -p "$out"
Xvfb "$d" -screen 0 2560x1440x24 -nolisten tcp >"$out/xvfb.log" 2>&1 &
x=$!
trap 'kill $x 2>/dev/null || true' EXIT
sleep 1
# Xvfb has no DRI3: Mesa's presents go through the CPU (sw)
env -u WAYLAND_DISPLAY DISPLAY="$d" SDL_VIDEODRIVER=x11 MESA_VK_WSI_DEBUG=sw XR_RUNTIME_JSON="$json" SIMULATED_ENABLE=1 \
  XRT_COMPOSITOR_FORCE_XCB=1 MKW_VR="${MKW_VR:-theater}" build/mkw "$@" >"$out/log" 2>&1 &
game=$!
sleep "${SHOT_AT:-4}"
shot() { # NAME PATTERN
  local id
  id=$(DISPLAY=$d xdotool search --name "$2" 2>/dev/null | tail -1 || true)
  if [ -n "$id" ]; then DISPLAY=$d xdotool windowraise "$id"; sleep 0.3; DISPLAY=$d import -window "$id" "$out/$1.png"
  else echo "no window for $1"; fi
}
shot headset 'Monado'
shot window 'MKW Recomp'
status=0
wait $game || status=$?
grep -E '\bvr:|probe-window:|validation error' "$out/log" | cut -c1-300 || true
exit $status
