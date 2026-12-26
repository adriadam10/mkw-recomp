#!/usr/bin/env bash
# Replays a capture (MKW_CAPTURE) on lavapipe, Mesa's Vulkan driver on the CPU, with Khronos validation: the back end's
# calls, lifetimes and shaders on a second driver, without touching the GPU.
# Why: a setting that has hung the GPU cannot be tried on it (a hang takes the desktop with it); here an access outside
# memory is a crash of this process, and a race frame's 16 submissions take ~30 s. It also runs on a PC with no usable
# GPU. What it does not show: timing, a real GPU's page faults, and what only that driver does.
# Usage: tools/test/replay_cpu.sh CAPTURE_DIR [NAME]   (output in CAPTURE_DIR/NAME/; other MKW_* pass through)
#        MKW_SPARSE_MIB=1024 tools/test/replay_cpu.sh build/cap/race sp1024
# Needs Mesa's lavapipe (Arch: vulkan-swrast; Debian: mesa-vulkan-drivers), or its ICD file in LVP_ICD, the Khronos
# validation layer and ~10 GB of memory (JOB_MEM, default 9500M). The first run of a capture also builds the pipelines
# (~3 min). Exit code 1 on a crash or a validation error.
set -euo pipefail
cd "$(dirname "$0")/../.."
cap=${1:?usage: replay_cpu.sh CAPTURE_DIR [NAME]} name=${2:-cpu}
icd=${LVP_ICD:-$(compgen -G '/usr/share/vulkan/icd.d/lvp_icd*.json' | head -1 || true)}
[ -n "$icd" ] || { echo "replay_cpu.sh: no lavapipe ICD in /usr/share/vulkan/icd.d (set LVP_ICD)" >&2; exit 2; }
if [ -n "$(find runtime -newer build/mkw \( -name '*.c' -o -name '*.h' -o -name '*.cpp' \) -print -quit)" ]; then
  echo "${0##*/}: runtime/ is newer than build/mkw: build first" >&2; exit 2
fi
out=$cap/$name
rm -rf "$out"; mkdir -p "$out"
status=0
VK_DRIVER_FILES=$icd MKW_VK_VALIDATION=1 MKW_GPU_GUARD=1 JOB_MEM=${JOB_MEM:-9500M} \
  tools/run/job.sh run "replay-cpu-$name" build/mkw --replay "$cap" --out "$out/img" --tag f > "$out/log" 2>&1 || status=1
grep -E "vk caps: .*api" "$out/log" | cut -c1-160 || true
grep -E "^replay:.*presents" "$out/log" || { echo "FAILED: it did not reach the end ($out/log)"; tail -3 "$out/log"; status=1; }
# One line per kind of error: indices and handles out
grep -E "FATAL|vk validation error" "$out/log" | sed -E 's/\[[0-9]+\]/[N]/g; s/0x[0-9a-f]+/H/g' | cut -c1-300 | sort | uniq -c | sort -rn | head -10 || true
if [ -d "$cap/ref" ] && [ -d "$out/img" ]; then
  echo "== against the game's image"; uv run tools/imagen/dircmp.py "$cap/ref" "$out/img" --worst 2
fi
exit $status
