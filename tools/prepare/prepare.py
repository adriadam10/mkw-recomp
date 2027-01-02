"""Set the game up on the player's machine from their own copy: check it, copy it, build the game code, translate the
shaders into the player's chosen installation folder.

Why: nothing of the game ships with the port. The start screen (runtime/ui/launcher/launcher.cpp) runs this with the Python of
the player's package and shows its progress; the same steps run from a source checkout with the system's tools. The
order follows totk-pc-recomp's installer (docs/installer.md, MIT): check before writing, one key per step so a
cancelled or failed run resumes from the last finished step.

Steps, into --game (by default the folder of mkw / mkw.exe):
  check     exefs/main is a version of MKW the port knows (NSO build id, recomp/versions.py: 1.0.0, 1.8.0, 1.9.0), the RomFS
            has at least 95 % of that version's files (1.0.0: 205 660)
  exefs     exefs/ copied (40 MB)
  romfs     romfs/ copied (23 GB), or --romfs link: its path written to mkw.ini (romfs = ...)
  generate  recomp/gen.py: the game code as C, in <game>/setup-work
  compile   that C with the package's zig (or clang) into mkwgame.so / mkwgame.dll
  shaders   the C translator compiled (sm86/native, into sm86/native/; if it cannot be, the SM86 spec the Python one
            needs, built from NVIDIA's nvdisasm by sm86/spec/spec.py), then tools/shaders/extract.py and translate.py
            into spirv/
  warm      mkw --prewarm, without the game: the shader libraries of every program pair of the copy into the driver's
            pipeline cache for the first start
  cleanup   setup-work removed but its obj/, zig-cache/ and shaders/: the next update compiles only the chunks whose C
            changed (gamecode.py), zig does not build its libc again, and extract.py writes only new programs

The copy is loose exefs/ and romfs/ folders, or a .nup package (the Switch 2 dump format, nup.py): --source names the
package file itself. From a package, exefs/ is extracted, romfs/ extracted (copy) or the package itself
linked (the runtime reads its RomFS in place).

Output: one event per line on stdout, for the start screen: "step <name>", "progress <done> <total>", "skip <name>",
"done", "error <code> <detail>". Exit codes: 0 done, 1 failed, 2 bad command line. The start screen shows its own
translated text per code with the detail inside: source (no earlier setup to repeat), moved (the last setup's folder,
gone: moved or renamed, #188; a copy's game folder stands in for it, #501), nogame (the folder, without exefs/main and romfs/), encrypted (exefs/main, not an NSO), version (main's build id), romfs (its file count), failed
(a tool's English message) and io (the system's); logs/setup.log gets the English message whole.

Usage: python prepare.py --source DIR|FILE.nup --game DIR [--runtime DIR] [--romfs copy|link] [--jobs N]
                         [--target linux|windows] [--next --port VER]
--recomplauncher with --romfs copy reports fractional progress, marks a completed Easy Setup and ends a failed one with
its reason in words, as wrong-input when it is the copy of the game.
Without --source (the launcher after an update, runtime/ui/launcher/launcher_update.cpp): the copy and the RomFS mode of the last
setup in --game, from its setup-state.json; only the steps whose key changed run again.
--next (an update while the player keeps playing): the outputs the game reads go to <game>/setup-next/, warm's caches
too, and cleanup waits; the next run without --next of that --port version moves them into place first (nextsetup.py).
"""

import faulthandler
import itertools
import sys
from pathlib import Path


STALL_S = 120


def keep_next_log(logs: Path) -> None:
    """The setup.log of an update set up beside (--next) kept as setup-next.log: the swap run that follows wrote over
    it, and no player's report could say what their update spent its time in."""
    log = logs / "setup.log"
    try:
        with log.open(encoding="utf-8", errors="replace") as f:
            beside = any(ln.startswith("setup: ") and " --next" in ln for ln in itertools.islice(f, 40))
        if beside:  # out of the with: Windows renames no open file, so there it was never kept
            log.replace(logs / "setup-next.log")
    except OSError:  # none yet, or in use: the log itself matters more
        pass


