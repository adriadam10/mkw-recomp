"""docs/site/gen/mods.py: GameBanana's mod list, filtered and escaped, with the committed snapshot as fallback."""

from __future__ import annotations

import io
import json
import re
import sys
import urllib.request
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import mods  # noqa: E402

TEXT = {"mods.by": "by {author}", "mods.found": "Shown: {n}", "mods.featured": "Shown: {total}", "mods.added": "Added {d}"}
ROW = {"name": "Kart", "author": "Ann", "category": "Skins", "likes": 3, "views": 10,
       "url": "https://gamebanana.com/mods/1", "date": "2026-10-01"}  # fmt: skip


def t(key: str, **values) -> str:
    text = TEXT.get(key, key)
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return escape(text)


def record(number: int, **changes) -> dict:
    return {
        "_sModelName": "Mod", "_sName": f"Mod {number}", "_sProfileUrl": f"https://gamebanana.com/mods/{number}",
        "_tsDateAdded": 1_700_000_000 + number, "_aSubmitter": {"_sName": "Ann"}, "_aGame": {"_idRow": 22152},
        "_aRootCategory": {"_sName": "Skins"}, "_sInitialVisibility": "show", "_bHasContentRatings": False,
        "_nViewCount": 5,
    } | changes  # fmt: skip


def answer(monkeypatch, records, count=None):
    asked = []

    def fake(request, timeout):
        asked.append(request)
        payload = {"_aMetadata": {"_nRecordCount": count or len(records)}, "_aRecords": records}
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(urllib.request, "urlopen", fake)
    return asked


def snapshot(site: Path, rows) -> Path:
    (site / "data").mkdir(parents=True)
    (site / "data/mods.json").write_text(json.dumps({"updated": "2026-01-02", "mods": rows}), encoding="utf-8")
    return site


def test_a_live_list_drops_rated_hidden_and_foreign_entries(monkeypatch, tmp_path):
    asked = answer(monkeypatch, [
        record(1), record(2, _bHasContentRatings=True), record(3, _sInitialVisibility="warn"),
        record(4, _sInitialVisibility=None), record(5, _sProfileUrl="https://evil.example/mods/5"),
        record(6, _sProfileUrl="javascript:alert(1)"), record(7, _sName="Dump your game"),
        record(8, _aGame={"_idRow": 1}), record(9, _nViewCount="many", _aSubmitter="?"), "junk",
    ])  # fmt: skip
    data = mods.load(tmp_path, offline=False)
    assert [m["name"] for m in data["mods"]] == ["Mod 9", "Mod 1"]   # newest first
    assert data["mods"][0]["views"] == 0 and data["mods"][0]["author"] == ""
    assert set(data["mods"][0]) == {"name", "author", "category", "likes", "views", "url", "date"}
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", data["updated"])
    assert len(asked) == 1 and "mkw" not in asked[0].get_header("User-agent").lower()


def test_the_pages_asked_are_bounded(monkeypatch, tmp_path):
    asked = answer(monkeypatch, [record(i) for i in range(mods.PER_PAGE)], count=10**6)
    mods.load(tmp_path, offline=False)
    assert len(asked) == mods.MAX_PAGES


def test_a_failure_or_offline_reads_the_snapshot(monkeypatch, tmp_path):
    site = snapshot(tmp_path, [ROW, ROW | {"url": "http://gamebanana.com/mods/2"}, "junk"])

    def fail(request, timeout):
        raise OSError("no network")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    assert mods.load(site, offline=False) == {"updated": "2026-01-02", "mods": [ROW]}
    assert mods.load(site, offline=True) == {"updated": "2026-01-02", "mods": [ROW]}
    answer(monkeypatch, [])
    assert mods.load(site, offline=False)["mods"] == [ROW]
    monkeypatch.setattr(urllib.request, "urlopen", lambda request, timeout: io.BytesIO(b"[1]"))
    assert mods.load(site, offline=False)["mods"] == [ROW]


