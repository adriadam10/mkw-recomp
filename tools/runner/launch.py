"""Starting a game run: the defaults of each kind (race, tt, gp, live), the checks done once before it, the run
under its job (memory cap) and perf, the stop once an A/B is measured well enough, and NAME.json at the end.

Each default here carries the reason it had in the shell scripts it replaces (race.sh, run_perf.sh, live.sh).
"""

from __future__ import annotations

import os
import shutil
import signal as sig
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import ctl, report
from paths import ROOT, Run

import abcut
import abstat
import doomed
import expect
import memory
import need
import sites

MIN_AVAIL = 8500   # MB: below it the system OOM killed runs and the desktop (integrated GPU, 07/11/2026)


def other_jobs(units: list[str], cgroup: str) -> list[str]:
    """The jobs a run must not start beside, from the lines of `systemctl list-units --plain`; cgroup: this process's
    (/proc/self/cgroup). A job whose work is on another host ("[remote]", JOB_REMOTE=1) takes nothing here: three runs
    were refused for one that only drove the Windows PC (02/01/2027). Inside a job, none: the turn is its own. Refused there, a run could not be queued, and waited outside while queued builds went ahead of it
    (fgfit2, 22/12/2026: 15 minutes)."""
    if "/job-" in cgroup:
        return []
    rows = [line.split() for line in units]
    return [w[0] for w in rows if w and w[0].startswith("job-") and w[0].endswith((".scope", ".service")) and w[4:5] != ["[remote]"]]


def default(env: dict[str, str], key: str, value: str, *, if_empty: bool = True) -> None:
    """Shell ${KEY:-value} (if_empty) or ${KEY-value} (only when unset)."""
    if key not in env or (if_empty and not env[key]):
        env[key] = value


def race_env(env: dict[str, str], kind: str) -> None:
    if kind in ("tt", "gp"):
        # tt: one kart, at the grid 28-30 s after boot; gp: 24 karts, the save's last cup, Smart Steering and
        # Auto-Accelerate from the save. tt is measured from ReadyRace; gp from the end of its course flyover, as a
        # race: ReadyRace comes ~24 s before it and the replay of that stretch is 2 ms against 15-23 driving (gpaa1,
        # gpseq1, 25/11/2026: ReadyRace 42.9 s, WaitIntroMovie 52.7, IsSequenceFlag 66.8). MKW_SEED fixes the course
        # (the map's first cursor follows the clock: tt6a/b loaded the same world tiles).
        env["MKW_QUICK_RACE"] = kind
        if kind == "tt":
            default(env, "MKW_SEQ_UNTIL", "ReadyRace", if_empty=False)
        default(env, "MKW_SEED", "1", if_empty=False)
    else:
        default(env, "MKW_INPUT_SCRIPT", "tools/run/press-race.txt")
    # The phase watch finds the race's start (the first IsSequenceFlag after the cup movie) and goes off there, so the
    # race is measured without its cost; the run ends RACE_SECS later with the MKW_HOST_TIME census of that window.
    default(env, "MKW_SEQ_WATCH", "1")
    default(env, "MKW_SEQ_UNTIL", "-WaitIntroMovie,IsSequenceFlag", if_empty=False)
    default(env, "MKW_SEQ_EXIT", env.get("RACE_SECS") or "20", if_empty=False)
    # The way to the race at turbo speed with the cup movie skipped; the turbo goes off at MKW_SEQ_UNTIL's event.
    default(env, "MKW_TURBO", "until")
    default(env, "MKW_SKIP_MOVIES", "1")
    default(env, "MKW_FLIGHT_AT", "2000,2700,2900,3000")


def ini_inherited(binary: Path, env: dict[str, str]) -> dict[str, str]:
    """The settings the run takes from the mkw.ini beside its binary (cfg.c reads key X as MKW_X when the environment
    does not set it), the launcher's own section left out. 26/11/2026: `framegen = auto` sat in build/mkw.ini since
    20/11 and every run since measured with 4x frame generation on (ss2-acq: 108 ms a frame read as «the 660M's GPU
    is the limit»; without it, 28 ms). They go to the start line and to NAME.json, so no run inherits one unseen."""
    out: dict[str, str] = {}
    section = ""
    try:
        lines = (binary.parent / "mkw.ini").read_text(errors="replace").splitlines()
    except OSError:
        return out
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("["):
            section = ln.strip("[]").strip()
        elif "=" in ln and not ln.startswith(("#", ";")) and section != "launcher":
            key, value = (s.strip() for s in ln.split("=", 1))
            if f"MKW_{key.upper()}" not in env:
                out[key] = value
    return out


