#!/usr/bin/env bash
# The ARM64 runtime's --selftest on an x86-64 PC, under qemu's user emulation, with the usual 47 address bits and with
# the 39 of most Android kernels.
#
# Why: no ARM machine here, and every start died on a 39-bit kernel (#1458): this gave the same message in seconds.
# It covers the start and the memory (mem_init, commits, protections), not the graphics: the Vulkan library is a
# stand-in whose calls fail. The game code is a library with one empty function, so no game files are needed.
# Two checks fail under qemu on a healthy build, with 47 bits as with 39 (01/01/2027, v0.1.29 too): «plat_mem_readable
# says yes to a range up to or past 2^64» and «a whole host page read-only and back». Compare the two runs: what only
# the 39-bit one says is the address limit's.
#
# Usage: tools/test/arm_selftest.sh [RUNTIME]   (default build/dist/linux-aarch64/mkw; a release's: app/mkw of its
#          AppImage, with LIBS=its lib folder)
#   needs build/sysroot-aarch64 (tools/build/sysroot.py --arch aarch64; SYSROOT=), clang, lld, llvm-nm and qemu-aarch64
#   (the distribution's qemu-user; QEMU= names another). Exit code 1 when the 39-bit run fails where the 47-bit one does not.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
bin=$(realpath "${1:-$root/build/dist/linux-aarch64/mkw}")
sys=$(realpath "${SYSROOT:-$root/build/sysroot-aarch64}")
qemu=${QEMU:-qemu-aarch64}
command -v "$qemu" >/dev/null || { echo "arm_selftest: no qemu-aarch64 (package qemu-user, or QEMU=)" >&2; exit 2; }
run=$(mktemp -d)
trap 'rm -rf "$run"' EXIT
cp "$bin" "$run/mkw" && chmod +x "$run/mkw"
cc=(clang --target=aarch64-linux-gnu --sysroot="$sys" -O1 -w -shared -fPIC -nostdlib -fuse-ld=lld)

# the runtime loads game code of its own id only: the 16 hex digits build.py compiled into it
id=$(strings -n 16 "$bin" | grep -xE '[0-9a-f]{16}' | grep -v '^0123456789abcdef$' | head -1)
cat > "$run/game.c" <<'C'
#include "gamelib.h"
volatile int g_fnprof;
uint8_t rt_patch_on[RT_MAX_PATCH_SETS];
static void f(Cpu *c) { (void)c; }
static const uint64_t addrs[] = {0x7000000100ull}, count = 1;
static const GuestFn fns[] = {f};
static const RtGameModule modules[] = {{"main", 0x7000000000ull, 0x4000000, addrs, fns, &count}};
static const RtGame game = {.abi = RT_GAME_ABI, .id = RT_GAME_ID, .modules = modules, .nmodules = 1, .version = 190,
                            .fnprof = &g_fnprof, .patch_on = rt_patch_on};
__attribute__((visibility("default"))) const RtGame *mkwgame_tables(void) { return &game; }
C
"${cc[@]}" -march=armv8.2-a+fp16+rcpc+dotprod+crc -DRT_GAME_ID="\"$id\"" -I"$root/runtime/core/boot" \
    -I"$root/runtime/cpu" -I"$root/runtime" -o "$run/mkwgame.so" "$run/game.c"
llvm-nm -D --undefined-only "$bin" | awk '$2 ~ /^vk/ {print "int " $2 "(void) { return -3; }"}' > "$run/vk.c"
"${cc[@]}" -Wl,-soname,libvulkan.so.1 -o "$run/libvulkan.so.1" "$run/vk.c"

libs="$run:${LIBS:+$(realpath "$LIBS"):}$sys/usr/local/lib:$sys/lib/aarch64-linux-gnu:$sys/usr/lib/aarch64-linux-gnu"
declare -A bad
for bits in 47 39; do
    limit=()
    [ $bits = 39 ] && limit=(-R 0x8000000000)
    # MKW_REEXEC=20: a taken range is fatal at once; the process cannot start itself again under qemu
    (cd "$run" && timeout 120 "$qemu" "${limit[@]}" -L "$sys" -E MKW_REEXEC=20 -E LD_LIBRARY_PATH="$libs" \
        ./mkw --selftest) > "$run/$bits.log" 2>&1 && code=0 || code=$?
    echo "== $bits address bits: exit $code"
    grep -E "guest memory:|FAIL|FATAL|selftest:|rror" "$run/$bits.log" || tail -3 "$run/$bits.log"
    bad[$bits]=$(grep -E "FAIL:|FATAL" "$run/$bits.log" | sort; grep -q "^selftest:" "$run/$bits.log" || echo "did not finish")
done
if [ "${bad[39]}" != "${bad[47]}" ]; then
    echo "the 39-bit run differs"
    exit 1
fi
echo "the 39-bit run fails nowhere the 47-bit one does not"