def test_no_snapshot_gives_an_empty_list(tmp_path):
    assert mods.load(tmp_path, offline=True) == {"updated": "", "mods": []}
    html = mods.section({"updated": "", "mods": []}, t)
    assert "mods.empty" in html and "<tr" not in html and "<input" not in html


def test_the_committed_snapshot_is_clean():
    data = json.loads((ROOT / "docs/site/data/mods.json").read_text(encoding="utf-8"))
    assert data["mods"] and mods.load(ROOT / "docs/site", offline=True) == data


def test_the_list_is_rendered_escaped_and_without_pictures():
    rows = [
        ROW | {"name": '<img src=x onerror="1">', "author": "<b>{d}</b>", "category": '"Q"'},
        ROW | {"name": "Second", "url": "https://gamebanana.com/mods/2"},
    ]
    html = mods.section({"updated": "2026-01-02", "mods": rows}, t)
    assert "<img" not in html and "&lt;img src=x" in html
    assert "<bdi>&lt;b&gt;{d}&lt;/b&gt;</bdi>" in html
    assert '<option value="&quot;Q&quot;">&quot;Q&quot;</option>' in html
    assert html.count('<tr class="mod"') == 2 and "Shown: 2" in html
    assert 'data-template="Shown: {n}"' in html
    assert 'type="search"' in html and 'value="likes"' in html and 'value="views"' in html and 'value="new"' in html
    assert re.findall(r"<th scope=\"col\"[^>]*>([^<]+)</th>", html) == [
        "mods.col.name", "mods.category", "mods.col.author", "mods.col.likes", "mods.col.views"]
    assert 'href="https://gamebanana.com/mods/2" rel="noopener noreferrer"' in html


def test_cells_keep_the_pages_direction_and_isolate_the_foreign_names():
    html = mods.section({"updated": "2026-01-02", "mods": [ROW]}, t)
    assert not re.search(r"<t[dh][^>]* dir=", html), "a cell of its own direction puts its padding on the wrong side"
    assert html.count("<bdi>") == 2


def liked(number: int, likes: int) -> dict:
    return ROW | {"name": f"Mod {number}", "likes": likes, "url": f"https://gamebanana.com/mods/{number}"}


def test_the_most_liked_come_first_and_remember_which_is_newest():
    html = mods.section({"updated": "2026-01-02", "mods": [liked(1, 2), liked(2, 9), liked(3, 2)]}, t)
    assert re.findall(r">(Mod \d)</a>", html) == ["Mod 2", "Mod 1", "Mod 3"]
    assert re.findall(r'data-order="(\d)"', html) == ["1", "0", "2"]
    assert re.findall(r'<option value="(likes|new|views)">', html) == ["likes", "new", "views"]


def test_the_list_says_how_many_to_show_first_and_hides_nothing_without_a_script():
    html = mods.section({"updated": "2026-01-02", "mods": [liked(i, i) for i in range(20)]}, t)
    assert f'data-featured="{mods.FEATURED}"' in html and f'data-step="{mods.STEP}"' in html
    assert (mods.FEATURED, mods.STEP) == (6, 12)
    assert html.count('<tr class="mod"') == 20 and '<tr class="mod" hidden' not in html
    assert re.search(r"<button[^>]*data-more[^>]*\shidden", html)


class Site:
    data = {"mods": {"updated": "2026-01-02", "mods": [ROW]}}
    t = staticmethod(t)

    def head(self, title: str, lead: str) -> str:
        return "<div class=pagehead></div>"


def test_the_page_puts_the_search_first_then_three_steps_and_four_kinds():
    html = mods.body(Site())
    assert html.index('type="search"') < html.index("mods.get.title") < html.index("mods.kinds.title")
    steps = re.search(r'<ol class="numbered mods-steps">(.*?)</ol>', html, re.S)[1]
    assert steps.count("<li") == 3
    kinds = re.search(r'<dl class="kinds">(.*?)</dl>', html, re.S)[1]
    assert kinds.count("<dt>") == kinds.count("<dd>") == 4
    assert html.count('class="warn-line"') == 1
    assert "glass" not in html and "glow" not in html