def common_env(env: dict[str, str], run: Run) -> None:
    # A run measures the game's own frames: frame generation is real GPU work and waits between them (ini_inherited).
    default(env, "MKW_FRAMEGEN", "off")
    # The 720 lines of the 660M: romfs overlay (tools/romfs/resolution.py) and the game output (patches.c). The overlay
    # is of build/'s game copy: another binary (MKW_RUN_BIN, a setup folder of another version) writes its own from
    # MKW_RESOLUTION (romfs_res.c); 03/12/2026, g190b: 1.9.0 stopped on build/romfs-res's Product_100 archive.
    other = env.get("MKW_RUN_BIN") or env.get("LIVE_BIN")
    own = not other or Path(other).resolve() == (ROOT / "build/mkw").resolve()
    default(env, "MKW_RESOLUTION", "720")
    # It holds 720 lines whatever is asked: with other lines, the setting's or a headset's, the 3D scene stayed at 720.
    at_720 = env["MKW_RESOLUTION"] == "720" and env.get("MKW_VR_RESOLUTION") != "headset"
    default(env, "MKW_ROMFS_PATCHES", "build/romfs-res" if own and at_720 else "0", if_empty=False)
    default(env, "MKW_SPARSE_MIB", "768")
    # 4096 MiB: with 3072 both heaps fill and the race's 1280x720 targets are not created (sp-v0, 01/11/2026).
    default(env, "MKW_GPU_MEM_LIMIT", "4096")
    default(env, "MKW_GPU_GUARD", "1")   # pre-submit checks stop the run before a fault reaches the GPU
    default(env, "MKW_FLIGHT", "1")
    default(env, "MKW_FLIGHT_SPIKE_MS", "0")
    default(env, "MKW_FLIGHT_DIR", str(ROOT / f"scratchpad/flight-{run.name}"))
    # MKW_TRACE= (set, empty) runs without the trace, as a player does: gfx,present writes ~380,000 log lines in a
    # 2-player race, under the log's lock, from the threads that record the draws (26/11/2026)
    default(env, "MKW_TRACE", "gfx,present", if_empty=False)
    # Our window opens behind, without the focus; the game is told it has it (it pauses otherwise).
    default(env, "MKW_BACKGROUND_WINDOW", "1")
    default(env, "MKW_ASSUME_FOCUS", "1")
    default(env, "MKW_NO_LAUNCHER", "1")   # a prepared player runtime opens the start screen otherwise (seq180d)
    env["MKW_CTL"] = str(run.fifo)
    env["MKW_FRAMES"] = str(run.frames)
    default(env, "MKW_SPIRV_DUMP", str(ROOT / f"scratchpad/missing-{run.name}"))
    default(env, "MKW_MENU_TEST_DIR", str(run.dir))   # its shots, not loose in the working directory: the repo's root


def is_runtime(path: Path) -> bool:
    """A real runtime (ELF or PE): host checks apply. The tests' fake runtime is a script."""
    try:
        with path.open("rb") as f:
            return f.read(4) in (b"\x7fELF", b"MZ\x90\x00")
    except OSError:
        return False


def avail_mb() -> int:
    kb = 0
    for ln in Path("/proc/meminfo").read_text().splitlines():
        if ln.startswith(("MemAvailable:", "GPUReclaim:")):
            kb += int(ln.split()[1])
    return kb // 1024


MAX_BUSY = 2.0   # cores: a hypothesis (26/11/2026), no run was lost below it yet; "busy" in NAME.json is the data


def cpu_ticks(text: str) -> tuple[int, int]:
    """(busy, total) clock ticks of the first line of /proc/stat (every CPU summed)."""
    v = [int(x) for x in text.split("\n", 1)[0].split()[1:]]
    idle = v[3] + (v[4] if len(v) > 4 else 0)   # idle and iowait
    return sum(v) - idle, sum(v)