def _early_log() -> bool:
    """logs/setup.log opened before anything else runs, and after two minutes without an event the Python stack of
    each thread written to it: a setup that sat at 0 % CPU before writing a line left no log at all, so nothing said
    where it waited (#251, Windows, 0.1.10). Each event restarts the wait (machine.emit). Rewritten at every setup;
    main() keeps writing to the same file. True when the log is open."""
    try:
        game = Path(sys.argv[sys.argv.index("--game") + 1]).absolute()  # as main()'s, so it keeps this file
        (game / "logs").mkdir(parents=True, exist_ok=True)
        keep_next_log(game / "logs")
        sys.stderr = open(game / "logs/setup.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    except ValueError, IndexError, OSError:
        return False
    print(f"setup: started, Python {sys.version.split()[0]}, {sys.executable}", file=sys.stderr)
    faulthandler.dump_traceback_later(STALL_S, repeat=True, file=sys.stderr)
    return True


_LOGGED = _early_log()

import argparse  # noqa: E402
import hashlib  # noqa: E402
import http.client
import json
import os
import re
import shutil
import threading
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]  # the repository, or the package's setup/src
sys.path.insert(0, str(ROOT / "tools/build"))
import build  # (GEN_FLAGS, module_glue, game_id: the same game code as build.py --dist)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gamecode import RECORDS, DamagedSource, MissingSource, compile_game, cpu_level, reusable
from gamesource import check, checked_beside, is_nx, loose_romfs, note_checked, package_key, unpack, verify_package
from warmstep import gpu_beside, gpu_key, warm
import seqnodes  # (the phase table Straight to presses through the menus by)
from gamecopy import (
    BUILD_BYTES,
    check_space,
    clear_dir,
    copy_tree,
    host_path,
    own_dir,
    remove_stale,
    romfs_bytes,
    tree_bytes,
)
from nup import Nup
from machine import (
    ZIG_CACHE,
    Failed,
    default_cc,
    default_glslc,
    emit,
    environment,
    hold_awake,
    hold_lock,
    mem_available_gb,
    mem_gb,
    children_cpu,
    own_children,
    run,
    shader_jobs,
)
import machine
import nextsetup
from beside import Beside
from shaderstep import (  # noqa: F401  (spec_command: tests/tools/prepare/test_prepare.py)
    PACK_VERSION,
    PAIRS_VERSION,
    ensure_pack,
    ensure_pairs,
    shaders,
    shipped,
    spec_command,
    tonemap,
    tonemap_key,
    translator_key,
)
from textstep import LANG, texts, texts_key
import certs
import libs  # (refresh: the community's gamepad mappings; renew: a RenHDrum the runtime refuses now)

PREP_VERSION = 1  # bump when a step's output changes meaning: every step runs again
# (build.py put recomp/ on the path)
from versions import Version

if _LOGGED:
    machine.STALL_S = STALL_S  # every event restarts the stack dump's wait (machine.emit)

SHADER_DIRS = ("Effect", "Layout", "Lib")  # extract.py's SHADER_DIRS: with Shader/, the RomFS folders it reads
STEPS = ("check", "exefs", "romfs", "generate", "compile", "shaders", "warm", "cleanup")


def recomplauncher_progress():
    """Translate the start screen's counters to RecompLauncher's fractional progress on stdout."""
    labels = ("Checking your dump", "Preparing ExeFS", "Copying RomFS", "Recompiling game code",
              "Building the game library", "Translating shaders", "Warming the shader cache", "Finishing setup")
    current = 0

    def line(event, *values):
        nonlocal current
        fraction = 0.0
        if event in ("step", "skip") and values[0] in STEPS:
            current = STEPS.index(values[0])
            fraction = float(event == "skip")
        elif event == "progress":
            done, total = map(int, values)
            fraction = min(1.0, max(0.0, done / total)) if total else 0.0
        elif event == "done":
            return "progress 1 Setup complete"
        else:
            return " ".join(map(str, (event, *values)))
        return f"progress {(current + fraction) / len(STEPS):.6f} {labels[current]}"

    return line


# Failed's codes for a copy of the game the setup cannot use: another copy may work
WRONG_COPY = ("source", "moved", "nogame", "encrypted", "version", "romfs", "mismatch")


def recomplauncher_failure(code: str, message: str) -> str:
    """The last line of a failed Easy Setup, which RecompLauncher shows the player: why, in words (the event before it
    has only the code). With wrong-input it also opens the row where the copy (recomplauncher.json's input `game`) was
    chosen."""
    message = " ".join(message.split())
    return f"wrong-input game {message}" if code in WRONG_COPY else message


def ini_set(ini: Path, key: str, value: str) -> None:
    """key = value in mkw.ini (runtime/core/base/cfg.c format), replacing a line with that key."""
    lines = ini.read_text(encoding="utf-8").splitlines() if ini.is_file() else []
    norm = key.upper().removeprefix("MKW_")
    keep = [ln for ln in lines if ln.split("=", 1)[0].strip().upper().removeprefix("MKW_") != norm]
    ini.write_text("\n".join([*keep, f"{key} = {value}"]) + "\n", encoding="utf-8")


def ini_get(ini: Path, key: str) -> str:
    """key's value in mkw.ini, "" when it has none."""
    norm = key.upper().removeprefix("MKW_")
    for ln in ini.read_text(encoding="utf-8").splitlines() if ini.is_file() else []:
        k, sep, v = ln.partition("=")
        if sep and k.strip().upper().removeprefix("MKW_") == norm:
            return v.strip()
    return ""


def io_error(e: OSError) -> None:
    """The start screen's error, and in the log where it came from: a read that Windows refuses on an open file names
    none, and a player's log ended in "error io [Errno 13] Permission denied" after the version (31/12/2026)."""
    traceback.print_exception(e, file=sys.stderr)
    emit("error", "io", e)


