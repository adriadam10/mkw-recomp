"""docs/site/gen/home.py: every card goes to its maker, a maker with few cards is filled with runs, nothing is lost."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import generate  # noqa: E402
import home  # noqa: E402
import pages  # noqa: E402
import sources  # noqa: E402


def make_site(cards: list[dict], runs: list[dict]) -> pages.Site:
    english = generate.load_strings()["en"]
    data = {"cards": cards, "runs": runs, "recent": ["0.1.24", "0.1.25", "0.1.26"]}
    return pages.Site("en", english, english, {"en": "English"}, data, generate.URL, generate.BASE)


def card(name: str, fps: float) -> dict:
    return {"name": name, "fps": fps, "low": 20.0, "speed": 1.0, "problems": 5.0, "logs": 3, "reviews": 9}


def run(gpu: str, fps: float) -> dict:
    return {"gpu": gpu, "fps": fps, "low": None, "speed": None, "version": "0.1.26", "lines": 1080, "cpu": ""}


def test_every_committed_card_has_a_maker():
    assert [c["name"] for c in sources.parts(ROOT)["gpu"]["recent"] if not home.vendor(c["name"])] == []


def test_a_maker_with_few_cards_is_filled_with_single_runs():
    site = make_site([card("Intel Arc B580", 39)], [run("Intel Arc 140V", 29.2), run("RTX 4090", 60)])
    rows, count = home.vendor_rows(site, "Intel")
    assert count == 1
    assert rows.count('class="row"') == 1 and rows.count('class="row single"') == 1
    assert "RTX 4090" not in rows


def test_a_card_with_older_logs_says_their_releases_and_is_no_single_run():
    rows, count = home.vendor_rows(make_site([card("RTX 3080", 58) | {"from": "0.1.23–0.1.26"}], []), "NVIDIA")
    assert count == 1 and "single" not in rows
    assert "<small>0.1.23–0.1.26</small>" in rows and 'data-run-version="0.1.23–0.1.26"' in rows


def test_a_maker_with_many_cards_lists_them_fastest_first_and_no_runs():
    cards = [card(f"RTX {n}", n / 100) for n in range(3000, 3000 + home.ROWS)]
    rows, count = home.vendor_rows(make_site(cards, [run("RTX 9999", 60)]), "NVIDIA")
    assert count == home.ROWS and "single" not in rows
    assert rows.index(f"RTX {3000 + home.ROWS - 1}") < rows.index("RTX 3000")


def test_names_from_the_tables_are_escaped():
    rows, _ = home.vendor_rows(make_site([card('RTX "<x>', 60)], []), "NVIDIA")
    assert "<x>" not in rows and "&lt;x&gt;" in rows


def test_the_home_page_has_its_sections_and_an_icon_on_each_download(tmp_path):
    out = tmp_path / "site"
    generate.build(out, offline=True)
    page = (out / "index.html").read_text(encoding="utf-8")
    for section in ("launcher", "features", "speed", "need", "questions"):
        assert f'id="{section}"' in page
    assert 'i-windows' in page and 'i-linux' in page and 'i-discord' in page
    assert (out / "assets/home.css").is_file() and (out / "assets/home.js").is_file()
    assert 'id="frames"' in page and 'data-times="4"' in page
    assert 'id="hold"' not in page, "the screens no longer move by themselves"
    # the screenshots carry a chequer of their own, so the section behind them stays plain
    assert 'class="band launcher" id="launcher"' in page


def test_no_hand_typed_list_of_problems_that_could_go_stale(tmp_path):
    out = tmp_path / "site"
    generate.build(out, offline=True)
    for name in ("index.html", "issues.html", "es/index.html", "es/issues.html"):
        assert 'class="ticks"' not in (out / name).read_text(encoding="utf-8"), name


def test_a_run_row_carries_nothing_the_release_update_rewrites():
    # site.js rewrites the text of every [data-version] and [data-released] element when a newer release is out
    rows, _ = home.vendor_rows(make_site([], [run("Intel Arc 140V", 29.2)]), "Intel")
    assert "data-version" not in rows and "data-released" not in rows
    assert 'data-run-version="0.1.26"' in rows


def test_the_footer_says_who_made_the_site_in_every_language(tmp_path):
    out = tmp_path / "site"
    generate.build(out, offline=True)
    for page in ("index.html", "es/index.html", "es/download.html"):
        assert "Louis Di Biasi" in (out / page).read_text(encoding="utf-8"), page