def busy_cores(seconds: float = 1.0) -> float:
    """Cores the machine's other work keeps busy, sampled for `seconds` before the game starts."""
    stat = Path("/proc/stat")
    b0, t0 = cpu_ticks(stat.read_text())
    time.sleep(seconds)
    b1, t1 = cpu_ticks(stat.read_text())
    return round((b1 - b0) / max(t1 - t0, 1) * (os.cpu_count() or 1), 1)


def windows_process_alive(pid: int) -> bool:
    sys.path.append(str(Path(__file__).resolve().parents[1] / "prepare"))
    import steam   # the setup's: the one place that asks Windows; loaded there alone

    return steam.windows_process_alive(pid)


def alive(pid: int) -> bool:
    """Whether process pid runs. Not os.kill(pid, 0) on Windows: signal 0 is CTRL_C_EVENT there, so asking sent the
    Ctrl+C (01/01/2027: the test suite of the Windows CI ended by itself)."""
    if os.name == "nt":
        return windows_process_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:   # another user's
        return True
    return True


def held(path: Path) -> str | None:
    """Why no run may start now, from a file another tool holds while it works: "PID reason". None: no such file, or its
    process has ended."""
    try:
        pid, _, why = path.read_text(encoding="utf-8").strip().partition(" ")
        if not alive(int(pid)):
            return None
    except (OSError, ValueError, OverflowError):
        return None
    return why or f"process {pid} holds {path}"