def code_mods(game: Path) -> tuple[list[dict], str]:
    """The enabled mods' code bytes (mod.json "image", tools/mod/ips.py), each with its mod's name, for gen.py --image;
    and a key over them and every installed mod's switchable "patches" (gen.py compiles those in, recomp/patches.py
    load_mods): "" without any, so a setup without code mods keeps its keys."""
    enabled = [m.strip() for m in ini_get(game / "mkw.ini", "mods").split(",") if m.strip()]
    image, switchable = [], {}
    mods = game / "mods"
    for mj in sorted(mods.glob("*/mod.json")) if mods.is_dir() else []:
        try:
            meta = json.loads(mj.read_text(encoding="utf-8"))
        except OSError, ValueError:
            continue
        if meta.get("patches"):
            switchable[mj.parent.name] = meta["patches"]
        if mj.parent.name in enabled:
            image += [{"mod": mj.parent.name, **p} for p in meta.get("image") or []]
    if not image and not switchable:
        return [], ""
    blob = json.dumps([image, switchable], sort_keys=True).encode()
    return image, hashlib.sha256(blob).hexdigest()[:16]



def generate(exefs: Path, work: Path, jobs: int, v: Version, image: list[dict], cc: list[str], target: str) -> None:
    """gen.py, which leaves out the chunks that did not change and whose objects are good (gamecode.reusable)."""
    gen, keep = work / "generated", work / "keep.json"
    (work / "obj").mkdir(parents=True, exist_ok=True)
    keep.write_text(json.dumps(reusable(exefs, work, cc, target)), encoding="utf-8")
    cmd = [sys.executable, str(ROOT / "recomp/gen.py"), "--exefs", str(exefs), "--out", str(gen), "--jobs", str(jobs),
           "--patches", str(v.patches), "--mods", str(exefs.parent / "mods"), "--records", str(work / "obj" / RECORDS),
           "--keep", str(keep)]  # fmt: skip
    if image:  # the enabled code mods' bytes, lifted in place
        (work / "image.json").write_text(json.dumps(image), encoding="utf-8")
        cmd += ["--image", str(work / "image.json")]
    run(cmd)


def code_key(files: list[Path]) -> str:
    """Generate's and compile's keys besides the ExeFS and game_id: the code that makes their output. Before, they were
    game_id alone, so an update that changed only recomp/ (or the glue and flags) kept the old game code."""
    h = hashlib.sha256()
    for f in shipped(files):
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


def migrate_keys(state: dict, keys: dict[str, str], before: dict[str, str]) -> None:
    """A step done under its key from before 0.1.10 (with the source folders, `before`) is taken as done under the new
    one: else the first update after the change would set up everything again."""
    for step, old in before.items():
        if state["done"].get(step) == old:
            state["done"][step] = keys[step]


def regenerate_if_cleaned(state: dict, keys: dict[str, str], work: Path) -> None:
    """Undoes generate when compile must run and cleanup already removed generated/: a compile whose key changed alone
    (an update that touched only tools/build/build.py, as the first after 0.1.9) stopped on the missing layout.json."""
    if state["done"].get("compile") != keys["compile"] and not (work / "generated/layout.json").is_file():
        state["done"].pop("generate", None)


def redo_copies_if_missing(state: dict, game: Path) -> None:
    """Undoes the exefs and romfs steps when their copy is gone: a step is skipped by its key (source and version), and
    a folder emptied or moved since made generate stop on "module main not in the layout" (#419), which names no cause;
    a romfs/ deleted to copy it again was skipped and cleanup failed on a missing font (#1077)."""
    if "exefs" in state["done"] and not (game / "exefs/main").is_file():
        state["done"].pop("exefs")
    romfs = game / "romfs"
    if state["done"].get("romfs", "").startswith("copy") and not (romfs.is_dir() and any(romfs.iterdir())):
        state["done"].pop("romfs")


GENERATOR = [
    *sorted((ROOT / "recomp").glob("*.py")),
    *sorted((ROOT / "recomp").glob("patches-mkw*.txt")),
]  # each version's table
COMPILER = [*GENERATOR, ROOT / "tools/build/build.py", *(ROOT / f"tools/prepare/{m}.py" for m in ("gamecode", "objkeys")),
            *sorted((ROOT / "tools/pgo").glob("*.profdata.zst"))]  # fmt: skip


def gamepad_mappings(game: Path) -> None:
    """The community's gamepad mappings into the game folder as libs.tsv pins them (input/wheel.c reads them when the
    player has no gamecontrollerdb.txt of their own); offline or failed, the setup goes on without them."""
    try:
        if got := libs.refresh("gamepads", game, libs.this_os()):
            print(f"gamepads: {', '.join(got)} fetched", file=sys.stderr)
    except (OSError, ValueError, http.client.HTTPException) as e:
        print(f"warning: gamepad mappings not fetched: {e}", file=sys.stderr)


