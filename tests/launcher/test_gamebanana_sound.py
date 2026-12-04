"""GameBanana's Sounds: music and voices with an audio preview instead of pictures, which the Get Mods page lists with
the mods (--kind all). The list, search, info and download ask GameBanana's Sound model (--kind sound), a sound's row
and page carry its preview, --kind all pools both sections in the order asked and pages them as one, a mod's lines
stay as they were, and `audio` fetches a preview only from GameBanana's preview folder, once.

Run the CLI entry point with synthetic responses and no network: uv run pytest tests/launcher/test_gamebanana_sound.py
"""

import io
import json
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/mod"))
import gamebanana  # noqa: E402

PREVIEW = "https://files.gamebanana.com/preview/sounds/mix_83a60.mp3"


def record(row_id: int, model: str, audio: str = "", views: int = 2) -> dict:
    r = {
        "_idRow": row_id,
        "_sModelName": model,
        "_sName": f"{model} {row_id}",
        "_aSubmitter": {"_sName": "Author"},
        "_nViewCount": views,
        "_aRootCategory": {"_sName": "Audio Addition"},
        "_aPreviewMedia": {"_aMetadata": {"_sAudioUrl": audio}} if audio else {"_aImages": []},
    }
    return r


def run(monkeypatch: pytest.MonkeyPatch, argv: list[str], answer: object) -> list[str]:
    """main() with argv, every request answered with `answer`; the URLs asked."""
    asked: list[str] = []

    def urlopen(req, **_):
        asked.append(req.full_url)
        return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

    monkeypatch.setattr(sys, "argv", ["gamebanana.py", *argv])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", urlopen)
    return asked