def refusals(run: Run, binary: Path, env: dict[str, str], measure: bool = False) -> list[str]:
    out = []
    # 01/01/2027: a game opened twice beside a queue of merges stopped it, whose tests wait for no game to be running
    if env.get("MKW_RUN_ANYWAY") != "1" and (why := held(ROOT / "build/run/hold")):
        out.append(f"{why}; MKW_RUN_ANYWAY=1 starts the run all the same")
    # 07/11/2026: rules alone did not stop 59 runs against 81 replays; a run says what it expects and concludes.
    if env.get("CLAUDECODE") and not env.get("MKW_RUN_WHY"):
        caps = " ".join(sorted(p.name for p in (ROOT / "build/cap").glob("*"))) or "none"
        out.append('a run needs MKW_RUN_WHY="what I expect to see; what I conclude from each result". A back-end '
                   f"change is checked on a capture in seconds: tools/test/replay.sh build/cap/<name> ({caps})")
    # 06/12/2026: thirteen Windows runs for page marks with the rule above in place; need.py checks what it can.
    out += need.refusals(env, run.dir, run.name, need.tree_of(binary), checks=is_runtime(binary))
    if env.get("MKW_AB"):
        try:
            abstat.requested(env)
        except ValueError as err:
            out.append(str(err))
    if env.get("CLAUDECODE") and env.get("MKW_AB"):
        # 28/11/2026: 34 of 114 split-screen measurements were A/Bs that showed nothing. An A/B says the number it
        # expects (tools/runner/expect.py), is refused when it cannot tell that number from zero, and stops once decided.
        e = expect.parse(env.get("MKW_RUN_WHY"))
        if e is None:
            out.append("an A/B needs expect=LO..HI in MKW_RUN_WHY (B - A, ms per frame, on MKW_AB_METRIC): the number "
                       "it expects and, in the why, what each side of it concludes")
        elif no := expect.too_fine(e, float(env["MKW_AB_TARGET"]) if env.get("MKW_AB_TARGET") else None):
            out.append(no)
    if not is_runtime(binary):
        return out
    if binary.resolve() == (ROOT / "build/mkw").resolve():
        # 01/11/2026: three runs measured the previous binary after a compile error went unseen.
        newer = [p for p in (ROOT / "runtime").rglob("*") if p.suffix in (".c", ".h", ".cpp")
                 and p.stat().st_mtime > binary.stat().st_mtime]
        if newer:
            out.append(f"runtime/ is newer than build/mkw ({newer[0].relative_to(ROOT)}): build first")
    if subprocess.run(["pgrep", "-x", "mkw"], capture_output=True).returncode == 0:
        out.append("a build/mkw is already running (one run at a time)")
    # 03/12/2026, g190d: the job runner refused (another job ran) and its one log line read as a crash at frame 0.
    if shutil.which("job-runner") and not env.get("JOB_PARALLEL"):
        units = subprocess.run(["systemctl", "--user", "list-units", "job-*", "--state=active", "--no-legend",
                                "--plain"], capture_output=True, text=True).stdout.splitlines()
        if busy := other_jobs(units, Path("/proc/self/cgroup").read_text()):
            out.append(f"another job is running ({', '.join(busy)}): wait for it, or JOB_PARALLEL=1 for a run that "
                       "measures nothing beside it")
    # 03/12/2026: g190a, a setup folder's mkw run outside its AppImage, died at once on libvpx.so.6 and read as a crash.
    ldd = subprocess.run(["ldd", str(binary)], capture_output=True, text=True,
                         env={**os.environ, "LD_LIBRARY_PATH": env.get("LD_LIBRARY_PATH", "")})
    if missing := [ln.split()[0] for ln in ldd.stdout.splitlines() if "not found" in ln]:
        out.append(f"{binary} lacks {', '.join(missing)}: a setup folder's mkw takes them from its package, "
                   "LD_LIBRARY_PATH=<mount>/lib with the AppImage's --appimage-mount")
    if is_runtime(binary):
        out += doomed.before(env, binary, ROOT) + doomed.unread(env, binary)
    floor = int(env.get("MIN_AVAIL") or MIN_AVAIL)
    if floor < MIN_AVAIL:
        out.append(f"MIN_AVAIL={floor} refused: the floor is {MIN_AVAIL} MB; wait for memory instead (WAIT_MEM)")
    if subprocess.run([str(ROOT / "tools/run/gpu_ok.sh")]).returncode != 0:
        out.append("the GPU is in a state where the next fault can freeze the desktop (gpu_ok.sh)")
    if not out:
        end = time.monotonic() + float(env.get("WAIT_MEM") or 0) * 60
        said = False
        while (mb := avail_mb()) < floor and time.monotonic() < end:
            if not said:   # a silent wait reads as a hung run
                print(f"run: {run.name} waits for memory: {mb} MB available, {floor} needed, up to "
                      f"{env['WAIT_MEM']} min", flush=True)
                said = True
            time.sleep(10)
        if mb < floor:
            out.append(f"only {mb} MB available (with the GPU page pool), below {floor}: WAIT_MEM=<min> waits")
    if not out and measure:
        # A run that measures, on a machine other work loads, measures that work: an in-run A/B went at 50 ms a frame
        # instead of 24, ±14 ms, with other jobs on five cores (sim2-hfab, 26/11/2026). MAX_BUSY=0 lifts it.
        limit = float(env.get("MAX_BUSY") or MAX_BUSY)
        end = time.monotonic() + float(env.get("WAIT_LOAD") or 0) * 60
        said = False
        sample = float(env.get("RUN_BUSY_S") or 1)   # the tests' runs have a game that does not exist to measure
        while (busy := busy_cores(sample)) > limit > 0 and time.monotonic() < end:
            if not said:
                print(f"run: {run.name} waits for the CPU: {busy} cores busy with other work, at most {limit}, up to "
                      f"{env['WAIT_LOAD']} min", flush=True)
                said = True
            time.sleep(10)
        env["RUN_BUSY_BEFORE"] = str(busy)
        if busy > limit > 0:
            out.append(f"{busy} cores busy with other work (ps -eo pcpu,args --sort=-pcpu), over {limit}: "
                       "WAIT_LOAD=<min> waits; MAX_BUSY=<cores> moves the limit, 0 lifts it")
    return out


@dataclass
class Plan:
    run: Run
    kind: str                 # race, tt, gp, live
    seconds: int              # wall-clock kill
    env: dict[str, str]
    binary: Path
    perf: bool = True
    target_ms: float | None = None
    settle: int = 5
    say: object = print
    stop_note: list[str] = field(default_factory=list)
    useless: str | None = None   # why the run was stopped as of no use (doomed.py)