def renhdrum_renewed(runtime: Path) -> None:
    """The renhdrum.dll an earlier version downloaded beside the program, which this one's bridge refuses, replaced by
    the pinned one; offline, in use or failed, the gamepad keeps its normal rumble and the Controls tab fetches it."""
    try:
        if got := libs.renew("renhdrum", runtime, libs.this_os()):
            print(f"renhdrum: {', '.join(got)} renewed", file=sys.stderr)
    except (OSError, ValueError, http.client.HTTPException) as e:
        print(f"warning: renhdrum.dll not renewed: {e}", file=sys.stderr)


def clear_work(work: Path) -> None:
    """setup-work emptied but its obj/ and zig-cache/ (the next update compiles only the chunks whose C changed) and
    shaders/ (extract.py's output, named by content: the next update's extract.py writes only new programs, and
    nothing deletes its ~23 000 files, 159 MB)."""
    for p in work.glob("*"):
        if p.is_dir() and p.name not in ("obj", ZIG_CACHE, "shaders"):
            shutil.rmtree(p, ignore_errors=True)


def load_state(game: Path) -> dict:
    s = nextsetup.read_state(game / nextsetup.STATE)
    return s if s.get("version") == PREP_VERSION else {"done": {}}


def save_state(game: Path, state: dict) -> None:
    state["version"] = PREP_VERSION
    game.mkdir(exist_ok=True)  # setup-next/, before its seeding
    p = game / "setup-state.json"
    p.with_suffix(".tmp").write_text(json.dumps(state, indent=1))
    p.with_suffix(".tmp").replace(p)


def configure_tls() -> None:
    """Drop a stale SSL_CERT_FILE with a warning, then export pip's CA bundle when the system store is unusable
    (issues #102, #456, #1301)."""
    ca = os.environ.get("SSL_CERT_FILE")
    if ca and not Path(ca).is_file():
        print(
            f"setup: SSL_CERT_FILE={ca} is not a file (left by another program?); ignored, using the system's certificates",
            file=sys.stderr,
        )
        del os.environ["SSL_CERT_FILE"]
    if ca := certs.ca_file():  # spec.py downloads NVIDIA's redistributables with this Python (issue #102, NixOS)
        os.environ["SSL_CERT_FILE"] = ca


