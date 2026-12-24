"""docs/site/gen/generate.py: every page in every language, no dead link inside the site, wiki text kept inert."""

from __future__ import annotations

import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "docs/site/gen"))

import generate  # noqa: E402
import sources  # noqa: E402
import wiki as wiki_pages  # noqa: E402


class Page(HTMLParser):
    def __init__(self, path: Path):
        super().__init__()
        self.ids: list[str] = []
        self.links: list[str] = []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name == "id":
                self.ids.append(value)
            elif name in ("href", "src", "data-shot"):
                self.links.append(value)


def test_the_site_builds_whole(tmp_path):
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "FAQ.md").write_text(
        "## The game\n\n### Is <b>it</b> safe?\n\n<script>alert(1)</script>\n\nSee [the guide](Installation#disk), #12.\n",
        encoding="utf-8",
    )
    out = tmp_path / "site"
    written = generate.build(out, wiki=wiki, offline=True)

    languages = generate.load_strings()
    # ten pages each, one 404, and the wiki's pages in English only
    assert len(written) == 10 * len(languages) + 1 + len(wiki_pages.pages(wiki))
    assert (out / "sitemap.xml").is_file() and (out / "assets/share.png").is_file()
    parsed = {path: Page(path) for path in written}
    for path, page in parsed.items():
        assert len(page.ids) == len(set(page.ids)), f"{path.name}: an id twice"
        for link in page.links:
            url = urlsplit(link)
            if url.scheme or not (url.path or url.fragment):
                continue
            if url.path.startswith(generate.BASE):
                target = out / url.path.removeprefix(generate.BASE)
            else:
                target = (path.parent / unquote(url.path)).resolve() if url.path else path
            assert target.is_file(), f"{path.relative_to(out)}: {link}"
            if url.fragment and target in parsed:
                assert url.fragment in parsed[target].ids, f"{path.relative_to(out)}: {link}"

    help_page = (out / "help.html").read_text(encoding="utf-8")
    assert "<script>alert" not in help_page and "&lt;script&gt;alert" in help_page
    assert f'href="{sources.WIKI}/Installation#disk"' in help_page
    assert f'<a href="{sources.REPO}/issues/12">#12</a>' in help_page


def test_wiki_entries_about_game_files_are_not_published(tmp_path):
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "Troubleshooting.md").write_text(
        "## Setup\n\n### The import stops\n\nDump it again.\n\n"
        "### The window is black\n\n![x](https://example.com/x.png) [here](https://example.com/y) [#3](#a)\n",
        encoding="utf-8",
    )
    out = tmp_path / "site"
    generate.build(out, wiki=wiki, offline=True)

    help_page = (out / "help.html").read_text(encoding="utf-8")
    assert not sources.GAME_FILES.search(help_page)
    assert "The window is black" in help_page and "here" in help_page
    assert "example.com" not in help_page


def test_the_players_reports_are_on_the_performance_page_release_by_release(tmp_path):
    out = tmp_path / "site"
    generate.build(out, offline=True)

    reports = sources.reports_by_release(ROOT)
    newest_first = [[int(n) for n in r["version"].split(".")] for r in reports]
    assert reports and newest_first == sorted(newest_first, reverse=True)
    assert all(r["reviews"] >= r["logs"] for r in reports)
    page = (out / "performance.html").read_text(encoding="utf-8")
    assert 'id="release-data"' in page and 'id="releases"' in page
    assert str(sum(r["reviews"] for r in reports)) in page and str(sum(r["logs"] for r in reports)) in page


def test_a_folder_the_script_did_not_write_is_left_alone(tmp_path):
    (tmp_path / "keep.txt").write_text("mine", encoding="utf-8")
    with pytest.raises(SystemExit):
        generate.build(tmp_path, offline=True)
    assert (tmp_path / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_languages_have_the_english_keys_and_placeholders():
    strings = generate.load_strings()
    assert sorted(strings) == sorted(p.stem for p in (ROOT / "docs/site/i18n").glob("*.json")), "a file not in ORDER"
    english = strings["en"]
    for code, table in strings.items():
        assert set(table) == set(english), code
        for key, text in table.items():
            assert sorted(re.findall(r"\{\w+\}", text)) == sorted(re.findall(r"\{\w+\}", english[key])), (code, key)


def test_the_committed_release_snapshot_names_its_five_packages():
    release = json.loads((ROOT / "docs/site/data/release.json").read_text(encoding="utf-8"))
    version = release["tag_name"].removeprefix("v")
    names = {a["name"] for a in release["assets"]}
    assert len(names) == 5 and all(n.startswith(f"mkw-recomp-{version}-") for n in names)
    assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", a["digest"]) for a in release["assets"])


def test_gpu_names_are_shortened():
    assert sources.gpu_name("NVIDIA GeForce RTX 4060 Laptop GPU") == "RTX 4060 Laptop"
    assert sources.gpu_name("AMD Radeon RX 9070 XT (RADV GFX1201)") == "RX 9070 XT"
    assert sources.gpu_name("AMD Custom GPU 0932 (RADV VANGOGH)") == "Steam Deck"


def test_the_published_address_reaches_the_pages(tmp_path):
    out = tmp_path / "site"
    generate.build(out, offline=True, url="https://someone.github.io/mkw-recomp")
    page = (out / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://someone.github.io/mkw-recomp/">' in page
    assert "https://someone.github.io/mkw-recomp/performance.html" in (out / "sitemap.xml").read_text(encoding="utf-8")


@pytest.mark.parametrize("url", ["http://plain.example/", "javascript:alert(1)", 'https://a.example/"><x'])
def test_an_address_that_is_not_a_web_address_is_refused(url):
    with pytest.raises(SystemExit):
        generate.address(url)


def test_the_search_console_tag_is_on_the_home_page_only(tmp_path):
    out, token = tmp_path / "site", "abcDEF123_-abcDEF123_-abcDEF123_-abcDEF1234"
    generate.build(out, offline=True, verify=token)
    tag = f'<meta name="google-site-verification" content="{token}">'
    assert tag in (out / "index.html").read_text(encoding="utf-8")
    assert tag not in (out / "download.html").read_text(encoding="utf-8")


def test_a_tag_that_is_not_a_token_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        generate.build(tmp_path / "site", offline=True, verify='"><script>')