def make_plan(name: str, kind: str, seconds: int | None, env: dict[str, str] | None = None) -> Plan:
    env = dict(os.environ if env is None else env)
    run = Run(name)
    if kind in ("race", "tt", "gp"):
        race_env(env, kind)
    common_env(env, run)
    binary = Path(env.get("MKW_RUN_BIN") or env.get("LIVE_BIN") or ROOT / "build/mkw")
    race_secs = float(env.get("MKW_SEQ_EXIT") or 0)
    # The world clock starts with the race: --seconds must not end it before MKW_SEQ_EXIT (01/11/2026).
    default(env, "WORLD_SECS", str(int(race_secs) + 30))
    if seconds is None:   # the race runs at ~0.5x on the 660M (mem5, 24/11/2026: killed in its first race at 240)
        seconds = {"live": 900, "plain": 120}.get(kind) or max(240, int(env["WORLD_SECS"]) * 2 + 60)
    if kind in ("race", "tt", "gp") or env.get("MKW_AB") or env.get("MKW_GPU_SIM") or env.get("MKW_CRIT"):
        # A race run measures frame times: with `auto` the game changes its present interval as it goes and the pacer
        # holds the faster frames (wsim2-both, 26/11/2026: 218 changes a minute, A blocks 84 % in pacing; w1091e,
        # 05/12/2026: no rate figure at all). The same for the other runs that measure waits (sim2-ahead-keep: 60 % of
        # the frame in pacing at 20 fps under `auto`).
        default(env, "MKW_FPS", "60")
    target = env.get("MKW_AB_TARGET")
    return Plan(run, kind, seconds, env, binary, perf=env.get("RUN_PERF", "1") != "0" and kind != "live",
                target_ms=float(target) if target else None)


STOP_MIN_PAIRS = abcut.MIN_PAIRS   # MKW_AB_MIN_PAIRS's default


def ab_stop(plan: Plan, done: threading.Event, every: float = 5.0) -> None:
    """Sends `ctl exit` once the A/B's 95 % half-width is at most MKW_AB_TARGET ms on MKW_AB_METRIC (interval, or
    replay, a wait: abstat.METRICS); MKW_SEQ_EXIT stays the limit."""
    metric = plan.env.get("MKW_AB_METRIC") or "interval"
    least = int(plan.env.get("MKW_AB_MIN_PAIRS") or STOP_MIN_PAIRS)
    e = expect.parse(plan.env.get("MKW_RUN_WHY"))
    while not done.wait(every):
        if not plan.env.get("MKW_AB") and not abstat.has_ab(plan.run.frames):
            continue
        if r := abcut.stop_reason(plan.run.frames, plan.settle, plan.target_ms, metric, least, e, env=plan.env):
            plan.stop_note.append(r)
            try:
                ctl.send(plan.run, ["exit"], timeout=5)
            except ctl.NotRunning:
                pass
            return


def useless_stop(plan: Plan, done: threading.Event, every: float = 1.0) -> None:
    """Ends the run as soon as its log says it cannot answer its question, and says so (doomed.py)."""
    watch, at, t0 = doomed.Doomed(plan.env), 0, time.monotonic()
    while not done.wait(every):
        try:
            with plan.run.log.open("rb") as f:
                f.seek(at)
                new = f.read()
        except OSError:
            continue
        new = new[:new.rfind(b"\n") + 1]
        at += len(new)
        why = next((w for ln in new.decode(errors="replace").splitlines() if (w := watch.line(ln))), None)
        if why := why or watch.waited(time.monotonic() - t0):
            plan.useless = why
            plan.say(f"run: USELESS: {plan.run.name} stopped after {time.monotonic() - t0:.0f} s: {why}")
            try:
                ctl.send(plan.run, ["exit"], timeout=5)
            except (ctl.NotRunning, OSError):
                ctl.stop(plan.run)
            return