def main() -> None:
    # This Python runs with -I, but the tools it starts (gen.py, spec.py, translate.py and their workers) would take the
    # player's PYTHONPATH or PYTHONHOME and load another Python's modules: "Module use of python312.dll conflicts" (#177)
    for k in [k for k in os.environ if k.startswith("PYTHON")]:
        del os.environ[k]
    os.environ["PYTHONUTF8"] = "1"  # they read and write UTF-8 as this one does (-X utf8, launcher_setup.h)
    # numpy's OpenBLAS sets a buffer aside per hardware thread in every process that imports it, and Windows counts it
    # as private memory: 178 MB on 6 threads against 17 MB with one (18/11/2026), ~0.65 GB a generate worker on 24.
    # No tool does linear algebra, and its workers run one per core already
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--source",
        type=host_path,  # the start screens pass the recorded one, a Wine Z:\ path after a setup under Proton
        help="the folder with the player's exefs/ and romfs/, or their .nup package (default: the last's)",
    )
    ap.add_argument("--game", type=Path, required=True, help="the game installation folder")
    ap.add_argument("--runtime", type=Path, help="the folder of mkw / mkw.exe (default: --game)")
    ap.add_argument("--romfs", choices=("copy", "link"), help="(default: the last setup's, else copy)")
    ap.add_argument("--jobs", type=int, default=0, help="parallel jobs (default: from cores and memory)")
    ap.add_argument("--cc", help="the C compiler command (default: the package's zig cc, else clang)")
    ap.add_argument("--glslc", help="(default: the package's, else glslc on PATH)")
    ap.add_argument("--target", choices=("linux", "windows"), default="windows" if os.name == "nt" else "linux")
    ap.add_argument(
        "--next",
        action="store_true",
        help="an update set up beside the played version, in setup-next/ (no warm step): its next run swaps it in",
    )
    ap.add_argument(
        "--port", default="", help="the port version this setup is for (the start screen's): kept in the state"
    )
    ap.add_argument("--recomplauncher", action="store_true", help="report progress and mark completion for RecompLauncher")
    args = ap.parse_args()
    if args.recomplauncher and (args.next or args.romfs != "copy"):
        ap.error("--recomplauncher requires --romfs copy and cannot be used with --next")
    machine.stdout_event = recomplauncher_progress() if args.recomplauncher else None
    own_children()
    hold_awake()
    configure_tls()
    # Keep the launcher's accepted spelling: resolving a short symlink/junction can expand beyond the runtime's
    # directory limit, making warm-up reject the very installation this setup just built.
    game = args.game.absolute()
    runtime = args.runtime.resolve() if args.runtime else game
    lock = hold_lock(game)  # noqa: F841 (held until exit)
    ready = game / "recomplauncher-ready"
    promoted = False
    try:
        if args.recomplauncher:
            ready.unlink(missing_ok=True)
        if args.next:  # the player may be racing meanwhile: the game's threads go first; the tools inherit it
            nextsetup.lower_priority()
            nextsetup.recover(game)
        else:  # the update an earlier --next run set up beside the played version, now that this one runs
            promoted = nextsetup.promote(game, args.port)
    except OSError as e:
        io_error(e)
        sys.exit(1)
    mappings = Beside("gamepads", lambda _: gamepad_mappings(game))  # a download beside the steps, joined at the end
    # not with --next: the version played meanwhile still loads the old one
    renhdrum = Beside("renhdrum", lambda _: renhdrum_renewed(runtime)) if not args.next else None
    state = load_state(game)
    dest = game  # where the outputs the game reads, and the state, are written
    if args.next:  # beside the played version's, the state with them (nextsetup.py)
        state, dest = nextsetup.load(game, state), nextsetup.next_dir(game)
    if not args.source:  # the last setup's; before 0.1.5 the state kept them only in its keys
        done_exefs = Path(state["done"]["exefs"]) if "exefs" in state["done"] else None
        last = state.get("source") or (
            str(done_exefs if done_exefs.is_file() else done_exefs.parent) if done_exefs else ""
        )
        if not last:
            emit("error", "source", "no earlier setup in this folder")
            if args.recomplauncher:
                print(recomplauncher_failure("source", "there is no earlier setup: choose your copy of the game"))
            sys.exit(2)
        args.source = host_path(last)
        args.romfs = args.romfs or state.get("romfs_mode") or state["done"].get("romfs", "copy").split(" ", 1)[0]
        if not args.source.exists():
            # a copy keeps the whole game in this folder: once the player deleted the original files, this folder is
            # the source (#501: "choose it again" was impossible after an update, and choosing the game folder worked)
            if args.romfs == "copy" and (game / "exefs/main").is_file() and own_dir(game / "romfs", args.source):
                print(f"setup: {last} is gone; the copy in {game} is the source", file=sys.stderr)
                args.source = game
            else:
                emit("error", "moved", last)
                if args.recomplauncher:
                    print(recomplauncher_failure("moved", f"your game files are no longer in {last}"))
                sys.exit(1)
    args.romfs = args.romfs or "copy"
    src = args.source.resolve()
    state["source"], state["romfs_mode"] = str(src), args.romfs
    # The start screen reads only stdout: the tools' output and the timings go to logs/setup.log, the file a report
    # attaches (issue #2 had none to give).
    (game / "logs").mkdir(parents=True, exist_ok=True)
    if getattr(sys.stderr, "name", "") != str(game / "logs/setup.log"):  # _early_log opened it unless --game was odd
        sys.stderr = open(game / "logs/setup.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
    print(f"setup: {' '.join(sys.argv)}", file=sys.stderr)

    # Within 60 % of the RAM, by what one job was measured to take (13/11/2026, 12 at once): a compile 0.5 GB (peaks
    # 266-409 MB, build.py --job-mem-gb), a generate worker 0.7 GB (gen.py: 5 065 MB for 12, one up to 608 MB). 1 GB for
    # both kept a 12-thread PC with 13 GB at 8 compiles and an 8 GB one at 4.
    # Windows, 15/11/2026 (24 threads, 31 GB): 24 generate workers held 26.6 GB of private memory, 1.1 GB each (cause
    # not measured), and took the free memory from 8.9 GB to 0.13 GB; 24 compiles held 7.6 GB, 0.32 GB each. So a
    # Windows worker counts 1.2 GB (the 1.1 measured plus a margin, as 0.7 is for 0.42 on Linux). The budget is also
    # what is free when the setup starts (the player's browser and launcher stay open), as shader_jobs does on every
    # system; on Linux MemAvailable counts the reclaimable cache, and it lowers the jobs only when less than 60 % of the
    # RAM is available (not measured on Linux).
    # 18/11/2026, the Windows PC (--next, 3 workers): 374 MB each at most with OPENBLAS_NUM_THREADS=1 (numpy's OpenBLAS
    # had reserved memory for every thread in each worker), so Windows counts 0.7 GB as Linux does.
    free = mem_available_gb()
    # --next: the game may start while this runs, and low priority leaves it the CPU but not the memory; half of it
    share = 0.5 if args.next else 1.0
    budget = min(mem_gb() * 0.6, free) * share

    def fit(gb: float) -> int:
        return args.jobs or max(1, min(os.cpu_count() or 1, int(budget / gb)))

    jobs, gen_jobs = fit(0.5), fit(0.7)
    # setup.log only (stderr): what the machine gave the setup, and below each step's time, so two setups (Linux and
    # Windows, or a player's and ours) compare step by step (Adrià 13/11/2026: "los logs de preparación deberían
    # guardar tiempos"; 0.1.10's Windows setup took twice the Linux one and nothing said where)
    print(
        f"machine: {os.cpu_count()} threads, {mem_gb():.1f} GB, {free:.1f} GB free, {jobs} compile and {gen_jobs} "
        f"generate jobs, {sys.platform}",
        file=sys.stderr,
    )
    print(f"env: {environment(game)}", file=sys.stderr)
    t_all, step, t_step = time.monotonic(), "check", time.monotonic()
    glslc = args.glslc or default_glslc(game)
    work = game / "setup-work"
    try:
        emit("step", "check")
        cc = args.cc.split() if args.cc else default_cc(game, args.target)
        known = checked_beside(state, src)
        if known and promoted:
            exefs_src, romfs_src, version = known
            emit("version", version.name)
        else:
            exefs_src, romfs_src, version = check(src, game, runtime)
        # a packed dump read back whole once per copy (path, size, last write): a damaged one stops here, not at a
        # course load (#684) or after Play (#404); 25 s for 1.8.0's 23.5 GB with the file cache warm (30/11/2026)
        if (vkey := package_key(romfs_src)) and state["done"].get("verify") != vkey:
            verify_package(runtime, romfs_src)
            state["done"]["verify"] = vkey
        elif not vkey and not (known and promoted):  # loose: what the game reads first, under a second, with no key to tell a replaced file by
            verify_package(runtime, romfs_src)
        romfs = game / "romfs" if args.romfs == "copy" else romfs_src
        # The version (from exefs/main's build id) says which game a step built from; the folder only matters to the
        # steps that copy from it or point mkw.ini at it. With the folder in every key, moving or renaming it redid
        # generate, compile and the shaders (#188: 16 min on Linux, 31 on Windows)
        # code mods: their key joins generate's and compile's only when there are some (a mod enabled, disabled,
        # imported or deleted builds the game code again; tools/mod/ips.py)
        image, mods_key = code_mods(game)
        with_mods = f" mods {mods_key}" if mods_key else ""
        keys = {
            "exefs": str(exefs_src),
            # "checked": a copy's bytes compared once with the source (a key unlike before, so the romfs step runs
            # with verify_existing): a .nup of 1.9.0 over a folder of 1.8.0 had kept its 31 files that changed with
            # the same size (#1077), and setting up again would not have looked at them
            "romfs": f"copy {version.name} checked" if args.romfs == "copy" else f"link {romfs_src}",
            "generate": f"{build.game_id()} {version.name} {code_key(GENERATOR)}{with_mods}",
            # a level only when it is not the default (gamecode.py cpu_level): v3 keeps the key it had without it
            "compile": f"{build.game_id()} {version.name} {args.target} {code_key(COMPILER)}{with_mods}"
            + ("" if cpu_level() == "v3" else f" {cpu_level()}"),
            "shaders": f"{version.name} {translator_key()}",
            # with the shaders' key: the prewarm builds the libraries of this SPIR-V (an update that changed only the
            # translator skipped it and left the new libraries to the first start)
            "warm": f"{version.name} {translator_key()} pairs{PAIRS_VERSION} pack{PACK_VERSION}",
        }
        # up to 0.1.30 it began with game_id, a hash of runtime/cpu's headers, which no shader library depends on: three
        # of the last four updates warmed again (4 to 430 s) for a line of cpu.h
        if old := re.fullmatch(r"[0-9a-f]{16} (.* pairs\d.*)", state["done"].get("warm", "")):
            state["done"]["warm"] = old[1]
            save_state(dest, state)
        warm_version = keys["warm"]
        if gpu := (known and promoted and gpu_beside(state)) or gpu_key(game, runtime):  # last in the key: the start screen reads it from there
            keys["warm"] += f" gpu {gpu}"
        # not a step of its own (the start screen shows STEPS): renodx.py's programs, done before warm under their own
        # key, so a change to renodx.py does not redo the shaders step for everyone
        keys["tonemap"] = tonemap_key(keys["shaders"])
        migrate_keys(state, keys, {
            "romfs": f"{args.romfs} {romfs_src}",
            "generate": f"{build.game_id()} {exefs_src} {version.name} {code_key(GENERATOR)}",
            "compile": f"{build.game_id()} {exefs_src} {version.name} {args.target} {code_key(COMPILER)}",
            "shaders": f"{exefs_src} {romfs_src} {translator_key()}",
        })  # fmt: skip
        # a warm step done before the key had the GPU is taken as done for this one: warming every player again at
        # this update would cost AMD's Windows driver its 300 s cut (#1031); a stale cache costs one start, as before
        if gpu and state["done"].get("warm") == warm_version:
            state["done"]["warm"] = keys["warm"]
            save_state(dest, state)  # the step is skipped below, and the start screen reads the GPU from the record
        if args.recomplauncher:
            library = "mkwgame.dll" if args.target == "windows" else "mkwgame.so"
            for output, step_name in (
                (library, "compile"),
                ("mkwgame.id", "compile"),
                ("romfs", "romfs"),
                ("spirv", "shaders"),
                ("spirv/shaders.pack", "warm"),
            ):
                if not (game / output).exists():
                    state["done"].pop(step_name, None)
        regenerate_if_cleaned(state, keys, work)
        redo_copies_if_missing(state, game)
        # The room the steps to come take: the RomFS copy less what a cut one left, and the game's build the first
        # time (an update writes over its files instead of beside them)
        need = 0
        if "romfs" in STEPS and args.romfs == "copy" and state["done"].get("romfs") != keys["romfs"]:
            need += max(romfs_bytes(romfs_src) - tree_bytes(romfs), 0)
        if "compile" in STEPS and "compile" not in state["done"]:
            need += BUILD_BYTES
        if need:
            nextsetup.throw_away(game, wait=True)
        check_space(game, need)

        def build_texts() -> None:
            key = texts_key(version.name)
            if state["done"].get("texts") != key or not any((d / LANG).is_dir() for d in (dest, game)):
                texts(game, loose_romfs(runtime, romfs, work, "Mals", "Font"), dest, gen_jobs)
                state["done"]["texts"] = key
                save_state(dest, state)

        # setup-next/'s cache copies and the shaders step go beside generate and compile
        # (beside.py): the shaders start with generate, translate.py waits for its end
        seeding = Beside("seed", lambda _: nextsetup.seed(game)) if args.next else None
        code_ready, beside, tidying = threading.Event(), None, None

        def shaders_job(b: Beside) -> None:
            def before_translate() -> None:
                code_ready.wait()
                if seeding:
                    seeding.join()

            # extract.py reads a .nup itself; a .nx's shader archives are unpacked first
            src_romfs = loose_romfs(runtime, romfs, work, "Shader", *SHADER_DIRS) if is_nx(romfs) else romfs
            shaders(game / "exefs", src_romfs, game, work, glslc, lambda: args.jobs or shader_jobs(share), cc, dest,
                    before_translate, b.progress)  # fmt: skip

        for step in STEPS[1:]:
            if step == "generate" and state["done"].get("shaders") != keys["shaders"]:
                beside = Beside("shaders", shaders_job)
            # generate done or skipped: translate.py may take the cores, beside compile when an earlier setup left its
            # objects (an update, a few chunks); a first setup's 360 compiles and translate.py would both size their
            # jobs by the same free memory. translate.py beside generate too gained nothing on the 6-thread Windows
            # PC (344 and 346 s against 334, up-win-h1e/h1f, 18/11/2026): the two only share the same cores
            if step == "compile" and "compile" in state["done"]:
                code_ready.set()
            if step == "shaders":
                code_ready.set()
            if step == "warm" and seeding:
                seeding.join()
            if step == "warm" and tidying:  # setup-work/pack may be unpacked again for ensure_pairs (a .nx copy)
                tidying.join()
            # what cleanup removes, here beside translate.py once compile is done: the swap's cleanup spent 12-17 s
            # in it at the player's first start on the Windows PC, and beside warm it slowed that by 11 s (18/11/2026);
            # generated/ comes back if a compile needs it (regenerate_if_cleaned)
            if step == "shaders" and args.next:
                tidying = Beside("clear-work", lambda _: clear_work(work))
            # cleanup after the swap, by the new version's own run; warm here, into setup-next/: the Windows PC's
            # swap run spent 106 s in it at the player's first start (18/11/2026)
            if args.next and step == "cleanup":
                build_texts()  # here, so the swap run finds them made
                continue
            if step == "warm" and state["done"].get("tonemap") != keys["tonemap"] and tonemap(game, dest, glslc):
                state["done"]["tonemap"] = keys["tonemap"]
                save_state(dest, state)
            # The start screen sets up again when its version differs (launcher.cpp): an update by hand (a new
            # AppImage or zip over the old) kept the old steps (#50: 0.1.8 played with 0.1.7's shaders). Kept once the
            # game is built, before the optional warm-up: a warm-up that keeps failing (#50's hang) must not repeat
            # the setup at every start.
            if step == "warm" and args.port:
                state["port"] = args.port
                save_state(dest, state)
            key = keys.get(step, "")
            if step != "cleanup" and state["done"].get(step) == key:
                emit("skip", step)
                continue
            emit("step", step)
            t_step, c_step = time.monotonic(), children_cpu()
            if step == "exefs":
                if is_nx(exefs_src):
                    clear_dir(game / "exefs", exefs_src)
                    unpack(runtime, exefs_src, game, "exefs")
                elif exefs_src.is_file():
                    nup = Nup(exefs_src)
                    # a few files: their bytes always checked, so another version's never stay
                    nup.extract("exefs", game / "exefs", lambda d, t: emit("progress", d, t), verify_existing=True)
                    remove_stale(game / "exefs", exefs_src, set(nup.files("exefs")), version.name)
                else:
                    files = sum(1 for p in exefs_src.iterdir() if p.is_file() and not p.name.startswith("."))
                    copy_tree(exefs_src, game / "exefs", files, version.name)
            elif step == "romfs":
                if args.romfs == "copy" and is_nx(romfs_src):
                    clear_dir(romfs, romfs_src)
                    unpack(runtime, romfs_src, game, "romfs")
                    ini_set(game / "mkw.ini", "romfs", "romfs")
                elif args.romfs == "copy":
                    previous = state.get("romfs_copy_in_progress", state["done"].get("romfs", key))
                    verify_existing = previous != key
                    # An interrupted version switch can leave files from both versions. Persist that before
                    # writing any files so even a switch back checks their bytes instead of skipping the copy.
                    # A .nup too: 1.9.0's over a folder of 1.8.0 kept the files that changed with the same size
                    # (#1077, the game crashed at start reading address 0x150).
                    state["romfs_copy_in_progress"] = None if verify_existing else key
                    state["done"].pop("romfs", None)
                    save_state(game, state)
                    if romfs_src.is_file():
                        nup = Nup(romfs_src)
                        nup.extract("romfs", romfs, lambda d, t: emit("progress", d, t),
                                    verify_existing=verify_existing)
                        remove_stale(romfs, romfs_src, set(nup.files("romfs")), version.name)
                    else:
                        copy_tree(romfs_src, romfs, version.romfs_files, version.name, verify_existing=verify_existing)
                    ini_set(game / "mkw.ini", "romfs", "romfs")
                    del state["romfs_copy_in_progress"]
                else:
                    ini_set(game / "mkw.ini", "romfs", str(romfs_src))
            elif step == "generate":
                generate(game / "exefs", work, gen_jobs, version, image, cc, args.target)
            elif step == "compile":
                try:
                    compile_game(game, game / "exefs", work, cc, args.target, jobs, dest)
                except (DamagedSource, MissingSource) as e:
                    # Once, with a quarter of the jobs: the damage moved to another file on a second try with 16 jobs
                    # (main_0107.c, then main_0304.c) and went away with --jobs 4 (Discord help, 22/11/2026; #434)
                    fewer = 4 if isinstance(e, DamagedSource) else 1
                    retry_gen, retry_jobs = max(1, gen_jobs // fewer), max(1, jobs // fewer)
                    print(f"{e}: generating again with {retry_gen} jobs, compiling with {retry_jobs}", file=sys.stderr)
                    emit("step", "generate")
                    generate(game / "exefs", work, retry_gen, version, image, cc, args.target)
                    emit("step", "compile")
                    compile_game(game, game / "exefs", work, cc, args.target, retry_jobs, dest)
            elif step == "shaders":
                beside.join(show=True)
            elif step == "warm":
                src_romfs = loose_romfs(runtime, romfs, work, "Shader", *SHADER_DIRS) if is_nx(romfs) else romfs
                ensure_pairs(game / "exefs", src_romfs, work, dest)
                ensure_pack(dest / "spirv")
                warm(game, work, runtime, dest if args.next else None)
            elif step == "cleanup":
                clear_work(work)
                build_texts()
                # Settings > Hacks > Straight to waits for the game's phases, named by this table (seqnodes.py); a
                # setup without it left every press of it unfired. About a second.
                table = game / f"seq_nodes-{version.number}.tsv"
                try:  # optional: a game folder it cannot write leaves only Straight to without its phases
                    if state["done"].get("seqnodes") != (made := code_key([Path(seqnodes.__file__)])) or not table.is_file():
                        seqnodes.write(game / "exefs", table)
                        state["done"]["seqnodes"] = made
                except (OSError, ValueError) as e:
                    print(f"warning: seq_nodes table not written: {e}", file=sys.stderr)
                shutil.rmtree(work / "pack", ignore_errors=True)
            state["done"][step] = key
            save_state(dest, state)
            cpu = children_cpu() - c_step  # the CPU of its tools: whether a step leaves cores idle (H1, build/updates)
            print(f"time: {step} {time.monotonic() - t_step:.1f} s, cpu {cpu:.1f} s", file=sys.stderr)
        for b in (seeding, tidying, mappings, renhdrum):
            if b:
                b.join()
        print(f"time: setup {time.monotonic() - t_all:.1f} s", file=sys.stderr)
        if args.next:  # finished: the next start of the new version moves it into place (nextsetup.promote)
            state["port"], state["ready"] = args.port, True
            note_checked(state, src, exefs_src, romfs_src, version)
            save_state(dest, state)
        else:
            nextsetup.throw_away(game)
        if args.recomplauncher:
            ready.touch()
        emit("done")
    except Failed as e:
        print(f"time: {step} failed after {time.monotonic() - t_step:.1f} s", file=sys.stderr)
        print(f"failed: {e}", file=sys.stderr)
        emit("error", e.code, e.detail)
        if args.recomplauncher:
            print(recomplauncher_failure(e.code, str(e)))
        sys.exit(1)
    except OSError as e:
        io_error(e)
        sys.exit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")  # the launcher reads its event pipe as UTF-8
    main()