def test_browse_asks_sounds_and_rows_carry_the_preview(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data = {"_aRecords": [record(96442, "Sound", PREVIEW), record(5, "Mod")], "_aMetadata": {"_nRecordCount": 1}}
    asked = run(monkeypatch, ["--cache", str(tmp_path), "--kind", "sound", "browse"], data)
    assert gamebanana.main() == 0
    assert asked[0].startswith("https://gamebanana.com/apiv11/Sound/Index?")
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2  # the Mod record is not a sound's row
    fields = lines[0].split("\t")
    assert fields[:2] == ["sound", "96442"] and fields[7] == "https://gamebanana.com/sounds/96442" and fields[-1] == PREVIEW
    assert lines[1] == "page\t1\t1"


def test_search_asks_the_sound_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asked = run(monkeypatch, ["--cache", str(tmp_path), "--kind", "sound", "search", "rainbow"], {"_aRecords": []})
    assert gamebanana.main() == 0
    assert "Util/Search/Results?" in asked[0] and "_sModelName=Sound" in asked[0]


def answers(by_model: dict[str, dict]):
    """urlopen answering each section's list or search with its own JSON; the URLs asked."""
    asked: list[str] = []

    def urlopen(req, **_):
        asked.append(req.full_url)
        model = "Sound" if "/Sound/" in req.full_url or "_sModelName=Sound" in req.full_url else "Mod"
        return io.BytesIO(json.dumps(by_model[model]).encode())

    return asked, urlopen


def test_all_pools_both_sections_in_the_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    mods = {"_aRecords": [record(1, "Mod", views=900), record(2, "Mod", views=50), record(3, "Mod", views=60)],
            "_aMetadata": {"_nRecordCount": 177}}
    sounds = {"_aRecords": [record(1, "Sound", PREVIEW, views=300), record(9, "Sound", views=10)], "_aMetadata": {"_nRecordCount": 3}}
    asked, urlopen = answers({"Mod": mods, "Sound": sounds})
    monkeypatch.setattr(sys, "argv", ["gamebanana.py", "--cache", str(tmp_path), "--kind", "all", "browse", "--sort", "downloads"])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", urlopen)
    assert gamebanana.main() == 0
    assert sorted(u.split("?")[0].rsplit("/", 2)[-2] for u in asked) == ["Mod", "Sound"]
    assert all("_sSort=Generic_MostDownloaded" in u and "_nPerpage=50" in u for u in asked)
    lines = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    # by views, but each section keeps GameBanana's own order (mod 2 before mod 3, though it has fewer)
    assert [(f[0], f[1]) for f in lines[:-1]] == [("mod", "1"), ("sound", "1"), ("mod", "2"), ("mod", "3"), ("sound", "9")]
    assert lines[1][-1] == PREVIEW and len(lines[0]) == 11
    assert lines[-1] == ["page", "1", "180"]  # one list: the mods and the sounds


def test_all_search_asks_both_as_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    asked, urlopen = answers({"Mod": {"_aRecords": [record(4, "Mod")]}, "Sound": {"_aRecords": [record(7, "Sound", views=9999)]}})
    monkeypatch.setattr(sys, "argv", ["gamebanana.py", "--cache", str(tmp_path), "--kind", "all", "search", "road"])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", urlopen)
    assert gamebanana.main() == 0
    assert sorted("_sModelName=Sound" in u for u in asked) == [False, True] and all("Util/Search/Results?" in u for u in asked)
    out = capsys.readouterr().out.splitlines()
    assert [line.split("\t")[:2] for line in out[:2]] == [["sound", "7"], ["mod", "4"]] and out[2] == "page\t1\t0"


def test_all_pages_the_pool_as_one_list(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(gamebanana, "POOL_FETCH", 10)
    mods = [record(i, "Mod", views=1000 - 2 * i) for i in range(1, 31)]  # 998, 996 ...
    sounds = [record(100 + i, "Sound", views=1001 - 2 * i) for i in range(1, 16)]  # 999, 997 ...: one between two mods
    asked: list[tuple[str, int]] = []

    def urlopen(req, **_):
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
        model, n, per = ("Mod" if "/Mod/" in req.full_url else "Sound"), int(q["_nPage"][0]), int(q["_nPerpage"][0])
        asked.append((model, n))
        recs = mods if model == "Mod" else sounds
        return io.BytesIO(json.dumps({"_aRecords": recs[(n - 1) * per : n * per], "_aMetadata": {"_nRecordCount": len(recs)}}).encode())

    monkeypatch.setattr(sys, "argv", ["gamebanana.py", "--cache", str(tmp_path), "--kind", "all", "browse", "--page", "2"])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", urlopen)
    assert gamebanana.main() == 0
    lines = [line.split("\t") for line in capsys.readouterr().out.splitlines()]
    # rows 21-40 of the pool: the last sounds, each before its mod, then mods only
    assert [int(f[1]) for f in lines[:-1]] == [111, 11, 112, 12, 113, 13, 114, 14, 115, 15, *range(16, 26)]
    assert lines[-1] == ["page", "2", "45"]
    # each section asked only as far as the page needs, 10 at a time
    assert sorted(asked) == [("Mod", 1), ("Mod", 2), ("Mod", 3), ("Sound", 1), ("Sound", 2)]


@pytest.mark.parametrize("cmd", [["info", "5"], ["download", "5", "6", "dest"]])
def test_all_is_for_lists_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cmd: list[str]) -> None:
    asked = run(monkeypatch, ["--cache", str(tmp_path), "--kind", "all", *cmd], {})
    with pytest.raises(SystemExit):
        gamebanana.main()
    assert asked == []


def test_a_mods_lines_are_unchanged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = {"_aRecords": [record(5, "Mod")], "_aMetadata": {"_nRecordCount": 1}}
    asked = run(monkeypatch, ["--cache", str(tmp_path), "browse"], data)
    assert gamebanana.main() == 0
    assert asked[0].startswith("https://gamebanana.com/apiv11/Mod/Index?")
    fields = capsys.readouterr().out.splitlines()[0].split("\t")
    assert len(fields) == 11 and fields[7] == "https://gamebanana.com/mods/5"


def test_info_of_a_sound(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    page = {
        "_aGame": {"_idRow": gamebanana.GAME},
        "_sName": "Sicko Mode on Rainbow Road",
        "_aFiles": [{"_idRow": 1915036, "_sFile": "sicko_road.zip", "_nFilesize": 27688149, "_sAvResult": "clean"}],
        "_aPreviewMedia": {"_aMetadata": {"_sAudioUrl": PREVIEW}},
    }
    asked = run(monkeypatch, ["--cache", str(tmp_path), "--kind", "sound", "info", "96442"], page)
    assert gamebanana.main() == 0
    assert asked[0] == "https://gamebanana.com/apiv11/Sound/96442/ProfilePage"
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split("\t")[5] == "https://gamebanana.com/sounds/96442"
    assert "file\t1915036\tsicko_road.zip\t27688149\tclean\t" in lines
    assert lines[-1] == f"audio\t{PREVIEW}"


def test_info_of_another_games_sound_is_refused(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(monkeypatch, ["--cache", str(tmp_path), "--kind", "sound", "info", "7"], {"_aGame": {"_idRow": 1}})
    assert gamebanana.main() == 1
    assert capsys.readouterr().out.startswith("error\tnotfound\t")


@pytest.mark.parametrize(
    "url",
    [
        "https://files.gamebanana.com/preview/sounds/x.wav",  # GameBanana takes MP3 and Ogg only
        "https://files.gamebanana.com/img/x.mp3",  # not the previews' folder
        "https://example.com/preview/sounds/x.mp3",  # not GameBanana
        "http://files.gamebanana.com/preview/sounds/x.mp3",  # not https
    ],
)
def test_audio_refuses_other_places(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], url: str) -> None:
    asked = run(monkeypatch, ["--cache", str(tmp_path), "audio", url], b"ID3")
    assert gamebanana.main() == 1
    assert asked == [] and capsys.readouterr().out.startswith("error\tunsafe\t")


@pytest.mark.parametrize("ext", ["mp3", "ogg"])
def test_audio_is_fetched_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], ext: str) -> None:
    url = f"https://files.gamebanana.com/preview/sounds/clip.{ext}"

    class Answer(io.BytesIO):
        def geturl(self) -> str:
            return url

    asked: list[str] = []
    monkeypatch.setattr(sys, "argv", ["gamebanana.py", "--cache", str(tmp_path), "audio", url])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", lambda req, **_: asked.append(req.full_url) or Answer(b"OggS-or-ID3"))
    assert gamebanana.main() == 0
    assert gamebanana.main() == 0
    assert len(asked) == 1  # the second from the cache
    lines = capsys.readouterr().out.splitlines()
    path = Path(lines[0].split("\t")[2])
    assert lines[0].startswith(f"audio\t{url}\t") and path.suffix == f".{ext}" and path.read_bytes() == b"OggS-or-ID3"
    assert path.parent == tmp_path / "audio"


def test_audio_over_the_limit_is_dropped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    url = "https://files.gamebanana.com/preview/sounds/huge.mp3"

    class Answer(io.BytesIO):
        def geturl(self) -> str:
            return url

    monkeypatch.setattr(gamebanana, "AUDIO_MAX", 4)
    monkeypatch.setattr(sys, "argv", ["gamebanana.py", "--cache", str(tmp_path), "audio", url])
    monkeypatch.setattr(gamebanana.urllib.request, "urlopen", lambda *_, **__: Answer(b"12345"))
    assert gamebanana.main() == 1
    assert capsys.readouterr().out.startswith("error\tnet\t") and not list((tmp_path / "audio").iterdir())
