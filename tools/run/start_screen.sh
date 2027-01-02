#!/usr/bin/env bash
# Drives the start screen alone with the keyboard and takes pictures of it: a copy of build/mkw in a folder and a HOME
# of its own, on a screen nobody sees (Xvfb). Nothing of the player's is touched: their mkw.ini, saves, Steam, desktop.
#
# Why: MKW_LAUNCHER_SHOT shows a page but ignores the input, so what a button does (another game folder, which starts
# the program again; Add to Steam) could only be tried by hand, on the real settings.
#
# Usage: tools/run/start_screen.sh [--classic] [--keep] [--ready] DIR STEP...
#   --ready  as if the game were set up (its library by name only: Play would not start it), for the pages that ask for it,
#          such as Mods: 02/01/2027, ten starts to see one question of that page
#   DIR    where the copy, the HOME, log.txt and NAME.png go, kept between runs with --keep (else emptied first when it
#          is one of ours); DIR/home has a pretend Steam profile, DIR/other an empty folder to choose
#   STEP   key:KEY[,KEY...]  press them one by one (xdotool names: Down, Return, Escape, BackSpace, x)
#          type:TEXT         type it
#          wait:SECONDS
#          shot:NAME         DIR/NAME.png
# Example (Game files, Choose game folder): tools/run/start_screen.sh scratchpad/tmp/ss \
#   key:Right,Right,Return wait:1 key:Down,Return wait:1 shot:explorer
# Environment variables (MKW_LANG=en, MKW_GPU_NAME=none...) reach the program. Needs Xvfb, xdotool and ImageMagick.
set -euo pipefail
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ui=native keep='' ready=''
while [[ ${1-} == --* ]]; do
    case $1 in
    --classic) ui=classic ;;
    --keep) keep=1 ;;
    --ready) ready=1 ;;
    *) echo "unknown option $1" >&2; exit 2 ;;
    esac
    shift
done
[[ $# -ge 2 ]] || { sed -n '2,20p' "$0"; exit 2; }
for need in xvfb-run xdotool import; do command -v "$need" >/dev/null || { echo "$need is missing" >&2; exit 1; }; done
if [[ -z ${START_SCREEN_INSIDE-} ]]; then
    mkdir -p "$1"
    dir=$(cd "$1" && pwd)
    shift
    if [[ -z $keep && -e $dir/.start-screen ]]; then rm -rf "${dir:?}"/{build,home,other,.start-screen,log.txt} "$dir"/*.png
    elif [[ ! -e $dir/.start-screen && -n $(ls -A "$dir") ]]; then echo "$dir is not empty and not ours" >&2; exit 1; fi
    touch "$dir/.start-screen"
    mkdir -p "$dir/build" "$dir/home/.steam/steam/userdata/12345" "$dir/other"
    bin=$root/build/mkw
    [[ -e $bin ]] || bin=$root/build/dist/linux/mkw   # a worktree's: tools/build/wt.py build
    bin=$(realpath -e "$bin")
    cp --reflink=auto "$bin" "$dir/build/mkw"
    rm -rf "${dir:?}/build/lib"
    [[ ! -d ${bin%/*}/lib ]] || cp -a "${bin%/*}/lib" "$dir/build/lib"   # found beside the program ($ORIGIN/lib)
    if [[ -n $ready ]]; then
        main=$(dirname "$(git -C "$root" rev-parse --path-format=absolute --git-common-dir)")
        game=$root/game
        [[ -e $game ]] || game=$main/game
        ln -sfn "$game/romfs" "$dir/build/romfs"
        ln -sfn "$game/exefs" "$dir/build/exefs"
        touch "$dir/build/mkwgame.so"
        (cd "$root" && PYTHONPATH=tools/build uv run --quiet python -c 'import build; print(build.game_id(False))') >"$dir/build/mkwgame.id"
    fi
    for d in tools .venv recomp; do ln -sfn "$root/$d" "$dir/$d"; done   # the setup's tools, as a source checkout has them
    export START_SCREEN_INSIDE=1
    opts=(); [[ $ui == classic ]] && opts+=(--classic)
    exec xvfb-run -a -s "-screen 0 1280x720x24" "$0" "${opts[@]}" "$dir" "$@"
fi
dir=$1
shift
export HOME=$dir/home XDG_DATA_HOME=$dir/home/.local/share XDG_CONFIG_HOME=$dir/home/.config
export SDL_VIDEO_DRIVER=x11 SDL_RENDER_DRIVER=software MKW_UI=$ui MKW_WHEEL=0
unset WAYLAND_DISPLAY MKW_BACKGROUND_WINDOW MKW_ASSUME_FOCUS
cd "$dir"
build/mkw --launcher >log.txt 2>&1 &
mkw=$!   # starting again (another game folder) keeps the process
trap 'kill "$mkw" 2>/dev/null; sleep 0.5; kill -9 "$mkw" 2>/dev/null || true' EXIT   # before Xvfb goes
focus() {   # no window manager here, and a program started again has another window
    local window
    for _ in $(seq 100); do
        window=$(xdotool search --onlyvisible --name "Mario Kart World" 2>/dev/null | head -1) || true
        if [[ -n $window ]] && xdotool windowmove "$window" 0 0 windowfocus "$window" 2>/dev/null; then return; fi
        sleep 0.1
    done
    echo "no window; log.txt ends:" >&2
    tail -5 log.txt >&2
    exit 1
}
focus
sleep 3   # its first seconds (the fonts, the home's tiles coming in) lose presses
for step in "$@"; do
    what=${step#*:}
    case $step in
    key:*) focus; for k in ${what//,/ }; do xdotool key --delay 80 "$k"; sleep 0.45; done ;;   # held for a few frames, or it is missed
    type:*) focus; xdotool type --delay 60 "$what" ;;
    wait:*) sleep "$what" ;;
    shot:*) import -window root "$what.png"; echo "$dir/$what.png" ;;
    *) echo "unknown step $step" >&2; exit 2 ;;
    esac
done
grep -E "launcher:|tools:|cfg: (read|game dir)" log.txt || true