def prepare(plan: Plan) -> dict:
    run = plan.run
    run.dir.mkdir(parents=True, exist_ok=True)
    # the log too: a live run's job makes it seconds later, and until then the one of before was read as this run's. Not
    # emptied: a log that is there tells watch.py the game has started (01/01/2027: it said "ended" before the start)
    for p in (run.json, run.frames, run.stopped, run.fifo, run.log):
        p.unlink(missing_ok=True)
    os.mkfifo(run.fifo)
    if is_runtime(plan.binary):   # the KWin rule that keeps our window minimized and without focus
        subprocess.run([str(ROOT / "tools/run/kwin-rule.sh"), "--ensure"], capture_output=True, check=False)
    why = plan.env.get("MKW_RUN_WHY")
    if why:
        with (run.dir / "why.log").open("a") as f:
            f.write(f"{time.strftime('%F %T')}\t{run.name}\t{why}\n")
    now = time.time()
    new = sites.prepare(run, need.tree_of(plan.binary), plan.env) if is_runtime(plan.binary) else []
    if new:
        plan.say(f"run: {len(new)} patch site(s) origin/main does not have: who calls them is counted (MKW_RUN_SITES=0 not to)")
    ini = ini_inherited(plan.binary, plan.env)
    if ini:
        plan.say("run: from mkw.ini, not set by the run: " + ", ".join(f"{k}={v}" for k, v in ini.items()))
    return {"name": run.name, "kind": plan.kind, "why": why, "binary": report.binary(plan.binary),
            "env": report.mkw_env(plan.env), "ini": ini, "sites": new, "seconds": plan.seconds,
            "busy": float(plan.env.get("RUN_BUSY_BEFORE") or -1),   # cores busy with other work before the start
            "started": time.strftime("%F %T", time.localtime(now)), "started_unix": now}


def command(plan: Plan) -> list[str]:
    run = plan.run
    game = ["timeout", "-s", "KILL", str(plan.seconds), str(plan.binary), "--seconds", plan.env["WORLD_SECS"]]
    if plan.perf and shutil.which("perf"):
        # CLOCK_MONOTONIC, as the host_ms column of MKW_FRAMES: the profile splits by A/B block (tools/run/perf_ab.py)
        game = ["perf", "record", "-k", "CLOCK_MONOTONIC", *plan.env.get("PERF_ARGS", "").split(), "-F", "499",
                "-o", str(ROOT / f"scratchpad/{run.name}.perf"), "--", *game]
    return [str(ROOT / "tools/run/job.sh"), "run", run.unit, *game]


def race(plan: Plan) -> dict:
    run, say = plan.run, plan.say
    no = refusals(run, plan.binary, plan.env, measure=True) + doomed.unreachable(plan.env, plan.seconds)
    if no:
        run.dir.mkdir(parents=True, exist_ok=True)
        meta = {"name": run.name, "kind": plan.kind, "why": plan.env.get("MKW_RUN_WHY"), "refused": no}
        doc = report.write(run, meta, outcome="refused")
        for r in no:
            say(f"run: refused: {r}")
        return doc
    meta = prepare(plan)
    report.write(run, meta, outcome="running")
    plan.env.setdefault("JOB_MEM", "7G")
    say(f"run: {run.name} started ({plan.kind}, limit {plan.seconds} s); log {run.log}")
    done = threading.Event()
    every = float(plan.env.get("MKW_AB_CHECK_S") or 5)
    stopper = threading.Thread(target=ab_stop, args=(plan, done, every), daemon=True)
    if plan.target_ms or expect.parse(plan.env.get("MKW_RUN_WHY")):
        stopper.start()
    threading.Thread(target=useless_stop, args=(plan, done), daemon=True).start()
    t0 = time.monotonic()
    prev = sig.signal(sig.SIGTERM, _raise_terminated)
    try:
        with run.log.open("wb") as log:
            rc = subprocess.run(command(plan), stdout=log, stderr=subprocess.STDOUT, env=plan.env, cwd=ROOT).returncode
    except Terminated:
        # an outer `timeout` or kill: subprocess.run has killed its child; the game itself goes too, and the JSON
        # still gets its end (gpseq1, 25/11/2026: left "running" by `timeout 200`)
        rc = -15
        plan.stop_note.append("run.py got SIGTERM (an outer timeout or kill)")
        try:
            ctl.stop(run)
        except ctl.NotRunning:
            run.stopped.write_text(time.strftime("%F %T\n"))
    finally:
        sig.signal(sig.SIGTERM, prev)
    elapsed = time.monotonic() - t0
    done.set()
    if stopper.is_alive():   # its stop note goes in the JSON
        stopper.join(10)
    signal = 9 if rc in (-9, 137) else None
    meta["stop"] = "; ".join(plan.stop_note) or None
    meta["useless"] = plan.useless
    # perf and timeout pass the kill on: SIGKILL shows as -9 or 137 either way (checked 25/11/2026)
    meta["memory"] = memory.peaks(run.unit, meta["started_unix"], plan.env, float(plan.env.get("RUN_PEAKS_S") or 2))
    doc = report.write(run, meta, rc=rc, signal=signal, timed_out=elapsed >= plan.seconds - 1, ended=time.time())
    run.fifo.unlink(missing_ok=True)
    if plan.perf and (ROOT / f"scratchpad/{run.name}.perf").exists() and "-g" not in plan.env.get("PERF_ARGS", "") \
            and "--call-graph" not in plan.env.get("PERF_ARGS", ""):
        top = run.dir / f"{run.name}.perf.txt"
        r = subprocess.run(["perf", "report", "-i", str(ROOT / f"scratchpad/{run.name}.perf"), "--stdio",
                            "--no-children", "--sort", "symbol"], capture_output=True, text=True)
        top.write_text("\n".join(ln for ln in r.stdout.splitlines() if ln and not ln.startswith("#")) + "\n")
    if doc["outcome"] in CLEAN and plan.env.get("MKW_FLIGHT_THUMBS") != "1":   # 1: asked for, to look at every frame
        prune_flight(Path(plan.env.get("MKW_FLIGHT_DIR", "")))
    for ln in report.lines(doc):
        say(ln)
    return doc


