"""NAME.json, a run's summary for agents: what ran (binary, commit, runtime files not committed, MKW_*, the reason),
how it ended (one word of logread.OUTCOMES), its phases, frame times from NAME.frames.tsv and the A/B verdict.

Written at launch (outcome "running") and again at the end; `run.py summary NAME` rewrites it from the files of a run
that ended without its launcher (a live run).
"""

from __future__ import annotations

import json
import math
import os
import statistics
import subprocess
import time
from pathlib import Path

import logread
from paths import ROOT, Run

import abstat
import expect
import memory
import sites


def git(*args: str) -> str:
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else ""


def binary(path: Path) -> dict:
    out: dict = {"path": str(path)}
    try:
        out["built"] = time.strftime("%F %T", time.localtime(path.stat().st_mtime))
    except OSError:
        out["built"] = None
    if path.resolve().is_relative_to(ROOT / "build"):
        out["commit"] = git("rev-parse", "--short", "HEAD")
        out["uncommitted"] = [ln[3:] for ln in git("status", "--porcelain", "--", "runtime").splitlines()]
    return out


def mkw_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in sorted(env.items()) if k.startswith("MKW_") and k != "MKW_RUN_WHY"}


def pct(xs: list[float], q: float) -> float:
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]


def frame_stats(path: Path) -> dict | None:
    if not path.exists():
        return None
    rows = abstat.read_rows(path)
    out = {}
    for label, sel in (("before_race", [r for r in rows if r["world_ms"] < 0]),
                       ("race", [r for r in rows if r["world_ms"] >= 0])):
        ms = [r["interval_us"] / 1000 for r in sel]
        if ms:
            out[label] = {"frames": len(ms), "median_ms": round(statistics.median(ms), 2),
                          "p95_ms": round(pct(ms, 0.95), 2), "p99_ms": round(pct(ms, 0.99), 2),
                          "world_s": round(sel[-1]["world_ms"] / 1000, 1) if label == "race" else None}
    return out or None


def ab(path: Path, env: dict[str, str]) -> dict | None:
    if not path.exists() or not (env.get("MKW_AB") or abstat.has_ab(path)):
        return None
    target = float(env["MKW_AB_TARGET"]) if env.get("MKW_AB_TARGET") else None
    metric = env.get("MKW_AB_METRIC") or "interval"
    switch = env.get("MKW_AB_SWITCH") or "ab"
    rows = abstat.read_rows(path)

    def rounded(v: abstat.Verdict) -> dict:
        # NaN (no pair, or a wait that is 0 on side A) is not JSON: null, so a strict reader takes NAME.json
        return {k: (None if isinstance(x, float) and math.isnan(x) else round(x, 3) if isinstance(x, float) else x)
                for k, x in v.__dict__.items()}

    # Keep the old verdict and by_metric keys for the schedule that decides the run.
    try:
        requested = abstat.requested(env, rows=rows)
        switch = requested[0]
        active = abstat.switches(rows)
        for s in requested:
            if s not in active:
                raise ValueError(f"{s} was requested but never recorded")
        by_switch = {s: {m: rounded(v) for m, v in abstat.by_metric([path], target=target, switch=s).items()}
                     for s in active}
        if metric not in by_switch[switch]:
            raise ValueError(f"metric {metric!r} was not recorded")
    except ValueError as err:
        return {"metric": metric, "switch": switch, **rounded(abstat.verdict([], [])), "by_metric": {},
                "text": f"no A/B verdict: {err}"}
    out = {"metric": metric, **by_switch[switch][metric], "by_metric": by_switch[switch]}
    if len(active) > 1:
        out.update(switch=switch, by_switch=by_switch)
    # The prediction written before the run (expect.py), scored with the always-valid interval: hit, miss or open
    e = expect.parse(env.get("MKW_RUN_WHY"))
    if e:
        diffs = abstat.pair_diffs(abstat.blocks(rows, 5, metric, switch))
        d = expect.decided(e, diffs)
        out["expect"] = {"range_ms": [e.lo, e.hi], "judge": d[0] if d else "open",
                         "text": f"expect={e.text()}: " + (f"{d[0]} (B - A {d[1]:+.2f} ±{d[2]:.2f}, always-valid 95 %)"
                                                           if d else f"open after {len(diffs)} pairs")}
    return out


def write(run: Run, meta: dict, *, outcome: str | None = None, rc: int | None = None,
          signal: int | None = None, timed_out: bool = False, ended: float | None = None) -> dict:
    """meta: what launch knew (name, mode, why, binary, env, started, seconds). outcome None: read it from the files."""
    facts = logread.read(run.log)
    if outcome is None:
        outcome = logread.outcome(facts, signal=signal, timed_out=timed_out, stopped=run.stopped.exists())
    env = meta.get("env", {})
    doc = {
        **meta,
        "outcome": outcome,
        "outcome_means": logread.OUTCOMES[outcome],
        "end_line": facts.end_line,
        "fatal": facts.fatal,
        "rc": rc,
        "ended": time.strftime("%F %T", time.localtime(ended)) if ended else None,
        "wall_s": round(ended - meta["started_unix"], 1) if ended and "started_unix" in meta else None,
        "last_frame": facts.last_frame,
        "race_start": facts.race_start,
        "phases": [p["node"] for i, p in enumerate(facts.phases) if i == 0 or facts.phases[i - 1]["node"] != p["node"]],
        "frames": frame_stats(run.frames),
        "site_calls": sites.calls(run, meta.get("sites") or []) if outcome not in ("running", "refused") else [],
        "ab": ab(run.frames, env),
        "files": {"log": str(run.log), "frames": str(run.frames)},
    }
    tmp = run.json.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    os.replace(tmp, run.json)
    return doc


def lines(doc: dict) -> list[str]:
    """The few lines a launcher prints at the end: the rest is in the JSON."""
    out = [f"{doc['name']}: {doc['outcome']} ({doc['outcome_means']}); last frame {doc['last_frame']}"
           + (f", wall {doc['wall_s']} s" if doc.get("wall_s") else "")]
    if note := memory.warning(doc.get("memory")):
        out.append(note)
    if doc.get("useless"):
        out.append(f"  USELESS: {doc['useless']}")
    if doc.get("end_line"):
        out.append(f"  end: {doc['end_line']}")
    for f in doc.get("fatal") or []:
        out.append(f"  fatal: {f}")
    out += [f"  {s}" for s in doc.get("site_calls") or []]
    race = (doc.get("frames") or {}).get("race")
    if race:
        out.append(f"  race: {race['frames']} frames over {race['world_s']} s, interval median {race['median_ms']} ms,"
                   f" p95 {race['p95_ms']}, p99 {race['p99_ms']}")
    if doc.get("ab"):
        ab_doc = doc["ab"]
        metric = ab_doc.get("metric", "interval")
        chosen = f"{ab_doc['switch']} " if "switch" in ab_doc else ""
        out.append(f"  A/B ({chosen}{metric}): {ab_doc['text']}")
        for s, verdicts in ab_doc.get("by_switch", {}).items():
            if s != ab_doc["switch"]:
                out.append(f"    {s} {metric}: {verdicts[metric]['text']}")
        if ab_doc.get("expect"):
            out.append(f"  {ab_doc['expect']['text']}")
        for m, v in ab_doc.get("by_metric", {}).items():
            if m != ab_doc.get("metric") and v.get("half_ms"):
                out.append(f"    {m}: {v['text']}")
    if doc.get("stop"):
        out.append(f"  stop: {doc['stop']}")
    out.append(f"  summary: {doc['files']['log'][:-4]}.json")
    return out
