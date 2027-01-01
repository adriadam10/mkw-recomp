"""The A/B verdict (tools/runner/abstat.py) on synthetic per-frame series with a known answer: an A/A run must give an
interval holding 0 about 95 % of the time, a known effect must come out inside its interval, and a scene that gets
slower over the race (a linear trend) must not read as an effect; NAME.json's A/B (tools/runner/report.py) holds every
metric's verdict, with null where NaN was (73a252e4). Why: the old ab.py printed B - A without an error
and most of its 85 verdicts to 25/11/2026 were noise (projects pruebas/partidas-fiables, inv1).

Usage: uv run pytest tests/tools/runner
"""

import json
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/runner"))

import abstat  # noqa: E402

HEADER = "frame\tworld_ms\tab\tinterval_us\treplay_us\tpipe_us\ttex_us\tfence_us\tpace_us\n"


def series(seconds: float, period_s: float = 2.0, base_ms: float = 33.3, effect_ms: float = 0.0,
           trend_ms_per_s: float = 0.0, ar: float = 0.9, noise_ms: float = 3.0, seed: int = 0,
           settle_spike_ms: float = 0.0, invert: bool = False, lead_frames: int = 30, spike_frames: int = 3) -> str:
    """Rows the way frames.c writes them: world clock -1 before the race, then MKW_AB's A B B A blocks. The noise is
    AR(1), as a slow stretch of the race lasts many frames."""
    rng = random.Random(seed)
    rows = [HEADER]
    world = 0.0
    e = 0.0
    frame = 1
    for _ in range(lead_frames):
        rows.append(f"{frame}\t-1.0\t0\t{int(base_ms * 1000)}\t0\t0\t0\t0\t0\n")
        frame += 1
    last_side = None
    since_switch = 0
    while world < seconds * 1000:
        k = int(world // (period_s * 1000)) % 4
        side = int((k in (1, 2)) != invert)
        since_switch = 0 if side != last_side else since_switch + 1
        last_side = side
        e = ar * e + rng.gauss(0, noise_ms * (1 - ar * ar) ** 0.5)
        ms = base_ms + trend_ms_per_s * world / 1000 + effect_ms * side + e
        if since_switch < spike_frames:
            ms += settle_spike_ms
        ms = max(ms, 1.0)
        rows.append(f"{frame}\t{world:.1f}\t{side}\t{int(ms * 1000)}\t0\t0\t0\t0\t0\n")
        world += ms
        frame += 1
    return "".join(rows)


def run(tmp_path: Path, text: str, name: str = "r.frames.tsv", **kw) -> abstat.Verdict:
    p = tmp_path / name
    p.write_text(text)
    return abstat.analyse([p], **kw)[0]


def test_aa_interval_holds_zero_about_95_percent(tmp_path: Path) -> None:
    held = 0
    for seed in range(100):
        v = run(tmp_path, series(60, seed=seed))
        assert v.half_ms is not None
        held += abs(v.diff_ms) <= v.half_ms
    assert 88 <= held <= 100, held


def test_known_effect_found_inside_its_interval(tmp_path: Path) -> None:
    v = run(tmp_path, series(60, effect_ms=3.0, seed=1))
    assert v.significant and v.diff_ms > 0
    assert v.half_ms is not None and abs(v.diff_ms - 3.0) <= v.half_ms
    assert "B slower" in v.text


def test_faster_b(tmp_path: Path) -> None:
    v = run(tmp_path, series(60, effect_ms=-3.0, seed=2))
    assert v.significant and "B faster" in v.text


def test_linear_trend_cancels(tmp_path: Path) -> None:
    # 0.2 ms more per second: 12 ms over the minute, four times the noise; A and B see it alike.
    v = run(tmp_path, series(60, trend_ms_per_s=0.2, seed=3, noise_ms=1.0))
    assert v.half_ms is not None
    assert abs(v.diff_ms) <= v.half_ms, v.text


def test_settle_drops_the_switch_transient(tmp_path: Path) -> None:
    # 20 frames of transient in a ~60-frame block: longer than the trimmed mean cuts by itself
    text = series(60, seed=4, noise_ms=0.5, settle_spike_ms=60.0, spike_frames=20)
    kept = run(tmp_path, text, settle=0)
    dropped = run(tmp_path, text, settle=20)
    assert dropped.a_ms < kept.a_ms - 0.5   # the spike leaves the block means


def test_inverted_twin_pools(tmp_path: Path) -> None:
    a = tmp_path / "a.frames.tsv"
    b = tmp_path / "b.frames.tsv"
    a.write_text(series(30, effect_ms=2.0, seed=5))
    b.write_text(series(30, effect_ms=2.0, seed=6, invert=True))
    one = abstat.analyse([a])[0]
    both = abstat.analyse([a, b])[0]
    assert both.pairs > one.pairs
    assert both.diff_ms > 0


def test_too_few_pairs_gives_no_interval(tmp_path: Path) -> None:
    v = run(tmp_path, series(8, seed=7))   # 4 blocks: 2 pairs
    assert v.pairs == 2 and v.half_ms is None and not v.significant
    assert "too few" in v.text


def test_without_mkw_ab_there_is_no_pair(tmp_path: Path) -> None:
    text = HEADER + "".join(f"{i}\t{i * 33.3:.1f}\t0\t33300\t0\t0\t0\t0\t0\n" for i in range(1, 2000))
    v = run(tmp_path, text)
    assert v.pairs == 0 and "no A/B pair" in v.text


def test_cut_short_last_block_is_dropped(tmp_path: Path) -> None:
    text = series(8.4, seed=8)   # the fifth block lasts 0.4 s of its 2
    p = tmp_path / "r.frames.tsv"
    p.write_text(text)
    bs = abstat.blocks(abstat.read_rows(p), 5)
    assert [b.index for b in bs] == [0, 1, 2, 3]


def test_target_says_how_many_pairs(tmp_path: Path) -> None:
    v = run(tmp_path, series(30, seed=9), target=0.1)
    assert v.pairs_for_target is not None and v.pairs_for_target > v.pairs
    assert "needs ~" in v.text


def test_partial_file_from_a_killed_run(tmp_path: Path) -> None:
    text = series(20, seed=10)
    v = run(tmp_path, text[: len(text) - 17])   # the last row cut mid-line, as a kill leaves it
    assert v.pairs >= 3


def test_metric_picks_its_column(tmp_path: Path) -> None:
    """A change that moves only the replay shows on --metric replay and not on the paced interval."""
    rows = [HEADER]
    for i in range(1200):
        world = i * 50.0
        side = int(int(world // 2000) % 4 in (1, 2))   # MKW_AB's A B B A
        rows.append(f"{i}\t{world:.1f}\t{side}\t50000\t{14000 + 2000 * side + (i * 37 % 500)}\t0\t0\t0\t0\n")
    p = tmp_path / "m.frames.tsv"
    p.write_text("".join(rows))
    rep = abstat.analyse([p], metric="replay")[0]
    assert rep.significant and abs(rep.diff_ms - 2.0) < 0.3
    assert not abstat.analyse([p])[0].significant
    assert set(abstat.by_metric([p])) == set(abstat.METRICS)


def test_summary_json_is_strict(tmp_path: Path) -> None:
    """A column that is 0 on both sides (pipe without its trace) gives no percentage: null in NAME.json, never NaN."""
    import report

    p = tmp_path / "z.frames.tsv"
    p.write_text(series(30, seed=11))
    doc = report.ab(p, {"MKW_AB": "2", "MKW_AB_METRIC": "replay"})
    json.dumps(doc, allow_nan=False)
    assert doc["by_metric"]["pipe"]["pct"] is None


def test_extra_columns_are_metrics(tmp_path: Path) -> None:
    # MKW_CPU_COUNTERS adds per-class columns (rep_cpu_us, rep_kcyc, …): each one gets its own verdict, by its name
    lines = series(60, seed=3).splitlines(keepends=True)
    out = [lines[0].rstrip("\n") + "\trep_cpu_us\trep_kcyc\n"]
    for row in lines[1:]:
        side = int(row.split("\t")[2])
        out.append(row.rstrip("\n") + f"\t10000\t{30000 + 6000 * side}\n")
    p = tmp_path / "c.frames.tsv"
    p.write_text("".join(out))
    every = abstat.by_metric([p])
    assert {"rep_cpu", "rep_kcyc"} <= every.keys()
    assert every["rep_kcyc"].significant and abs(every["rep_kcyc"].diff_ms - 6.0) < 0.01
    assert not every["rep_cpu"].significant


def test_a_wait_of_a_few_frames_shows_in_the_tails(tmp_path: Path) -> None:
    """One B frame in 15 waits 12 ms for the fence: the trimmed verdict says nothing, the tail line does (pready1)."""
    rows = [HEADER]
    for i in range(1200):
        world = i * 50.0
        side = int(int(world // 2000) % 4 in (1, 2))
        fence = 12000 if side and i % 15 == 0 else 300
        rows.append(f"{i}\t{world:.1f}\t{side}\t50000\t14000\t0\t0\t{fence}\t0\n")
    p = tmp_path / "w.frames.tsv"
    p.write_text("".join(rows))
    assert not abstat.analyse([p], metric="fence")[0].significant
    (line,) = abstat.tails([p])
    assert line.startswith("  fence over 1 ms: A 0.0 %, B ") and "p99 A 0.3, B 12.0 ms" in line
    assert 4 < float(line.split("B ")[1].split(" %")[0]) < 9


def factorial(n: int = 32, *, invert: bool = False, perf: bool = True, confounded: bool = False) -> str:
    """Every 1 s block has 20 rows. The first five settling frames carry a false effect on the first switch."""
    out = [HEADER.rstrip() + "\tab_block\tab2\tab3" + ("\tgpu_us" if perf else "")]
    for k in range(n):
        a, b, c = [int(s[k % 8]) ^ int(invert) for s in ("01100110", "00111100", "01101001")]
        if confounded:
            c = a ^ b
        for j in range(20):
            i = k * 20 + j
            # The first switch does nothing. A cost of b XOR c aliased it completely in the old schedule.
            us = 30000 + 100 * k + 3000 * b - 2000 * c + 4000 * (b ^ c) + (20000 * a if j < 5 else 0)
            out.append(f"{i}\t{i * 50}\t{a}\t{us}\t0\t0\t0\t0\t0\t{k}\t{b}\t{c}" + (f"\t{5000 + 1500 * c}" if perf else ""))
    return "\n".join(out) + "\n"


def test_three_switches_cancel_interactions_and_trend(tmp_path: Path) -> None:
    x, y = tmp_path / "x", tmp_path / "y"
    x.write_text(factorial(39))  # seven more blocks must not move even the reported side means
    y.write_text(factorial(32, invert=True))
    for switch, effect in (("ab", 0), ("ab2", 3), ("ab3", -2)):
        v, _ = abstat.analyse([x, y], switch=switch)
        assert v.pairs == 8 and abs(v.diff_ms - effect) < 1e-10 and v.half_ms < 1e-10
        assert v.significant == (switch != "ab")
        assert v.a_ms == pytest.approx(abstat.analyse([y], switch=switch)[0].a_ms)
    assert abstat.analyse([x], settle=0)[0].diff_ms > 0
    assert abstat.by_metric([x], switch="ab3")["gpu"].diff_ms == 1.5
    assert abstat.extra_metrics([x]) == ["gpu"]


def test_mixed_perf_and_plain_traces_keep_only_common_metrics(tmp_path: Path) -> None:
    perf, plain = tmp_path / "perf", tmp_path / "plain"
    perf.write_text(factorial())
    plain.write_text(factorial(perf=False))
    for order in ([perf, plain], [plain, perf]):
        every = abstat.by_metric(order, switch="ab2")
        assert set(every) == set(abstat.METRICS)
        assert every["interval"].diff_ms == pytest.approx(3)
        with pytest.raises(ValueError, match="gpu"):
            abstat.analyse(order, metric="gpu")


def test_confounded_and_unrecorded_switches_are_refused(tmp_path: Path) -> None:
    x, old = tmp_path / "x", tmp_path / "old"
    old.write_text(series(30))
    with pytest.raises(ValueError, match="ab3"):
        abstat.analyse([old], switch="ab3")
    x.write_text(factorial(confounded=True))
    with pytest.raises(ValueError, match="confounded"):
        abstat.by_metric([x])
    x.write_text(factorial())
    with pytest.raises(ValueError, match="different A/B schedules"):
        abstat.analyse([x, old])
    x.write_text(factorial(7))
    assert abstat.analyse([x])[0].pairs == 0


def test_partial_last_block_and_late_first_use_drop_only_their_cycles(tmp_path: Path) -> None:
    rows = factorial().splitlines()
    # A live file with 15 of the last block's 20 frames, and the ab3 switch first used in the second block.
    for i in range(1, 21):
        fields = rows[i].split("\t")
        fields[-2] = "-1"
        rows[i] = "\t".join(fields)
    f = tmp_path / "late"
    f.write_text("\n".join(rows[:-5]) + "\n")
    for switch in abstat.SWITCHES:
        v, _ = abstat.analyse([f], switch=switch)
        assert v.pairs == 2


def test_unused_alternates_keep_legacy_pairing(tmp_path: Path) -> None:
    rows = factorial(12).splitlines()
    for i in range(1, len(rows)):
        fields = rows[i].split("\t")
        fields[-3:-1] = ["-1", "-1"]
        rows[i] = "\t".join(fields)
    f = tmp_path / "ordinary"
    f.write_text("\n".join(rows) + "\n")
    assert abstat.analyse([f])[0].pairs == 6
    assert abstat.extra_metrics([f]) == ["gpu"]


def test_switch_selection_drives_cli_and_run_report(tmp_path: Path, monkeypatch, capsys) -> None:
    import report

    x = tmp_path / "x"
    x.write_text(factorial())
    monkeypatch.setattr(sys, "argv", ["abstat.py", str(x), "--metric", "gpu", "--switch", "ab3", "--json"])
    abstat.main()
    assert json.loads(capsys.readouterr().out)["diff_ms"] == 1.5
    env = {"MKW_AB": "1", "MKW_FOO": "ab2", "MKW_BAR": "ab3"}
    doc = report.ab(x, env)
    json.dumps(doc, allow_nan=False)
    assert doc["switch"] == "ab2" and doc["diff_ms"] == 3
    assert doc["by_switch"]["ab3"]["interval"]["diff_ms"] == -2
    assert report.ab(x, env | {"MKW_AB_SWITCH": "ab3"})["diff_ms"] == -2
    x.write_text(series(30))
    assert "never recorded" in report.ab(x, env)["text"]


@pytest.mark.parametrize("mode", ["ab", "ba", "ab2", "ab3"])
def test_timestamp_owner_is_a_fixed_mode(tmp_path: Path, mode: str) -> None:
    import report

    env = {"MKW_AB": "2", "MKW_REPORT_AT_SUBMIT": mode}
    with pytest.raises(ValueError, match="MKW_REPORT_AT_SUBMIT"):
        abstat.requested(env)
    f = tmp_path / "frames.tsv"
    f.write_text(series(60))
    assert "no A/B verdict" in report.ab(f, env)["text"]
    assert abstat.requested({"MKW_REPORT_AT_SUBMIT": "2", "MKW_OPT": mode}) == ("ab" if mode == "ba" else mode,)
    with pytest.raises(ValueError, match="MKW_AB_SWITCH"):
        abstat.requested({"MKW_AB_SWITCH": "abc"})


def from_ini(mask: int = 6, *, missing: bool = False) -> str:
    lines = factorial().splitlines()
    out = [lines[0] + "\tab_requested"]
    for line in lines[1:]:
        fields = line.split("\t")
        if missing:
            fields[-2] = "-1"
        out.append("\t".join([*fields, str(mask)]))
    return "\n".join(out) + "\n"


def test_ini_schedules_drive_report_and_json_without_the_launch_environment(tmp_path: Path, monkeypatch, capsys) -> None:
    import report

    x = tmp_path / "ini"
    x.write_text(from_ini())
    assert abstat.extra_metrics([x]) == ["gpu"]
    with pytest.raises(ValueError, match="metric"):
        abstat.analyse([x], metric="ab_requested")
    doc = report.ab(x, {})
    assert doc["switch"] == "ab2" and doc["diff_ms"] == 3
    assert report.ab(x, {"MKW_AB_SWITCH": "ab3"})["diff_ms"] == -2
    assert report.ab(x, {"MKW_AB": "1", "MKW_TEST": "ba"})["switch"] == "ab"
    monkeypatch.setattr(sys, "argv", ["abstat.py", str(x), "--json"])
    abstat.main()
    assert json.loads(capsys.readouterr().out)["diff_ms"] == pytest.approx(3)
    x.write_text(factorial())  # legacy trace with no request metadata
    assert report.ab(x, {"MKW_AB": "1"})["switch"] == "ab"
    x.write_text(series(30))  # no A/B requested and no indexed blocks
    assert report.ab(x, {}) is None


def test_ini_cannot_give_a_verdict_for_an_unrecorded_switch(tmp_path: Path) -> None:
    import report

    x = tmp_path / "late"
    x.write_text(from_ini(missing=True))
    assert "ab3 was requested but never recorded" in report.ab(x, {"MKW_AB": "1"})["text"]
    with pytest.raises(ValueError, match="ab3"):
        abstat.analyse([x], switch="ab2")
    x.write_text(from_ini(-1))
    assert "MKW_REPORT_AT_SUBMIT" in report.ab(x, {})["text"]


@pytest.mark.parametrize("switch", [None, "ab", "ab2"])
def test_pool_checks_each_trace_even_with_an_explicit_switch(tmp_path: Path, switch: str | None) -> None:
    x, y = tmp_path / "x", tmp_path / "y"
    x.write_text(from_ini(6))
    y.write_text(from_ini(6))
    v, _ = abstat.analyse([x, y], switch=switch)
    assert v.pairs == 8 and v.diff_ms == pytest.approx(0 if switch == "ab" else 3)
    for mask, error in ((7, "different A/B schedules"), (-1, "MKW_REPORT_AT_SUBMIT"), (8, "invalid A/B")):
        y.write_text(from_ini(mask))
        with pytest.raises(ValueError, match=error):
            abstat.by_metric([x, y], switch=switch)
    y.write_text(from_ini(missing=True))
    with pytest.raises(ValueError, match="different A/B schedules"):
        abstat.analyse([x, y], switch=switch)


@pytest.mark.parametrize("options", [[], ["--switch", "ab2"], ["--switch", "ab", "--json"]])
def test_cli_never_skips_an_invalid_schedule(tmp_path: Path, monkeypatch, capsys, options: list[str]) -> None:
    x = tmp_path / "x"
    x.write_text(from_ini(-1))
    monkeypatch.setattr(sys, "argv", ["abstat.py", str(x), *options])
    with pytest.raises(SystemExit) as err:
        abstat.main()
    assert err.value.code == 2 and "MKW_REPORT_AT_SUBMIT" in capsys.readouterr().err
