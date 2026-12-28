#!/usr/bin/env bash
# Pictures of a stretch of menus: a run with a press script, a shot every STEP seconds once the game enters a screen (a
# sequence node), all on one sheet, and the screens it went through. The way there goes at turbo speed.
# Why: written by hand four times in a day (28/12/2026, #1418), each wrong in its own way: the shots began before the
# game did, a press led into another menu unseen, the run's time limit cut it before the screens it was for.
# Usage: MKW_RUN_WHY=... MKW_RUN_NEED=... tools/run/screens.sh NAME PRESSFILE NODE [SHOTS] [LAST]
#        SHOTS (40), STEP=0.8 seconds apart; LAST: a node it must reach, exit 1 if not. SECS=400 is the run's limit. The
#        MKW_* of the run (MKW_ASPECT, MKW_VIRTUAL_PADS, MKW_RUN_BIN...) pass through. A few minutes: in the background
# Out:   build/run/NAME-shots/NNN.png and build/run/NAME-sheet.png
set -euo pipefail
n=${1:?usage: screens.sh NAME PRESSFILE NODE [SHOTS] [LAST]} press=${2:?no press script} from=${3:?no node} shots=${4:-40} last=${5:-}
[[ $n =~ ^[A-Za-z0-9_-]+$ ]] || { echo "screens: NAME is letters, digits, - and _" >&2; exit 2; }
[ "$press" = none ] || press=$(realpath -e "$press")
cd "$(dirname "$0")/../.."
dir=${MKW_RUN_DIR:-$PWD/build/run} log=${MKW_RUN_DIR:-$PWD/build/run}/$n.log out=${MKW_RUN_DIR:-$PWD/build/run}/$n-shots
rm -rf "$out"; mkdir -p "$out"
export MKW_INPUT_SCRIPT=$press MKW_SEQ_WATCH=1 MKW_SEED=${MKW_SEED:-1} MKW_SKIP_MOVIES=${MKW_SKIP_MOVIES:-1}
export MKW_FRAMEGEN=${MKW_FRAMEGEN:-off} MKW_TURBO=${MKW_TURBO:-on}
tools/run/live.sh "$n" "${SECS:-400}" | tee "$out/run.txt"
grep -q " up (live" "$out/run.txt" || exit 1
ctl() { timeout 10 tools/run/ctl.sh "$n" "$@" < /dev/null; }
end=$((SECONDS + ${SECS:-400}))
until grep -aq "seq: enter $from " "$log" 2>/dev/null; do
    if [ $SECONDS -ge $end ] || { [ $SECONDS -gt $((end - ${SECS:-400} + 15)) ] && ! ctl frame > /dev/null 2>&1; }; then
        echo "screens: the run ended before $from; it had got to:" >&2
        grep -aoE "seq: enter [A-Za-z0-9_]+" "$log" | tail -5 >&2
        ctl stop > /dev/null 2>&1 || true
        exit 1
    fi
    sleep 0.5
done
ctl set MKW_TURBO off > /dev/null 2>&1 || true
for ((i = 0; i < shots; i++)); do
    ctl shot "$out/$(printf %03d "$i").png" > /dev/null 2>&1 || { echo "screens: the run ended after $i shots" >&2; break; }
    sleep "${STEP:-0.8}"
done
sleep 1   # the last shot's file
ctl exit > /dev/null 2>&1 || true
rm -f "$out"/*-s.png   # the 1280 copies: the sheet scales the whole ones
uv run tools/imagen/sheet.py "$dir/$n-sheet.png" --files "$out"/*.png --cols 4
echo "screens from $from on:"
grep -aoE "seq: enter [A-Za-z0-9_]+" "$log" | awk -v f="$from" '$3 == f {on = 1} on && !seen[$3]++ {print "  " $3}'
echo "$(find "$out" -name '*.png' | wc -l) shots in $out, all in $dir/$n-sheet.png"
[ -z "$last" ] || grep -aq "seq: enter $last " "$log" || { echo "screens: it never reached $last" >&2; exit 1; }