class Terminated(Exception):
    pass


def _raise_terminated(signum: int, frame: object) -> None:
    raise Terminated


CLEAN = ("exit", "window_closed", "stopped")
FLIGHT_KEEP_EVERY = 60


def prune_flight(root: Path) -> None:
    """A clean run's flight dumps keep their frames.tsv and one thumbnail a second: the exit dump's 600 thumbnails
    were ~350 MiB a run (19 runs, ~6 GiB in scratchpad/ by 25/11/2026); a failed run keeps them all."""
    if not root.name or not root.is_dir():
        return
    for png in root.glob("*/f*.png"):
        try:
            frame = int(png.stem[1:])
        except ValueError:
            continue
        if frame % FLIGHT_KEEP_EVERY:
            png.unlink()


def live(plan: Plan) -> dict:
    run, say = plan.run, plan.say
    no = refusals(run, plan.binary, plan.env) + doomed.unreachable(plan.env, plan.seconds)
    if no:
        run.dir.mkdir(parents=True, exist_ok=True)
        for r in no:
            say(f"run: refused: {r}")
        return report.write(run, {"name": run.name, "kind": "live", "refused": no}, outcome="refused")
    meta = prepare(plan)
    if plan.env.get("MKW_SEQ_UNTIL"):   # the way to that scene at turbo speed, off there (core/hacks/turbo.c)
        default(plan.env, "MKW_TURBO", "until")
    if plan.env.get("LIVE_LIB"):
        plan.env["LD_LIBRARY_PATH"] = str(Path(plan.env["LIVE_LIB"]).resolve())
    plan.env.setdefault("JOB_MEM", "7G")
    report.write(run, meta, outcome="running")
    # job start runs a systemd service, which does not inherit this environment: it goes through env.
    keep = {k: v for k, v in plan.env.items()
            if k.startswith(("MKW_", "SDL_", "ENABLE_GAMESCOPE_WSI", "LD_LIBRARY_PATH"))}
    wrap = plan.env.get("LIVE_WRAP", "")
    inner = f"timeout -s KILL {plan.seconds} {wrap} {plan.binary} > {run.log} 2>&1"
    subprocess.run([str(ROOT / "tools/run/job.sh"), "start", run.unit, "env",
                    *[f"{k}={v}" for k, v in keep.items()], "bash", "-c", inner], env=plan.env, cwd=ROOT, check=True)
    say(f"run: {run.name} up (live, limit {plan.seconds} s); commands: run.py ctl {run.name} frame|shot PATH|"
        f"dump DIR|flight|press <ticks> <button>|exit|stop; summary: run.py summary {run.name}")
    return meta
